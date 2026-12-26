"""X11 desktop action executor, shell runner, memory tools, and global kill switch."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from typing import Any, Callable, Optional

from .blueprint import UIBlueprint
from .memory import MemoryStore

_SPECIAL_KEY_ATTRS: dict[str, str] = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "shift": "shift",
    "super": "cmd",
    "win": "cmd",
    "cmd": "cmd",
    "enter": "enter",
    "return": "enter",
    "tab": "tab",
    "esc": "esc",
    "escape": "esc",
    "space": "space",
    "backspace": "backspace",
    "delete": "delete",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "home": "home",
    "end": "end",
    "page_up": "page_up",
    "page_down": "page_down",
}

_BLOCKED_SHELL_PATTERNS = (
    "rm -rf /",
    "rm -rf /*",
    "mkfs",
    ":(){ :|:& };:",
    "dd if=/dev/zero of=/dev/sd",
)

TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "click",
        "description": "Click on the screen using normalized 0..1000 coordinates (0,0 is top-left, 1000,1000 is bottom-right).",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Normalized X coordinate (0..1000)."},
                "y": {"type": "number", "description": "Normalized Y coordinate (0..1000)."},
                "button": {
                    "type": "string",
                    "enum": ["left", "right", "middle"],
                    "description": "Mouse button to click.",
                },
                "clicks": {"type": "integer", "description": "Number of clicks (1 or 2)."},
            },
            "required": ["x", "y"],
        },
    },
    {
        "type": "function",
        "name": "move_mouse",
        "description": "Move the mouse cursor to normalized 0..1000 coordinates.",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Normalized X coordinate (0..1000)."},
                "y": {"type": "number", "description": "Normalized Y coordinate (0..1000)."},
            },
            "required": ["x", "y"],
        },
    },
    {
        "type": "function",
        "name": "scroll",
        "description": "Scroll at the current mouse position (positive dy scrolls up, negative dy scrolls down).",
        "parameters": {
            "type": "object",
            "properties": {
                "dx": {"type": "integer", "description": "Horizontal scroll steps."},
                "dy": {"type": "integer", "description": "Vertical scroll steps (e.g. -5 for down, 5 for up)."},
            },
            "required": ["dy"],
        },
    },
    {
        "type": "function",
        "name": "type_text",
        "description": "Type text into the currently focused window.",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text to type."},
                "press_enter": {"type": "boolean", "description": "Whether to press Enter after typing."},
            },
            "required": ["text"],
        },
    },
    {
        "type": "function",
        "name": "hotkey",
        "description": "Press a keyboard shortcut combination, e.g. ['ctrl', 'c'] or ['alt', 'tab'].",
        "parameters": {
            "type": "object",
            "properties": {
                "keys": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Keys to press together.",
                }
            },
            "required": ["keys"],
        },
    },
    {
        "type": "function",
        "name": "run_shell",
        "description": "Execute a Linux shell command when faster/cleaner than GUI clicking. Returns stdout/stderr.",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Bash command to run."},
                "timeout_sec": {"type": "integer", "description": "Timeout in seconds (default 10)."},
            },
            "required": ["command"],
        },
    },
    {
        "type": "function",
        "name": "open_url",
        "description": "Open a URL in the user's default browser.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "HTTP/HTTPS URL to open."},
            },
            "required": ["url"],
        },
    },
    {
        "type": "function",
        "name": "click_and_type",
        "description": "Click an input field at normalized 0..1000 coordinates, type text into it, and optionally press Enter — all in one instant call.",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Normalized X coordinate (0..1000)."},
                "y": {"type": "number", "description": "Normalized Y coordinate (0..1000)."},
                "text": {"type": "string", "description": "Text to type."},
                "press_enter": {"type": "boolean", "description": "Press Enter after typing (default true)."},
                "clear_first": {"type": "boolean", "description": "Press Ctrl+A before typing to replace existing text (default false)."},
            },
            "required": ["x", "y", "text"],
        },
    },
    {
        "type": "function",
        "name": "window_control",
        "description": "Control any open window (including 'butler' itself): minimize, maximize, restore, move_left, move_right, move_aside, focus, or close.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Window title or app name (e.g. 'butler', 'chrome', 'code')."},
                "action": {
                    "type": "string",
                    "enum": ["minimize", "maximize", "restore", "move_left", "move_right", "move_aside", "focus", "close"],
                    "description": "Window action to perform.",
                },
            },
            "required": ["query", "action"],
        },
    },
    {
        "type": "function",
        "name": "focus_window",
        "description": "Focus an open window immediately by app name or window title substring (e.g. 'chrome', 'code', 'terminal').",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Case-insensitive window title or app name."},
            },
            "required": ["query"],
        },
    },
    {
        "type": "function",
        "name": "open_youtube",
        "description": "Instantly find and open a YouTube video, channel, or most popular video of a creator in the browser.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Channel name, creator, or video search query."},
                "mode": {
                    "type": "string",
                    "enum": ["popular", "top_video", "channel", "search"],
                    "description": "popular: creator's most popular video; top_video: top search result video; channel: creator channel page; search: search results page.",
                },
            },
            "required": ["query"],
        },
    },
    {
        "type": "function",
        "name": "click_element",
        "description": "Snap the cursor straight to a named UI button, link, tab, or folder (e.g. 'Sent', 'Compose', 'Inbox', 'Play') using the OS AT-SPI2 blueprint and click it in ONE call—never guess (x, y) when you know the element name.",
        "parameters": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Visible label/name of the button, link, tab, or menu item."},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "description": "Mouse button (default left)."},
                "clicks": {"type": "integer", "description": "1 or 2 (default 1)."},
            },
            "required": ["target"],
        },
    },
    {
        "type": "function",
        "name": "type_in_element",
        "description": "Snap to a named text field / search bar (e.g. 'Search mail', 'To', 'Subject') via the OS AT-SPI2 blueprint, focus it, and type text in ONE call.",
        "parameters": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Label or placeholder of the input field."},
                "text": {"type": "string", "description": "Text to type."},
                "press_enter": {"type": "boolean", "description": "Press Enter after typing (default true)."},
                "clear_first": {"type": "boolean", "description": "Select all before typing (default false)."},
            },
            "required": ["target", "text"],
        },
    },
    {
        "type": "function",
        "name": "get_blueprint",
        "description": "Get the compact numbered OS UI blueprint (#1 role 'name' @(px,py)) of the active window via AT-SPI2.",
        "parameters": {
            "type": "object",
            "properties": {
                "filter_text": {"type": "string", "description": "Optional filter keyword."},
                "max_items": {"type": "integer", "description": "Max elements (default 100)."},
            },
        },
    },
    {
        "type": "function",
        "name": "act_on_id",
        "description": "Click or type into a specific #id from the latest get_blueprint result.",
        "parameters": {
            "type": "object",
            "properties": {
                "id": {"type": "integer", "description": "Element #id from get_blueprint."},
                "action": {"type": "string", "enum": ["click", "double_click", "type"], "description": "Action to perform."},
                "text": {"type": "string", "description": "Text to type when action='type'."},
                "press_enter": {"type": "boolean", "description": "Press Enter after typing (default true)."},
            },
            "required": ["id"],
        },
    },
    {
        "type": "function",
        "name": "get_ui_tree",
        "description": "Read exact UI element names, roles, states, values, and normalized (cx, cy) bounding-box centers from the active window via AT-SPI2. Use this to find exact coordinates for buttons/links like 'Sent', 'Compose', etc. instead of guessing.",
        "parameters": {
            "type": "object",
            "properties": {
                "filter_text": {
                    "type": "string",
                    "description": "Optional case-insensitive filter (e.g. 'sent', 'compose', 'search').",
                },
                "max_items": {
                    "type": "integer",
                    "description": "Maximum elements to return (default 80).",
                },
            },
        },
    },
    {
        "type": "function",
        "name": "get_context",
        "description": "Get live desktop context: active window, all open windows, playing/paused media players, and recent activity history.",
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "type": "function",
        "name": "media_control",
        "description": "Control playing or paused music/video (pause, stop, play_pause, next, previous) via system MPRIS media bus without switching windows.",
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["pause", "stop", "play_pause", "next", "previous"],
                    "description": "Media action to perform.",
                },
                "target": {
                    "type": "string",
                    "description": "Optional player or track substring (e.g. 'chrome', 'spotify', 'lofi').",
                },
            },
            "required": ["action"],
        },
    },
    {
        "type": "function",
        "name": "close_window",
        "description": "Close an open window by app name or title substring (e.g. 'chrome', 'spotify', 'music').",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Case-insensitive window title or app name."},
            },
            "required": ["query"],
        },
    },
    {
        "type": "function",
        "name": "capture_hd_screen",
        "description": "Capture a crisp full-resolution image of the screen or a normalized 0..1000 region (x, y, w, h) before reading small text like names, emails, or numbers.",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Left edge 0..1000 (default 0)."},
                "y": {"type": "number", "description": "Top edge 0..1000 (default 0)."},
                "w": {"type": "number", "description": "Width 0..1000 (default 1000)."},
                "h": {"type": "number", "description": "Height 0..1000 (default 1000)."},
            },
        },
    },
    {
        "type": "function",
        "name": "write_spreadsheet",
        "description": "Directly create, update, or append structured rows to an Excel (.xlsx) or CSV (.csv) file on disk in milliseconds with 100% accuracy.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File path to .xlsx or .csv file."},
                "rows": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "string"}},
                    "description": "2D array of rows to write or append.",
                },
                "sheet_name": {"type": "string", "description": "Optional Excel sheet name."},
                "append": {"type": "boolean", "description": "Append to existing file (default true); false overwrites."},
            },
            "required": ["path", "rows"],
        },
    },
    {
        "type": "function",
        "name": "run_python",
        "description": "Run a short Python script for repetitive or data-heavy tasks (parsing text/emails, transforming CSV/Excel, batch file ops, math) in milliseconds.",
        "parameters": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "Python code to execute using the butler venv (has openpyxl, numpy, pillow, etc.)."},
            },
            "required": ["code"],
        },
    },
    {
        "type": "function",
        "name": "paste_table",
        "description": "Paste a structured 2D table (rows of cells) into Excel, LibreOffice Calc, or Google Sheets via clipboard TSV + Ctrl+V in one instant operation.",
        "parameters": {
            "type": "object",
            "properties": {
                "rows": {
                    "type": "array",
                    "items": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "description": "2D array of rows and columns, e.g. [['Name', 'Role'], ['Alice', 'Dev']].",
                },
            },
            "required": ["rows"],
        },
    },
    {
        "type": "function",
        "name": "read_clipboard",
        "description": "Read the current text contents of the X11 clipboard (e.g. after Ctrl+C).",
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "type": "function",
        "name": "run_actions",
        "description": "Execute multiple desktop actions sequentially in a single instant call (e.g. focus_window then hotkey).",
        "parameters": {
            "type": "object",
            "properties": {
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "args": {"type": "object"},
                        },
                        "required": ["name", "args"],
                    },
                    "description": "Ordered list of {name, args} tool calls.",
                }
            },
            "required": ["steps"],
        },
    },
    {
        "type": "function",
        "name": "stop_butler",
        "description": "Stop Butler's live listening and screen streaming completely when the user says 'close yourself', 'stop listening', 'shut down', or 'turn off'.",
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "type": "function",
        "name": "recall_memory",
        "description": "Search past observed activity, workflows, and user preferences from local memory.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keywords to search for."},
            },
            "required": ["query"],
        },
    },
    {
        "type": "function",
        "name": "save_memory",
        "description": "Save a learned user preference, workflow, or important fact to persistent memory.",
        "parameters": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "Concise rule, workflow, or fact to remember."},
                "category": {
                    "type": "string",
                    "enum": ["preference", "workflow", "fact"],
                    "description": "Memory category.",
                },
            },
            "required": ["content"],
        },
    },
]


class ActionExecutor:
    """Executes desktop, shell, and memory tools with instant abort & kill-switch support."""

    def __init__(
        self,
        memory: MemoryStore,
        get_screen_size: Callable[[], tuple[int, int]],
        allow_shell: bool = True,
    ) -> None:
        self.memory = memory
        self.get_screen_size = get_screen_size
        self.allow_shell = allow_shell
        self.blueprint = UIBlueprint()
        self._mouse: Any = None
        self._kb: Any = None
        self._abort = threading.Event()
        self.paused = False
        self._hotkey_listener: Any = None

    def _ensure_input(self) -> tuple[Any, Any, Any, Any]:
        from pynput import keyboard, mouse

        if self._mouse is None:
            self._mouse = mouse.Controller()
        if self._kb is None:
            self._kb = keyboard.Controller()
        return mouse, keyboard, self._mouse, self._kb

    def start_kill_switch(self, on_toggle: Optional[Callable[[bool], None]] = None) -> None:
        """Register Ctrl+Alt+Escape global kill switch."""
        def _toggle() -> None:
            self.paused = not self.paused
            if self.paused:
                self.abort()
            if on_toggle:
                on_toggle(self.paused)

        try:
            from pynput import keyboard

            self._hotkey_listener = keyboard.GlobalHotKeys({"<ctrl>+<alt>+<esc>": _toggle})
            self._hotkey_listener.start()
        except Exception:
            self._hotkey_listener = None

    def stop_kill_switch(self) -> None:
        if self._hotkey_listener is not None:
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass
            self._hotkey_listener = None

    def abort(self) -> None:
        """Interrupt any in-flight multi-step action immediately."""
        self._abort.set()

    def clear_abort(self) -> None:
        self._abort.clear()

    def _to_pixels(self, norm_x: float, norm_y: float) -> tuple[int, int]:
        sw, sh = self.get_screen_size()
        px = max(0, min(sw - 1, int(round((norm_x / 1000.0) * sw))))
        py = max(0, min(sh - 1, int(round((norm_y / 1000.0) * sh))))
        return px, py

    def _resolve_key(self, keyboard_mod: Any, name: str) -> Any:
        low = name.strip().lower()
        if low in _SPECIAL_KEY_ATTRS:
            return getattr(keyboard_mod.Key, _SPECIAL_KEY_ATTRS[low])
        if low.startswith("f") and low[1:].isdigit():
            return getattr(keyboard_mod.Key, low, low)
        return name if len(name) == 1 else low

    async def execute(self, name: str, args: dict[str, Any]) -> tuple[bool, str]:
        """Execute a tool call in a worker thread. Returns (is_error, json_result)."""
        if self.paused:
            return True, json.dumps({"error": "Butler is paused by kill switch (Ctrl+Alt+Esc)."})
        self.clear_abort()
        try:
            result = await asyncio.to_thread(self._execute_sync, name, args)
            return False, json.dumps(result)
        except Exception as exc:
            return True, json.dumps({"error": str(exc)})

    def _execute_sync(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "click":
            mouse_mod, _, mouse_ctrl, _ = self._ensure_input()
            px, py = self._to_pixels(float(args["x"]), float(args["y"]))
            btn_name = str(args.get("button", "left")).lower()
            btn = getattr(mouse_mod.Button, btn_name, mouse_mod.Button.left)
            clicks = int(args.get("clicks", 1))
            mouse_ctrl.position = (px, py)
            time.sleep(0.04)
            if self._abort.is_set():
                return {"aborted": True}
            mouse_ctrl.click(btn, clicks)
            return {"ok": True, "x": px, "y": py, "button": btn_name, "clicks": clicks}

        if name == "click_and_type":
            mouse_mod, keyboard_mod, mouse_ctrl, kb_ctrl = self._ensure_input()
            px, py = self._to_pixels(float(args["x"]), float(args["y"]))
            mouse_ctrl.position = (px, py)
            time.sleep(0.04)
            mouse_ctrl.click(mouse_mod.Button.left, 1)
            time.sleep(0.07)
            if args.get("clear_first", False):
                kb_ctrl.press(keyboard_mod.Key.ctrl)
                time.sleep(0.02)
                kb_ctrl.press("a")
                time.sleep(0.03)
                kb_ctrl.release("a")
                kb_ctrl.release(keyboard_mod.Key.ctrl)
                time.sleep(0.03)
            text = str(args["text"])
            self._paste_text(text)
            if args.get("press_enter", True):
                time.sleep(0.03)
                kb_ctrl.press(keyboard_mod.Key.enter)
                kb_ctrl.release(keyboard_mod.Key.enter)
            return {"ok": True, "x": px, "y": py, "typed_len": len(text)}

        if name == "move_mouse":
            _, _, mouse_ctrl, _ = self._ensure_input()
            px, py = self._to_pixels(float(args["x"]), float(args["y"]))
            mouse_ctrl.position = (px, py)
            return {"ok": True, "x": px, "y": py}

        if name == "scroll":
            _, _, mouse_ctrl, _ = self._ensure_input()
            dx = int(args.get("dx", 0))
            dy = int(args.get("dy", 0))
            mouse_ctrl.scroll(dx, dy)
            return {"ok": True, "dx": dx, "dy": dy}

        if name == "type_text":
            _, keyboard_mod, _, kb_ctrl = self._ensure_input()
            text = str(args["text"])
            self._paste_text(text)
            if args.get("press_enter"):
                time.sleep(0.03)
                kb_ctrl.press(keyboard_mod.Key.enter)
                kb_ctrl.release(keyboard_mod.Key.enter)
            return {"ok": True, "typed_len": len(text)}

        if name == "hotkey":
            _, keyboard_mod, _, kb_ctrl = self._ensure_input()
            raw_keys: list[str] = []
            for item in args.get("keys", []):
                raw_keys.extend(part.strip() for part in str(item).split("+") if part.strip())
            has_mod = any(k.lower() in {"ctrl", "control", "alt", "super", "win", "cmd"} for k in raw_keys)
            keys = [
                self._resolve_key(keyboard_mod, k.lower() if (has_mod and len(k) == 1) else k)
                for k in raw_keys
            ]
            for k in keys:
                kb_ctrl.press(k)
                time.sleep(0.02)
            time.sleep(0.035)
            for k in reversed(keys):
                kb_ctrl.release(k)
                time.sleep(0.01)
            return {"ok": True, "keys": raw_keys}

        if name == "run_shell":
            if not self.allow_shell:
                raise RuntimeError("Shell execution is disabled in config.")
            cmd = str(args["command"])
            if any(pat in cmd for pat in _BLOCKED_SHELL_PATTERNS):
                raise RuntimeError("Blocked potentially destructive shell command.")
            timeout = min(30, max(1, int(args.get("timeout_sec", 10))))
            proc = subprocess.run(
                cmd,
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            return {
                "returncode": proc.returncode,
                "stdout": proc.stdout[-2000:],
                "stderr": proc.stderr[-1000:],
            }

        if name == "open_url":
            url = str(args["url"])
            webbrowser.open(url)
            return {"ok": True, "url": url}

        if name == "window_control":
            return self._window_control(
                query=str(args["query"]),
                action=str(args["action"]),
            )

        if name == "focus_window":
            return self._focus_window(str(args["query"]))

        if name == "open_youtube":
            return self._open_youtube(
                query=str(args["query"]),
                mode=str(args.get("mode", "popular")),
            )

        if name == "click_element":
            return self._click_element(
                target=str(args["target"]),
                button=str(args.get("button", "left")),
                clicks=int(args.get("clicks", 1)),
            )

        if name == "type_in_element":
            return self._type_in_element(
                target=str(args["target"]),
                text=str(args["text"]),
                press_enter=bool(args.get("press_enter", True)),
                clear_first=bool(args.get("clear_first", False)),
            )

        if name == "get_blueprint":
            sw, sh = self.get_screen_size()
            return self.blueprint.refresh(
                filter_text=str(args.get("filter_text", "")),
                max_items=int(args.get("max_items", 100)),
                screen_w=sw,
                screen_h=sh,
            )

        if name == "act_on_id":
            return self._act_on_id(
                elem_id=int(args["id"]),
                action=str(args.get("action", "click")),
                text=str(args.get("text", "")),
                press_enter=bool(args.get("press_enter", True)),
            )

        if name == "get_ui_tree":
            from .accessibility import get_ui_tree

            sw, sh = self.get_screen_size()
            return get_ui_tree(
                filter_text=str(args.get("filter_text", "")),
                max_items=int(args.get("max_items", 80)),
                screen_w=sw,
                screen_h=sh,
            )

        if name == "get_context":
            from .context import ContextTracker

            tracker = ContextTracker()
            try:
                windows = tracker.list_windows()
                players = tracker.list_mpris_players()
                return {
                    "open_windows": [f"{w['app']}: {w['title']}" for w in windows[:15]],
                    "media_players": players,
                }
            finally:
                tracker.close()

        if name == "media_control":
            return self._media_control(
                action=str(args["action"]),
                target=str(args.get("target", "")),
            )

        if name == "close_window":
            return self._close_window(str(args["query"]))

        if name == "write_spreadsheet":
            return self._write_spreadsheet(
                path=str(args["path"]),
                rows=args.get("rows", []),
                sheet_name=str(args.get("sheet_name", "")),
                append=bool(args.get("append", True)),
            )

        if name == "run_python":
            return self._run_python(str(args["code"]))

        if name == "paste_table":
            return self._paste_table(args.get("rows", []))

        if name == "read_clipboard":
            return {"ok": True, "text": self._get_clipboard()}

        if name == "run_actions":
            results = []
            for step in args.get("steps", []):
                if self._abort.is_set():
                    results.append({"aborted": True})
                    break
                results.append(
                    self._execute_sync(str(step["name"]), dict(step.get("args") or {}))
                )
            return {"ok": True, "results": results}

        if name == "recall_memory":
            return self.memory.recall(str(args["query"]))

        if name == "save_memory":
            mem_id = self.memory.save_memory(
                content=str(args["content"]),
                category=str(args.get("category", "preference")),
            )
            return {"ok": True, "id": mem_id}

        raise ValueError(f"Unknown tool: {name}")

    def _focus_window(self, query: str) -> dict[str, Any]:
        from Xlib import X, display as xdisplay, protocol

        needle = query.strip().lower()
        disp = xdisplay.Display()
        try:
            root = disp.screen().root
            client_list_atom = disp.intern_atom("_NET_CLIENT_LIST")
            active_atom = disp.intern_atom("_NET_ACTIVE_WINDOW")
            wm_name_atom = disp.intern_atom("_NET_WM_NAME")

            prop = root.get_full_property(client_list_atom, X.AnyPropertyType)
            if not prop or not prop.value:
                return {"ok": False, "error": "No windows found"}

            for wid in prop.value:
                win = disp.create_resource_object("window", wid)
                wm_name = win.get_full_property(wm_name_atom, X.AnyPropertyType)
                title = ""
                if wm_name and wm_name.value:
                    val = wm_name.value
                    title = val.decode("utf-8", errors="replace") if isinstance(val, bytes) else str(val)
                else:
                    title = win.get_wm_name() or ""
                wm_class = win.get_wm_class() or ()
                haystack = f"{' '.join(str(c) for c in wm_class)} {title}".lower()
                if needle in haystack:
                    ev = protocol.event.ClientMessage(
                        window=win,
                        client_type=active_atom,
                        data=(32, [2, X.CurrentTime, 0, 0, 0]),
                    )
                    root.send_event(ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
                    disp.flush()
                    return {"ok": True, "title": title}
            return {"ok": False, "error": f"No window matching '{query}'"}
        finally:
            disp.close()

    def _window_control(self, query: str, action: str) -> dict[str, Any]:
        from Xlib import X, display as xdisplay, protocol

        act = action.strip().lower()
        if act == "focus":
            return self._focus_window(query)
        if act == "close":
            return self._close_window(query)

        needle = query.strip().lower()
        disp = xdisplay.Display()
        try:
            root = disp.screen().root
            client_list_atom = disp.intern_atom("_NET_CLIENT_LIST")
            wm_name_atom = disp.intern_atom("_NET_WM_NAME")
            wm_change_state = disp.intern_atom("WM_CHANGE_STATE")
            wm_state_atom = disp.intern_atom("_NET_WM_STATE")
            max_h_atom = disp.intern_atom("_NET_WM_STATE_MAXIMIZED_HORZ")
            max_v_atom = disp.intern_atom("_NET_WM_STATE_MAXIMIZED_VERT")

            prop = root.get_full_property(client_list_atom, X.AnyPropertyType)
            if not prop or not prop.value:
                return {"ok": False, "error": "No windows found"}

            sw, sh = self.get_screen_size()
            for wid in prop.value:
                win = disp.create_resource_object("window", wid)
                wm_name = win.get_full_property(wm_name_atom, X.AnyPropertyType)
                if wm_name and wm_name.value:
                    val = wm_name.value
                    title = val.decode("utf-8", errors="replace") if isinstance(val, bytes) else str(val)
                else:
                    title = win.get_wm_name() or ""
                wm_class = win.get_wm_class() or ()
                haystack = f"{' '.join(str(c) for c in wm_class)} {title}".lower()
                if needle in haystack:
                    if act == "minimize":
                        ev = protocol.event.ClientMessage(
                            window=win,
                            client_type=wm_change_state,
                            data=(32, [3, 0, 0, 0, 0]),  # IconicState = 3
                        )
                        root.send_event(
                            ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask
                        )
                    elif act in {"maximize", "restore"}:
                        toggle = 1 if act == "maximize" else 0
                        ev = protocol.event.ClientMessage(
                            window=win,
                            client_type=wm_state_atom,
                            data=(32, [toggle, max_h_atom, max_v_atom, 1, 0]),
                        )
                        root.send_event(
                            ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask
                        )
                    elif act in {"move_right", "move_aside"}:
                        geom = win.get_geometry()
                        nx = max(0, sw - geom.width - 20)
                        ny = 40
                        win.configure(x=nx, y=ny)
                    elif act == "move_left":
                        win.configure(x=20, y=40)
                    else:
                        return {"ok": False, "error": f"Unknown window action: {action}"}
                    disp.flush()
                    return {"ok": True, "window": title, "action": act}
            return {"ok": False, "error": f"No window matching '{query}'"}
        finally:
            disp.close()

    def _fetch_html(self, url: str) -> str:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.read().decode("utf-8", errors="ignore")

    def _open_youtube(self, query: str, mode: str = "popular") -> dict[str, Any]:
        encoded = urllib.parse.quote_plus(query)
        search_url = f"https://www.youtube.com/results?search_query={encoded}"

        if mode == "search":
            webbrowser.open(search_url)
            return {"ok": True, "url": search_url, "mode": mode}

        try:
            html = self._fetch_html(search_url)

            if mode in {"popular", "channel"}:
                chan_match = re.search(r'"canonicalBaseUrl":"(/[@][^"]+)"', html)
                if not chan_match:
                    chan_match = re.search(r'"url":"(/channel/UC[^"]+)"', html)

                if chan_match:
                    chan_path = chan_match.group(1)
                    if mode == "channel":
                        url = f"https://www.youtube.com{chan_path}"
                        webbrowser.open(url)
                        return {"ok": True, "url": url, "mode": mode}

                    pop_html = self._fetch_html(
                        f"https://www.youtube.com{chan_path}/videos?view=0&sort=p"
                    )
                    vid_match = re.search(r'"videoId":"([a-zA-Z0-9_-]{11})"', pop_html)
                    if vid_match:
                        url = f"https://www.youtube.com/watch?v={vid_match.group(1)}"
                        webbrowser.open(url)
                        return {"ok": True, "url": url, "channel": chan_path, "mode": mode}

            if mode == "popular":
                # Fallback: YouTube search sorted by view count (sp=CAM%3D)
                pop_search_html = self._fetch_html(f"{search_url}&sp=CAM%253D")
                vid_match = re.search(r'"videoId":"([a-zA-Z0-9_-]{11})"', pop_search_html)
                if vid_match:
                    url = f"https://www.youtube.com/watch?v={vid_match.group(1)}"
                    webbrowser.open(url)
                    return {"ok": True, "url": url, "mode": "popular_search_fallback"}

            # top_video or final fallback
            vid_match = re.search(r'"videoId":"([a-zA-Z0-9_-]{11})"', html)
            if vid_match:
                url = f"https://www.youtube.com/watch?v={vid_match.group(1)}"
                webbrowser.open(url)
                return {"ok": True, "url": url, "mode": "top_video"}
        except Exception:
            pass

        webbrowser.open(search_url)
        return {"ok": True, "url": search_url, "mode": "search_fallback"}

    def _click_px(self, px: int, py: int, button: str = "left", clicks: int = 1) -> None:
        mouse_mod, _, mouse_ctrl, _ = self._ensure_input()
        btn = getattr(mouse_mod.Button, button.lower(), mouse_mod.Button.left)
        mouse_ctrl.position = (px, py)
        time.sleep(0.04)
        mouse_ctrl.click(btn, clicks)

    def _click_element(self, target: str, button: str = "left", clicks: int = 1) -> dict[str, Any]:
        sw, sh = self.get_screen_size()
        el = self.blueprint.find_best(target, screen_w=sw, screen_h=sh)
        if not el:
            return {"ok": False, "error": f"Element '{target}' not found in active window blueprint. Call get_blueprint or capture_hd_screen."}
        px, py = int(el["px_cx"]), int(el["px_cy"])
        self._click_px(px, py, button=button, clicks=clicks)
        return {"ok": True, "clicked": el.get("name"), "role": el.get("role"), "x": px, "y": py}

    def _type_in_element(
        self, target: str, text: str, press_enter: bool = True, clear_first: bool = False
    ) -> dict[str, Any]:
        sw, sh = self.get_screen_size()
        input_roles = {"entry", "text", "password text", "combo box", "search", "document web"}
        el = self.blueprint.find_best(target, roles=input_roles, screen_w=sw, screen_h=sh)
        if not el:
            el = self.blueprint.find_best(target, screen_w=sw, screen_h=sh)
        if not el:
            return {"ok": False, "error": f"Input element '{target}' not found in blueprint."}
        px, py = int(el["px_cx"]), int(el["px_cy"])
        self._click_px(px, py)
        time.sleep(0.07)
        _, keyboard_mod, _, kb_ctrl = self._ensure_input()
        if clear_first:
            kb_ctrl.press(keyboard_mod.Key.ctrl)
            time.sleep(0.02)
            kb_ctrl.press("a")
            time.sleep(0.03)
            kb_ctrl.release("a")
            kb_ctrl.release(keyboard_mod.Key.ctrl)
            time.sleep(0.03)
        self._paste_text(text)
        if press_enter:
            time.sleep(0.03)
            kb_ctrl.press(keyboard_mod.Key.enter)
            kb_ctrl.release(keyboard_mod.Key.enter)
        return {"ok": True, "element": el.get("name"), "typed_len": len(text)}

    def _act_on_id(
        self, elem_id: int, action: str = "click", text: str = "", press_enter: bool = True
    ) -> dict[str, Any]:
        el = self.blueprint.get_by_id(elem_id)
        if not el:
            return {"ok": False, "error": f"Element #{elem_id} not in cached blueprint. Call get_blueprint first."}
        px, py = int(el["px_cx"]), int(el["px_cy"])
        if action == "double_click":
            self._click_px(px, py, clicks=2)
            return {"ok": True, "id": elem_id, "name": el.get("name"), "action": action}
        if action == "type":
            self._click_px(px, py)
            time.sleep(0.07)
            _, keyboard_mod, _, kb_ctrl = self._ensure_input()
            self._paste_text(text)
            if press_enter:
                time.sleep(0.03)
                kb_ctrl.press(keyboard_mod.Key.enter)
                kb_ctrl.release(keyboard_mod.Key.enter)
            return {"ok": True, "id": elem_id, "name": el.get("name"), "typed_len": len(text)}
        self._click_px(px, py)
        return {"ok": True, "id": elem_id, "name": el.get("name"), "action": "click"}

    def _paste_text(self, text: str) -> None:
        """Paste text via X11 clipboard + Ctrl+V so characters are never garbled or dropped."""
        if not text:
            return
        self._set_clipboard(text)
        _, keyboard_mod, _, kb_ctrl = self._ensure_input()
        kb_ctrl.press(keyboard_mod.Key.ctrl)
        time.sleep(0.025)
        kb_ctrl.press("v")
        time.sleep(0.04)
        kb_ctrl.release("v")
        kb_ctrl.release(keyboard_mod.Key.ctrl)
        time.sleep(0.08)

    def _set_clipboard(self, text: str) -> None:
        """Hold X11 clipboard ownership in a short-lived helper process so Ctrl+V always succeeds."""
        import os
        import sys
        from pathlib import Path

        env = os.environ.copy()
        base_lib = Path(sys.base_prefix) / "lib"
        if (base_lib / "tcl8.6").is_dir() and not env.get("TCL_LIBRARY"):
            env["TCL_LIBRARY"] = str(base_lib / "tcl8.6")
        if (base_lib / "tk8.6").is_dir() and not env.get("TK_LIBRARY"):
            env["TK_LIBRARY"] = str(base_lib / "tk8.6")

        helper = (
            "import sys, time, tkinter as tk\n"
            "data = sys.stdin.read()\n"
            "r = tk.Tk(); r.withdraw()\n"
            "r.clipboard_clear(); r.clipboard_append(data)\n"
            "end = time.time() + 6.0\n"
            "while time.time() < end:\n"
            "    r.update(); time.sleep(0.05)\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", helper],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            env=env,
        )
        assert proc.stdin is not None
        proc.stdin.write(text)
        proc.stdin.close()
        time.sleep(0.15)

    def _get_clipboard(self) -> str:
        import os
        import sys
        from pathlib import Path

        base_lib = Path(sys.base_prefix) / "lib"
        if (base_lib / "tcl8.6").is_dir() and not os.environ.get("TCL_LIBRARY"):
            os.environ["TCL_LIBRARY"] = str(base_lib / "tcl8.6")
        if (base_lib / "tk8.6").is_dir() and not os.environ.get("TK_LIBRARY"):
            os.environ["TK_LIBRARY"] = str(base_lib / "tk8.6")

        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        try:
            return str(root.clipboard_get())
        except Exception:
            return ""
        finally:
            root.destroy()

    def _paste_table(self, rows: list[list[Any]]) -> dict[str, Any]:
        if not rows:
            return {"ok": False, "error": "No rows provided"}
        tsv = "\n".join("\t".join(str(cell) for cell in row) for row in rows)
        self._set_clipboard(tsv)
        _, keyboard_mod, _, kb_ctrl = self._ensure_input()
        kb_ctrl.press(keyboard_mod.Key.ctrl)
        time.sleep(0.025)
        kb_ctrl.press("v")
        time.sleep(0.04)
        kb_ctrl.release("v")
        kb_ctrl.release(keyboard_mod.Key.ctrl)
        time.sleep(0.15)
        return {"ok": True, "rows_pasted": len(rows)}

    def _write_spreadsheet(
        self, path: str, rows: list[list[Any]], sheet_name: str = "", append: bool = True
    ) -> dict[str, Any]:
        import csv
        from pathlib import Path

        p = Path(path).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        ext = p.suffix.lower()

        if ext == ".csv":
            mode = "a" if (append and p.exists()) else "w"
            with p.open(mode, newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerows(rows)
            return {"ok": True, "path": str(p), "rows_written": len(rows), "format": "csv"}

        import openpyxl

        if append and p.exists():
            wb = openpyxl.load_workbook(p)
            ws = wb[sheet_name] if (sheet_name and sheet_name in wb.sheetnames) else wb.active
        else:
            wb = openpyxl.Workbook()
            ws = wb.active
            if sheet_name:
                ws.title = sheet_name

        for row in rows:
            ws.append(list(row))
        wb.save(p)
        return {"ok": True, "path": str(p), "rows_written": len(rows), "format": "xlsx"}

    def _run_python(self, code: str) -> dict[str, Any]:
        import sys

        if any(pat in code for pat in _BLOCKED_SHELL_PATTERNS):
            raise RuntimeError("Blocked potentially destructive command.")
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return {
            "returncode": proc.returncode,
            "stdout": proc.stdout[-2000:],
            "stderr": proc.stderr[-1000:],
        }

    def _media_control(self, action: str, target: str = "") -> dict[str, Any]:
        from .context import ContextTracker

        method_map = {
            "pause": "Pause",
            "stop": "Stop",
            "play_pause": "PlayPause",
            "next": "Next",
            "previous": "Previous",
        }
        method = method_map.get(action.lower())
        if not method:
            return {"ok": False, "error": f"Unknown media action: {action}"}

        tracker = ContextTracker()
        try:
            players = tracker.list_mpris_players()
        finally:
            tracker.close()

        if not players:
            return {"ok": False, "error": "No active MPRIS media players found"}

        needle = target.strip().lower()
        matched = [
            p
            for p in players
            if not needle or needle in f"{p['player']} {p['title']}".lower()
        ]
        if not matched:
            matched = players

        controlled = []
        for p in matched:
            subprocess.run(
                [
                    "dbus-send",
                    "--session",
                    f"--dest={p['bus']}",
                    "--type=method_call",
                    "/org/mpris/MediaPlayer2",
                    f"org.mpris.MediaPlayer2.Player.{method}",
                ],
                capture_output=True,
                timeout=1.0,
            )
            controlled.append(f"{p['player']} ({p['title']})")
        return {"ok": True, "action": action, "players": controlled}

    def _close_window(self, query: str) -> dict[str, Any]:
        from Xlib import X, display as xdisplay, protocol

        needle = query.strip().lower()
        disp = xdisplay.Display()
        try:
            root = disp.screen().root
            client_list_atom = disp.intern_atom("_NET_CLIENT_LIST")
            close_atom = disp.intern_atom("_NET_CLOSE_WINDOW")
            wm_name_atom = disp.intern_atom("_NET_WM_NAME")

            prop = root.get_full_property(client_list_atom, X.AnyPropertyType)
            if not prop or not prop.value:
                return {"ok": False, "error": "No windows found"}

            for wid in prop.value:
                win = disp.create_resource_object("window", wid)
                wm_name = win.get_full_property(wm_name_atom, X.AnyPropertyType)
                if wm_name and wm_name.value:
                    val = wm_name.value
                    title = val.decode("utf-8", errors="replace") if isinstance(val, bytes) else str(val)
                else:
                    title = win.get_wm_name() or ""
                wm_class = win.get_wm_class() or ()
                haystack = f"{' '.join(str(c) for c in wm_class)} {title}".lower()
                if needle in haystack:
                    ev = protocol.event.ClientMessage(
                        window=win,
                        client_type=close_atom,
                        data=(32, [X.CurrentTime, 2, 0, 0, 0]),
                    )
                    root.send_event(
                        ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask
                    )
                    disp.flush()
                    return {"ok": True, "closed": title}
            return {"ok": False, "error": f"No window matching '{query}'"}
        finally:
            disp.close()

    def _window_control(self, query: str, action: str) -> dict[str, Any]:
        from Xlib import X, display as xdisplay, protocol

        act = action.strip().lower()
        if act == "focus":
            return self._focus_window(query)
        if act == "close":
            return self._close_window(query)

        needle = query.strip().lower()
        disp = xdisplay.Display()
        try:
            root = disp.screen().root
            client_list_atom = disp.intern_atom("_NET_CLIENT_LIST")
            wm_name_atom = disp.intern_atom("_NET_WM_NAME")
            wm_change_state = disp.intern_atom("WM_CHANGE_STATE")
            wm_state_atom = disp.intern_atom("_NET_WM_STATE")
            max_h_atom = disp.intern_atom("_NET_WM_STATE_MAXIMIZED_HORZ")
            max_v_atom = disp.intern_atom("_NET_WM_STATE_MAXIMIZED_VERT")

            prop = root.get_full_property(client_list_atom, X.AnyPropertyType)
            if not prop or not prop.value:
                return {"ok": False, "error": "No windows found"}

            sw, sh = self.get_screen_size()
            for wid in prop.value:
                win = disp.create_resource_object("window", wid)
                wm_name = win.get_full_property(wm_name_atom, X.AnyPropertyType)
                if wm_name and wm_name.value:
                    val = wm_name.value
                    title = val.decode("utf-8", errors="replace") if isinstance(val, bytes) else str(val)
                else:
                    title = win.get_wm_name() or ""
                wm_class = win.get_wm_class() or ()
                haystack = f"{' '.join(str(c) for c in wm_class)} {title}".lower()
                if needle in haystack:
                    if act == "minimize":
                        ev = protocol.event.ClientMessage(
                            window=win,
                            client_type=wm_change_state,
                            data=(32, [3, 0, 0, 0, 0]),  # IconicState = 3
                        )
                        root.send_event(
                            ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask
                        )
                    elif act in {"maximize", "restore"}:
                        toggle = 1 if act == "maximize" else 0
                        ev = protocol.event.ClientMessage(
                            window=win,
                            client_type=wm_state_atom,
                            data=(32, [toggle, max_h_atom, max_v_atom, 1, 0]),
                        )
                        root.send_event(
                            ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask
                        )
                    elif act in {"move_right", "move_aside"}:
                        geom = win.get_geometry()
                        nx = max(0, sw - geom.width - 20)
                        ny = 40
                        win.configure(x=nx, y=ny)
                    elif act == "move_left":
                        win.configure(x=20, y=40)
                    else:
                        return {"ok": False, "error": f"Unknown window action: {action}"}
                    disp.flush()
                    return {"ok": True, "window": title, "action": act}
            return {"ok": False, "error": f"No window matching '{query}'"}
        finally:
            disp.close()
