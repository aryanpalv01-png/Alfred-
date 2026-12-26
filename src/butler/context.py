"""Live desktop context tracker: open X11 windows, MPRIS media players, and rolling activity history."""

from __future__ import annotations

import collections
import re
import subprocess
import time
from typing import Optional

from Xlib import X, display as xdisplay


class ContextTracker:
    """Tracks open windows, active MPRIS media, and recent actions for instant context awareness."""

    def __init__(self, max_history: int = 12) -> None:
        self.history: collections.deque[str] = collections.deque(maxlen=max_history)
        self._last_active: str = ""
        self._last_media: str = ""
        self._last_snapshot_hash: str = ""
        self._xdisp: Optional[xdisplay.Display] = None
        try:
            self._xdisp = xdisplay.Display()
        except Exception:
            self._xdisp = None

    def record_action(self, summary: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.history.append(f"[{ts}] {summary}")

    def list_windows(self) -> list[dict[str, str]]:
        """Return all open X11 windows with app_class and title."""
        if self._xdisp is None:
            return []
        windows: list[dict[str, str]] = []
        try:
            root = self._xdisp.screen().root
            client_atom = self._xdisp.intern_atom("_NET_CLIENT_LIST")
            wm_name_atom = self._xdisp.intern_atom("_NET_WM_NAME")
            prop = root.get_full_property(client_atom, X.AnyPropertyType)
            if not prop or not prop.value:
                return []
            for wid in prop.value:
                try:
                    win = self._xdisp.create_resource_object("window", wid)
                    wm_name = win.get_full_property(wm_name_atom, X.AnyPropertyType)
                    if wm_name and wm_name.value:
                        val = wm_name.value
                        title = val.decode("utf-8", errors="replace") if isinstance(val, bytes) else str(val)
                    else:
                        title = win.get_wm_name() or ""
                    wm_class = win.get_wm_class()
                    app = wm_class[1] if wm_class and len(wm_class) > 1 else (wm_class[0] if wm_class else "")
                    if title or app:
                        windows.append({"id": str(wid), "app": str(app), "title": str(title)})
                except Exception:
                    continue
        except Exception:
            pass
        return windows

    def list_mpris_players(self) -> list[dict[str, str]]:
        """Query active MPRIS media players (Chrome, Spotify, VLC, etc.) via dbus-send."""
        players: list[dict[str, str]] = []
        try:
            out = subprocess.run(
                [
                    "dbus-send",
                    "--session",
                    "--dest=org.freedesktop.DBus",
                    "--type=method_call",
                    "--print-reply",
                    "/org/freedesktop/DBus",
                    "org.freedesktop.DBus.ListNames",
                ],
                capture_output=True,
                text=True,
                timeout=1.0,
            )
            names = re.findall(r'"(org\.mpris\.MediaPlayer2\.[^"]+)"', out.stdout)
            for bus_name in names[:6]:
                status = self._get_mpris_prop(bus_name, "PlaybackStatus") or "Unknown"
                title = self._get_mpris_title(bus_name) or ""
                short = bus_name.replace("org.mpris.MediaPlayer2.", "")
                players.append({"bus": bus_name, "player": short, "status": status, "title": title})
        except Exception:
            pass
        return players

    def _get_mpris_prop(self, bus_name: str, prop: str) -> str:
        try:
            out = subprocess.run(
                [
                    "dbus-send",
                    "--session",
                    f"--dest={bus_name}",
                    "--type=method_call",
                    "--print-reply",
                    "/org/mpris/MediaPlayer2",
                    "org.freedesktop.DBus.Properties.Get",
                    "string:org.mpris.MediaPlayer2.Player",
                    f"string:{prop}",
                ],
                capture_output=True,
                text=True,
                timeout=0.5,
            )
            m = re.search(r'string "([^"]+)"', out.stdout)
            return m.group(1) if m else ""
        except Exception:
            return ""

    def _get_mpris_title(self, bus_name: str) -> str:
        try:
            out = subprocess.run(
                [
                    "dbus-send",
                    "--session",
                    f"--dest={bus_name}",
                    "--type=method_call",
                    "--print-reply",
                    "/org/mpris/MediaPlayer2",
                    "org.freedesktop.DBus.Properties.Get",
                    "string:org.mpris.MediaPlayer2.Player",
                    "string:Metadata",
                ],
                capture_output=True,
                text=True,
                timeout=0.5,
            )
            m = re.search(r'xesam:title"\s+variant\s+string\s+"([^"]+)"', out.stdout)
            return m.group(1) if m else ""
        except Exception:
            return ""

    def build_live_context(self, active_app: str, active_title: str) -> tuple[bool, str]:
        """Build a compact live context block. Returns (changed, text)."""
        active_str = f"{active_app}: {active_title}" if active_app or active_title else "Unknown"
        if active_str != self._last_active and (active_app or active_title):
            if self._last_active:
                self.record_action(f"Switched window -> {active_str[:80]}")
            self._last_active = active_str

        windows = self.list_windows()
        players = self.list_mpris_players()

        win_lines = [f"{w['app']} ({w['title'][:50]})" for w in windows[:10]]
        media_lines = [
            f"{p['player']} [{p['status']}] {p['title'][:50]}".strip()
            for p in players
        ]
        media_str = "; ".join(media_lines)
        if media_str != self._last_media and media_str:
            self.record_action(f"Media: {media_str[:90]}")
        self._last_media = media_str

        snapshot = f"{active_str}|{'|'.join(win_lines)}|{media_str}|{'|'.join(self.history)}"
        changed = snapshot != self._last_snapshot_hash
        self._last_snapshot_hash = snapshot

        lines = [
            "[LIVE DESKTOP CONTEXT]",
            f"Active Window: {active_str}",
            f"Open Windows: {', '.join(win_lines) if win_lines else 'None'}",
            f"Active Media Players: {', '.join(media_lines) if media_lines else 'None'}",
        ]
        if self.history:
            lines.append("Recent Activity:")
            lines.extend(f"  {item}" for item in list(self.history)[-8:])
        return changed, "\n".join(lines)

    def close(self) -> None:
        if self._xdisp is not None:
            try:
                self._xdisp.close()
            except Exception:
                pass
