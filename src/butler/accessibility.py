"""AT-SPI2 accessibility tree inspector for exact UI element names, states, values, and bounding boxes."""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any

_ATSPI_SCRIPT = r"""
import json, sys
import gi
gi.require_version('Atspi', '2.0')
from gi.repository import Atspi

filter_text = sys.argv[1].lower() if len(sys.argv) > 1 else ""
max_items = int(sys.argv[2]) if len(sys.argv) > 2 else 80
screen_w = int(sys.argv[3]) if len(sys.argv) > 3 else 1920
screen_h = int(sys.argv[4]) if len(sys.argv) > 4 else 1080

INTERACTIVE_ROLES = {
    "push button", "toggle button", "link", "menu item", "check menu item",
    "radio menu item", "page tab", "entry", "password text", "text",
    "combo box", "check box", "radio button", "list item", "tree item",
    "spin button", "slider", "table cell", "heading", "document web",
}

def get_states(obj):
    ss = obj.get_state_set()
    names = []
    for st in (
        Atspi.StateType.FOCUSED,
        Atspi.StateType.SELECTED,
        Atspi.StateType.CHECKED,
        Atspi.StateType.EXPANDED,
        Atspi.StateType.EDITABLE,
        Atspi.StateType.SENSITIVE,
    ):
        if ss.contains(st):
            names.append(Atspi.StateType.get_value_nick(st))
    return names

def get_value_text(obj, role):
    try:
        ti = obj.get_text_iface()
        if ti and role in {"entry", "text", "password text", "document web"}:
            cnt = min(ti.get_character_count(), 120)
            if cnt > 0:
                return ti.get_text(0, cnt)
    except Exception:
        pass
    try:
        vi = obj.get_value_iface()
        if vi:
            return str(vi.get_current_value())
    except Exception:
        pass
    return ""

desktop = Atspi.get_desktop(0)
target_win = None

# Find the active window first
for i in range(desktop.get_child_count()):
    app = desktop.get_child_at_index(i)
    if not app:
        continue
    for j in range(app.get_child_count()):
        win = app.get_child_at_index(j)
        if not win:
            continue
        ss = win.get_state_set()
        if ss.contains(Atspi.StateType.ACTIVE):
            target_win = win
            break
    if target_win:
        break

roots = [target_win] if target_win else [
    desktop.get_child_at_index(i) for i in range(desktop.get_child_count())
]

items = []
stack = [(r, 0) for r in reversed(roots) if r is not None]

while stack and len(items) < max_items:
    node, depth = stack.pop()
    if depth > 16:
        continue
    try:
        role = node.get_role_name()
        name = (node.get_name() or "").strip()
        if role in INTERACTIVE_ROLES or name:
            comp = node.get_component_iface()
            if comp:
                ext = comp.get_extents(Atspi.CoordType.SCREEN)
                if ext.width > 0 and ext.height > 0 and ext.x >= 0 and ext.y >= 0:
                    val = get_value_text(node, role)
                    hay = f"{role} {name} {val}".lower()
                    if (not filter_text or filter_text in hay) and (role in INTERACTIVE_ROLES or filter_text):
                        cx = round(((ext.x + ext.width / 2.0) / screen_w) * 1000.0, 1)
                        cy = round(((ext.y + ext.height / 2.0) / screen_h) * 1000.0, 1)
                        items.append({
                            "role": role,
                            "name": name[:80],
                            "value": val[:80],
                            "states": get_states(node),
                            "x": ext.x,
                            "y": ext.y,
                            "w": ext.width,
                            "h": ext.height,
                            "cx": cx,
                            "cy": cy,
                        })
        cnt = min(node.get_child_count(), 120)
        for idx in range(cnt - 1, -1, -1):
            ch = node.get_child_at_index(idx)
            if ch is not None:
                stack.append((ch, depth + 1))
    except Exception:
        continue

print(json.dumps({"ok": True, "count": len(items), "elements": items}))
"""


def get_ui_tree(
    filter_text: str = "",
    max_items: int = 80,
    screen_w: int = 1920,
    screen_h: int = 1080,
) -> dict[str, Any]:
    """Query the focused window's AT-SPI2 accessibility tree via system python3."""
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return {"ok": False, "error": "No graphical display available for AT-SPI2."}
    try:
        proc = subprocess.run(
            [
                "/usr/bin/python3",
                "-c",
                _ATSPI_SCRIPT,
                filter_text,
                str(max_items),
                str(screen_w),
                str(screen_h),
            ],
            capture_output=True,
            text=True,
            timeout=2.5,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {
                "ok": False,
                "error": proc.stderr.strip() or f"AT-SPI exited with {proc.returncode}",
            }
        return json.loads(proc.stdout)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
