"""Semantic OS UI Blueprint engine: maps live AT-SPI2 elements to numbered IDs & exact coordinates."""

from __future__ import annotations

import difflib
from typing import Any, Optional

from .accessibility import get_ui_tree


class UIBlueprint:
    """Caches the latest AT-SPI2 UI blueprint and resolves elements by ID or fuzzy name."""

    def __init__(self) -> None:
        self._elements: list[dict[str, Any]] = []

    def refresh(
        self,
        filter_text: str = "",
        max_items: int = 100,
        screen_w: int = 1920,
        screen_h: int = 1080,
    ) -> dict[str, Any]:
        res = get_ui_tree(
            filter_text=filter_text,
            max_items=max_items,
            screen_w=screen_w,
            screen_h=screen_h,
        )
        if not res.get("ok"):
            return res

        raw_elements = res.get("elements", [])
        numbered: list[dict[str, Any]] = []
        compact_lines: list[str] = []
        for idx, el in enumerate(raw_elements, start=1):
            el_copy = dict(el)
            el_copy["id"] = idx
            numbered.append(el_copy)
            val_part = f' val="{el["value"]}"' if el.get("value") else ""
            state_part = f" [{','.join(el['states'])}]" if el.get("states") else ""
            px_cx = int(round(el["x"] + el["w"] / 2.0))
            px_cy = int(round(el["y"] + el["h"] / 2.0))
            el_copy["px_cx"] = px_cx
            el_copy["px_cy"] = px_cy
            compact_lines.append(
                f"#{idx} {el['role']} \"{el['name']}\"{val_part}{state_part} @({px_cx},{px_cy})"
            )

        self._elements = numbered
        return {
            "ok": True,
            "count": len(numbered),
            "blueprint": "\n".join(compact_lines),
        }

    def get_by_id(self, elem_id: int) -> Optional[dict[str, Any]]:
        for el in self._elements:
            if el.get("id") == elem_id:
                return el
        return None

    def find_best(
        self,
        target: str,
        roles: Optional[set[str]] = None,
        screen_w: int = 1920,
        screen_h: int = 1080,
    ) -> Optional[dict[str, Any]]:
        """Refresh blueprint and fuzzy-match an element by name/value."""
        res = self.refresh(filter_text="", max_items=120, screen_w=screen_w, screen_h=screen_h)
        if not res.get("ok") or not self._elements:
            return None

        needle = target.strip().lower()
        candidates = [
            el for el in self._elements
            if (not roles or el.get("role") in roles) and (el.get("name") or el.get("value"))
        ]
        if not candidates:
            candidates = self._elements

        # 1. Exact or substring match first
        exact = [el for el in candidates if el.get("name", "").strip().lower() == needle]
        if exact:
            return exact[0]

        sub = [
            el for el in candidates
            if needle in f"{el.get('name', '')} {el.get('value', '')}".lower()
        ]
        if sub:
            # Prefer shorter/closer name match
            sub.sort(key=lambda e: len(e.get("name", "")))
            return sub[0]

        # 2. Fuzzy match fallback
        best_score = 0.0
        best_el: Optional[dict[str, Any]] = None
        for el in candidates:
            hay = f"{el.get('name', '')} {el.get('value', '')}".strip().lower()
            score = difflib.SequenceMatcher(None, needle, hay).ratio()
            if score > best_score:
                best_score = score
                best_el = el

        return best_el if best_score >= 0.45 else None
