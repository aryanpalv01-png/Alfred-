"""Modular skill loader for Butler's expert operator playbooks."""

from __future__ import annotations

from pathlib import Path

_SKILLS_DIR = Path(__file__).parent


def load_skills() -> str:
    """Load all markdown skill playbooks from the skills directory."""
    parts: list[str] = []
    for path in sorted(_SKILLS_DIR.glob("*.md")):
        content = path.read_text(encoding="utf-8").strip()
        if content:
            parts.append(content)
    return "\n\n".join(parts)
