"""Hybrid Vector + FTS5 RAG memory store backed by SQLite and Gemini embeddings."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

import numpy as np


class MemoryStore:
    """Thread-safe local RAG memory store with Gemini embeddings + FTS5 hybrid search."""

    def __init__(self, db_path: Path, api_key: str = "") -> None:
        self.db_path = db_path
        self.api_key = api_key
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._embed_client: Any = None
        self._init_schema()

    def _get_embed_client(self) -> Any:
        if not self.api_key or self.api_key == "your_gemini_api_key_here":
            return None
        if self._embed_client is None:
            from google import genai

            self._embed_client = genai.Client(api_key=self.api_key)
        return self._embed_client

    def _embed_text(self, text: str) -> Optional[bytes]:
        client = self._get_embed_client()
        if client is None or not text.strip():
            return None
        try:
            res = client.models.embed_content(
                model="gemini-embedding-001",
                contents=text[:2000],
            )
            vec = np.asarray(res.embeddings[0].values, dtype=np.float32)
            norm = float(np.linalg.norm(vec))
            if norm > 0:
                vec = vec / norm
            return vec.tobytes()
        except Exception:
            return None

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'preference',
                    content TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    use_count INTEGER NOT NULL DEFAULT 1,
                    embedding BLOB
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    content,
                    category,
                    content='memories',
                    content_rowid='id'
                );

                CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                    INSERT INTO memories_fts(rowid, content, category)
                    VALUES (new.id, new.content, new.category);
                END;

                CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, content, category)
                    VALUES ('delete', old.id, old.content, old.category);
                END;

                CREATE TABLE IF NOT EXISTS episodes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    app_class TEXT NOT NULL DEFAULT '',
                    window_title TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    embedding BLOB
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS episodes_fts USING fts5(
                    app_class,
                    window_title,
                    summary,
                    content='episodes',
                    content_rowid='id'
                );

                CREATE TRIGGER IF NOT EXISTS episodes_ai AFTER INSERT ON episodes BEGIN
                    INSERT INTO episodes_fts(rowid, app_class, window_title, summary)
                    VALUES (new.id, new.app_class, new.window_title, new.summary);
                END;
                """
            )
            # Migrate older DBs missing embedding column
            for tbl in ("memories", "episodes"):
                cols = {
                    r["name"]
                    for r in self._conn.execute(f"PRAGMA table_info({tbl})").fetchall()
                }
                if "embedding" not in cols:
                    self._conn.execute(f"ALTER TABLE {tbl} ADD COLUMN embedding BLOB")

    def _embed_async(self, table: str, row_id: int, text: str) -> None:
        def _worker() -> None:
            blob = self._embed_text(text)
            if blob is not None:
                with self._lock, self._conn:
                    self._conn.execute(
                        f"UPDATE {table} SET embedding = ? WHERE id = ?",
                        (blob, row_id),
                    )

        threading.Thread(target=_worker, daemon=True).start()

    def save_memory(self, content: str, category: str = "preference") -> int:
        """Persist a user preference, workflow, or fact and index its embedding."""
        now = time.time()
        clean = content.strip()
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO memories (category, content, created_at) VALUES (?, ?, ?)",
                (category, clean, now),
            )
            row_id = int(cur.lastrowid)
        self._embed_async("memories", row_id, f"[{category}] {clean}")
        return row_id

    def log_episode(self, app_class: str, window_title: str, summary: str = "") -> None:
        """Record an observed window/activity episode and index its embedding."""
        now = time.time()
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO episodes (ts, app_class, window_title, summary) VALUES (?, ?, ?, ?)",
                (now, app_class, window_title, summary),
            )
            row_id = int(cur.lastrowid)
        self._embed_async("episodes", row_id, f"{app_class} {window_title} {summary}".strip())

    def recall(self, query: str, limit: int = 8) -> dict[str, list[dict[str, Any]]]:
        """Hybrid RAG retrieval: semantic cosine similarity + FTS5 keyword search."""
        q_blob = self._embed_text(query)
        q_vec = np.frombuffer(q_blob, dtype=np.float32) if q_blob else None

        tokens = [t.strip() for t in query.replace('"', "").split() if t.strip()]
        fts_query = " OR ".join(f'"{t}"' for t in tokens[:8]) if tokens else ""

        with self._lock:
            mem_candidates = self._conn.execute(
                "SELECT id, category, content, created_at, embedding FROM memories ORDER BY id DESC LIMIT 200"
            ).fetchall()
            ep_candidates = self._conn.execute(
                "SELECT id, ts, app_class, window_title, summary, embedding FROM episodes ORDER BY ts DESC LIMIT 300"
            ).fetchall()

            fts_mem_ids: set[int] = set()
            fts_ep_ids: set[int] = set()
            if fts_query:
                try:
                    fts_mem_ids = {
                        r["rowid"]
                        for r in self._conn.execute(
                            "SELECT rowid FROM memories_fts WHERE memories_fts MATCH ? LIMIT ?",
                            (fts_query, limit * 2),
                        ).fetchall()
                    }
                    fts_ep_ids = {
                        r["rowid"]
                        for r in self._conn.execute(
                            "SELECT rowid FROM episodes_fts WHERE episodes_fts MATCH ? LIMIT ?",
                            (fts_query, limit * 2),
                        ).fetchall()
                    }
                except Exception:
                    pass

        def _score(row_id: int, emb_blob: Optional[bytes], fts_hits: set[int]) -> float:
            kw_score = 1.0 if row_id in fts_hits else 0.0
            if q_vec is not None and emb_blob:
                vec = np.frombuffer(emb_blob, dtype=np.float32)
                if vec.shape == q_vec.shape:
                    sim = float(np.dot(q_vec, vec))
                    return 0.7 * sim + 0.3 * kw_score
            return kw_score

        scored_mems = [
            (_score(r["id"], r["embedding"], fts_mem_ids), r)
            for r in mem_candidates
        ]
        scored_mems = [x for x in scored_mems if x[0] > 0.15]
        scored_mems.sort(key=lambda x: x[0], reverse=True)

        scored_eps = [
            (_score(r["id"], r["embedding"], fts_ep_ids), r)
            for r in ep_candidates
        ]
        scored_eps = [x for x in scored_eps if x[0] > 0.15]
        scored_eps.sort(key=lambda x: x[0], reverse=True)

        return {
            "memories": [
                {
                    "id": r["id"],
                    "category": r["category"],
                    "content": r["content"],
                    "score": round(score, 3),
                }
                for score, r in scored_mems[:limit]
            ],
            "episodes": [
                {
                    "ts": r["ts"],
                    "app_class": r["app_class"],
                    "window_title": r["window_title"],
                    "summary": r["summary"],
                    "score": round(score, 3),
                }
                for score, r in scored_eps[:limit]
            ],
        }

    def get_startup_context(self, max_memories: int = 15, max_episodes: int = 10) -> str:
        """Build a compact context block for session initialization."""
        with self._lock:
            mems = self._conn.execute(
                "SELECT category, content FROM memories ORDER BY use_count DESC, id DESC LIMIT ?",
                (max_memories,),
            ).fetchall()
            eps = self._conn.execute(
                "SELECT app_class, window_title, summary FROM episodes ORDER BY ts DESC LIMIT ?",
                (max_episodes,),
            ).fetchall()

        lines: list[str] = []
        if mems:
            lines.append("Learned user preferences & workflows:")
            for r in mems:
                lines.append(f"- [{r['category']}] {r['content']}")
        if eps:
            lines.append("\nRecent observed activity (most recent first):")
            for r in eps:
                detail = f" — {r['summary']}" if r["summary"] else ""
                lines.append(f"- [{r['app_class']}] {r['window_title']}{detail}")
        return "\n".join(lines)

    def close(self) -> None:
        with self._lock:
            self._conn.close()
