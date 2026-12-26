"""Fast X11 screen capture, active-window tracking, and privacy filtering."""

from __future__ import annotations

import base64
import io
import time
from dataclasses import dataclass
from typing import Optional

import mss
import numpy as np
from PIL import Image
from Xlib import X, display as xdisplay


@dataclass(slots=True)
class ScreenFrame:
    jpeg_b64: str
    width: int
    height: int
    screen_width: int
    screen_height: int
    app_class: str
    window_title: str
    is_private: bool = False


class ScreenStreamer:
    """Captures downscaled JPEG frames and active X11 window metadata."""

    def __init__(
        self,
        max_width: int = 1280,
        max_height: int = 720,
        jpeg_quality: int = 65,
        diff_threshold: float = 1.5,
        heartbeat_seconds: float = 5.0,
        privacy_blacklist: tuple[str, ...] = (),
    ) -> None:
        self.max_width = max_width
        self.max_height = max_height
        self.jpeg_quality = jpeg_quality
        self.diff_threshold = diff_threshold
        self.heartbeat_seconds = heartbeat_seconds
        self.privacy_blacklist = tuple(p.lower() for p in privacy_blacklist)

        self._sct = mss.mss()
        self._last_thumb: Optional[np.ndarray] = None
        self._last_sent_at: float = 0.0

        self._xdisp: Optional[xdisplay.Display] = None
        self._init_x11()

    def _init_x11(self) -> None:
        try:
            self._xdisp = xdisplay.Display()
        except Exception:
            self._xdisp = None

    def get_screen_size(self) -> tuple[int, int]:
        mon = self._sct.monitors[1] if len(self._sct.monitors) > 1 else self._sct.monitors[0]
        return int(mon["width"]), int(mon["height"])

    def get_active_window(self) -> tuple[str, str]:
        """Return (app_class, window_title) for the focused X11 window."""
        if self._xdisp is None:
            return "", ""
        try:
            root = self._xdisp.screen().root
            net_active = self._xdisp.intern_atom("_NET_ACTIVE_WINDOW")
            prop = root.get_full_property(net_active, X.AnyPropertyType)
            if not prop or not prop.value:
                return "", ""
            win_id = prop.value[0]
            if not win_id:
                return "", ""
            win = self._xdisp.create_resource_object("window", win_id)

            wm_name = win.get_full_property(
                self._xdisp.intern_atom("_NET_WM_NAME"), X.AnyPropertyType
            )
            title = ""
            if wm_name and wm_name.value:
                val = wm_name.value
                title = val.decode("utf-8", errors="replace") if isinstance(val, bytes) else str(val)
            else:
                legacy_name = win.get_wm_name()
                title = legacy_name or ""

            wm_class = win.get_wm_class()
            app_class = wm_class[1] if wm_class and len(wm_class) > 1 else (wm_class[0] if wm_class else "")
            return str(app_class), str(title)
        except Exception:
            return "", ""

    def _is_sensitive(self, app_class: str, title: str) -> bool:
        haystack = f"{app_class} {title}".lower()
        return any(term in haystack for term in self.privacy_blacklist)

    def capture_if_changed(self, force: bool = False) -> Optional[ScreenFrame]:
        """Capture a screen frame if changed enough or heartbeat elapsed."""
        app_class, title = self.get_active_window()
        sw, sh = self.get_screen_size()

        if self._is_sensitive(app_class, title):
            return ScreenFrame(
                jpeg_b64="",
                width=0,
                height=0,
                screen_width=sw,
                screen_height=sh,
                app_class=app_class,
                window_title=title,
                is_private=True,
            )

        mon = self._sct.monitors[1] if len(self._sct.monitors) > 1 else self._sct.monitors[0]
        raw = self._sct.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

        # Fast 64x36 thumbnail diff check
        thumb = np.asarray(img.resize((64, 36), Image.Resampling.BILINEAR), dtype=np.int16)
        now = time.monotonic()
        changed = True
        if not force and self._last_thumb is not None:
            diff = float(np.mean(np.abs(thumb - self._last_thumb)))
            if diff < self.diff_threshold and (now - self._last_sent_at) < self.heartbeat_seconds:
                changed = False

        if not changed:
            return None

        self._last_thumb = thumb
        self._last_sent_at = now

        img.thumbnail((self.max_width, self.max_height), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self.jpeg_quality, optimize=False)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        return ScreenFrame(
            jpeg_b64=b64,
            width=img.width,
            height=img.height,
            screen_width=sw,
            screen_height=sh,
            app_class=app_class,
            window_title=title,
            is_private=False,
        )

    def capture_hd_crop(
        self, norm_x: float = 0, norm_y: float = 0, norm_w: float = 1000, norm_h: float = 1000
    ) -> Optional[str]:
        """Capture a crisp full-resolution JPEG of a normalized 0..1000 screen region."""
        app_class, title = self.get_active_window()
        if self._is_sensitive(app_class, title):
            return None
        mon = self._sct.monitors[1] if len(self._sct.monitors) > 1 else self._sct.monitors[0]
        sw, sh = int(mon["width"]), int(mon["height"])
        x1 = max(0, min(sw - 1, int(round((norm_x / 1000.0) * sw))))
        y1 = max(0, min(sh - 1, int(round((norm_y / 1000.0) * sh))))
        x2 = max(x1 + 10, min(sw, int(round(((norm_x + norm_w) / 1000.0) * sw))))
        y2 = max(y1 + 10, min(sh, int(round(((norm_y + norm_h) / 1000.0) * sh))))

        raw = self._sct.grab(
            {"left": mon["left"] + x1, "top": mon["top"] + y1, "width": x2 - x1, "height": y2 - y1}
        )
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92, optimize=False)
        return base64.b64encode(buf.getvalue()).decode("ascii")

    def close(self) -> None:
        self._sct.close()
        if self._xdisp is not None:
            try:
                self._xdisp.close()
            except Exception:
                pass
