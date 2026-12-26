"""Desktop application GUI for starting, pausing, and stopping the live Butler."""

from __future__ import annotations

import asyncio
import os
import queue
import sys
import threading
from pathlib import Path

_base_lib = Path(sys.base_prefix) / "lib"
if (_base_lib / "tcl8.6").is_dir() and not os.environ.get("TCL_LIBRARY"):
    os.environ["TCL_LIBRARY"] = str(_base_lib / "tcl8.6")
if (_base_lib / "tk8.6").is_dir() and not os.environ.get("TK_LIBRARY"):
    os.environ["TK_LIBRARY"] = str(_base_lib / "tk8.6")

import tkinter as tk
from tkinter import scrolledtext
from typing import Any, Optional

from .config import ButlerConfig


class ButlerDesktopApp:
    """Compact desktop control window with Start/Stop streaming and live log."""

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("Butler — Live AI Assistant")
        self.root.geometry("460x380")
        self.root.configure(bg="#111318")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._butler: Any = None
        self._worker: Optional[threading.Thread] = None
        self._ui_queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._speakers_var = tk.BooleanVar(value=False)

        self._build_ui()
        self.root.after(100, self._poll_ui_queue)
        self.root.after(150, self._start_butler)

    def _build_ui(self) -> None:
        top = tk.Frame(self.root, bg="#111318", padx=14, pady=12)
        top.pack(fill=tk.X)

        self._status_lbl = tk.Label(
            top,
            text="● Stopped (0 tokens)",
            font=("Sans", 11, "bold"),
            fg="#9aa4b2",
            bg="#111318",
        )
        self._status_lbl.pack(side=tk.LEFT)

        tk.Checkbutton(
            top,
            text="Speakers mode",
            variable=self._speakers_var,
            fg="#cbd5e1",
            bg="#111318",
            selectcolor="#1e293b",
            activebackground="#111318",
            activeforeground="#ffffff",
        ).pack(side=tk.RIGHT)

        btns = tk.Frame(self.root, bg="#111318", padx=14, pady=4)
        btns.pack(fill=tk.X)

        self._toggle_btn = tk.Button(
            btns,
            text="▶ Start Butler",
            font=("Sans", 11, "bold"),
            bg="#2563eb",
            fg="#ffffff",
            activebackground="#1d4ed8",
            activeforeground="#ffffff",
            relief=tk.FLAT,
            padx=16,
            pady=8,
            command=self._toggle_run,
        )
        self._toggle_btn.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 6))

        self._pause_btn = tk.Button(
            btns,
            text="⏸ Pause (Ctrl+Alt+Esc)",
            font=("Sans", 10),
            bg="#1e293b",
            fg="#e2e8f0",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=8,
            state=tk.DISABLED,
            command=self._toggle_pause,
        )
        self._pause_btn.pack(side=tk.LEFT)

        self._log = scrolledtext.ScrolledText(
            self.root,
            bg="#0b0d11",
            fg="#d1d5db",
            font=("Monospace", 9),
            relief=tk.FLAT,
            padx=10,
            pady=8,
            state=tk.DISABLED,
        )
        self._log.pack(fill=tk.BOTH, expand=True, padx=14, pady=(8, 14))
        self._append_log("Ready. Click 'Start Butler' to begin live voice & screen streaming.")

    def _append_log(self, msg: str) -> None:
        self._log.configure(state=tk.NORMAL)
        self._log.insert(tk.END, msg + "\n")
        self._log.see(tk.END)
        self._log.configure(state=tk.DISABLED)

    def _set_status(self, status: str) -> None:
        colors = {
            "Stopped": ("● Stopped (0 tokens)", "#9aa4b2"),
            "Connecting": ("◐ Connecting...", "#facc15"),
            "Live": ("● Live & Listening", "#22c55e"),
            "Paused": ("⏸ Paused (0 tokens)", "#f59e0b"),
        }
        text, color = colors.get(status, (status, "#9aa4b2"))
        self._status_lbl.configure(text=text, fg=color)

        is_running = status in {"Connecting", "Live", "Paused"}
        if is_running:
            self._toggle_btn.configure(text="■ Stop Streaming", bg="#dc2626", activebackground="#b91c1c")
            self._pause_btn.configure(state=tk.NORMAL)
            self._pause_btn.configure(
                text="▶ Resume (Ctrl+Alt+Esc)" if status == "Paused" else "⏸ Pause (Ctrl+Alt+Esc)"
            )
        else:
            self._toggle_btn.configure(text="▶ Start Butler", bg="#2563eb", activebackground="#1d4ed8")
            self._pause_btn.configure(state=tk.DISABLED, text="⏸ Pause (Ctrl+Alt+Esc)")

    def _poll_ui_queue(self) -> None:
        try:
            while True:
                kind, val = self._ui_queue.get_nowait()
                if kind == "log":
                    self._append_log(val)
                elif kind == "status":
                    self._set_status(val)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_ui_queue)

    def _toggle_run(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            self._stop_butler()
        else:
            self._start_butler()

    def _start_butler(self) -> None:
        self._set_status("Connecting")
        self._append_log("[Butler] Starting live session...")

        def _runner() -> None:
            try:
                from .agent import LiveButler

                cfg = ButlerConfig(mute_mic_during_playback=self._speakers_var.get())
                self._butler = LiveButler(
                    cfg,
                    on_log=lambda m: self._ui_queue.put(("log", m)),
                    on_status=lambda s: self._ui_queue.put(("status", s)),
                )
                asyncio.run(self._butler.run())
            except Exception as exc:
                self._ui_queue.put(("log", f"[Error] {exc}"))
            finally:
                self._ui_queue.put(("status", "Stopped"))

        self._worker = threading.Thread(target=_runner, daemon=True)
        self._worker.start()

    def _stop_butler(self) -> None:
        if self._butler is not None:
            self._append_log("[Butler] Stopping stream...")
            self._butler.stop()

    def _toggle_pause(self) -> None:
        if self._butler is not None:
            self._butler.actions.paused = not self._butler.actions.paused
            if self._butler.actions.paused:
                self._butler.actions.abort()
                self._set_status("Paused")
                self._append_log("[Butler] Paused (0 tokens).")
            else:
                self._set_status("Live")
                self._append_log("[Butler] Resumed.")

    def _on_close(self) -> None:
        self._stop_butler()
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=1.5)
        try:
            self.root.destroy()
        finally:
            os._exit(0)

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    ButlerDesktopApp().run()


if __name__ == "__main__":
    main()
