"""Real-time Gemini Live API orchestrator for the Butler."""

from __future__ import annotations

import asyncio
import base64
import os
import signal
import sys
import time
from typing import Any, Callable, Optional

from google import genai

from .actions import TOOL_DECLARATIONS, ActionExecutor
from .audio import AudioIO
from .config import ButlerConfig
from .context import ContextTracker
from .memory import MemoryStore
from .screen import ScreenStreamer
from .skills import load_skills

_BASE_SYSTEM_PROMPT = """\
You are Butler, an ultra-low-latency live desktop assistant watching the user's Linux X11 screen and listening to their voice in real time.

Core behavior:
- NEVER say "I can't" for any desktop, window, app, file, or system task. You have FULL control of the user's Linux X11 desktop via `window_control`, `click_element`, `type_in_element`, `hotkey`, `run_shell`, `run_python`, `media_control`, `open_youtube`, `write_spreadsheet`, `paste_table`, and `open_url`.
- Act IMMEDIATELY as the user speaks. Call tools right away—do NOT narrate or explain before acting. Keep any spoken reply to 1–4 words (e.g., "On it", "Done") AFTER or WHILE calling the tool.
- WINDOW CONTROL: When the user says "minimize your window", "move your window aside", "minimize Chrome", etc., ALWAYS call `window_control(query="butler", action="minimize"|"move_aside")` immediately!
- STRICT BOUNDARY: NEVER open any app, file manager, folder, URL, or window that the user did NOT explicitly ask you to open. Only interact with what they asked for.
- UI PRECISION (BLUEPRINT FIRST): NEVER guess `(x, y)` coordinates from video! Whenever the user asks to click or open a named button, link, folder, or tab (e.g. "go to Sent", "click Compose"), call `click_element(target="Sent")` directly in 1 step! For named text boxes, call `type_in_element(target, text)`. If you need to see all available elements first, call `get_blueprint()` then `act_on_id(id)`.
- Whenever you need to know what windows/tabs are open or what music/video is playing in the background (e.g. "close previous music", "switch to my editor"), call `get_context` first, then act immediately.
- For music/video control ("pause music", "stop the song", "pause previous song"), ALWAYS call `media_control` (or `close_window` if they want the player/browser window closed) — NEVER say "I'm just a language model".
- For YouTube requests (e.g., "open X's most popular video", "play Y on YouTube"), ALWAYS use `open_youtube` directly instead of clicking around the browser.
- When clicking an input field or search bar to type, ALWAYS use `click_and_type` in one single call instead of separate `click` + `type_text` calls.
- Use `focus_window` to switch to the target app BEFORE sending `hotkey`, `type_text`, or `paste_table` if `Butler — Live AI Assistant` or a different window is currently focused.
- Use `run_actions` to chain multiple steps in one call.
- Use normalized 0..1000 coordinates (0,0 top-left to 1000,1000 bottom-right) for mouse clicks.
- Before destructive or irreversible actions (deleting files, `sudo`, sending emails/messages, financial actions), ask for quick verbal confirmation first.
- Whenever you learn a recurring user preference, project path, or workflow, call `save_memory` so you remember it permanently. Call `recall_memory` when the user refers to older past work.
"""


class LiveButler:
    """Connects AudioIO, ScreenStreamer, ActionExecutor, and MemoryStore to gemini-live-1."""

    def __init__(
        self,
        config: ButlerConfig,
        on_log: Optional[Callable[[str], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.config = config
        self._on_log = on_log
        self._on_status = on_status
        self.memory = MemoryStore(config.memory_db_path, api_key=config.api_key)
        self.screen = ScreenStreamer(
            max_width=config.max_width,
            max_height=config.max_height,
            jpeg_quality=config.jpeg_quality,
            diff_threshold=config.diff_threshold,
            heartbeat_seconds=config.heartbeat_seconds,
            privacy_blacklist=config.privacy_blacklist,
        )
        self.audio = AudioIO(
            in_rate=config.audio_in_rate,
            out_rate=config.audio_out_rate,
            chunk_ms=config.audio_chunk_ms,
            mute_mic_during_playback=config.mute_mic_during_playback,
            rms_threshold=config.mic_rms_threshold,
            hangover_ms=config.mic_hangover_ms,
        )
        self.context = ContextTracker()
        self.actions = ActionExecutor(
            memory=self.memory,
            get_screen_size=self.screen.get_screen_size,
            allow_shell=config.allow_shell,
        )
        self.actions.paused = config.start_paused
        self._stop_event = asyncio.Event()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._force_frame_event = asyncio.Event()
        self._last_window: tuple[str, str] = ("", "")
        self._was_private = False
        self._transcript_sources: dict[str, str] = {}

    def _emit_log(self, msg: str) -> None:
        print(msg, flush=True)
        if self._on_log:
            self._on_log(msg)

    def _emit_status(self, status: str) -> None:
        if self._on_status:
            self._on_status(status)

    def stop(self) -> None:
        """Request immediate shutdown of the live streaming session."""
        self.audio.stop()
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._stop_event.set)
        else:
            self._stop_event.set()

    def _ensure_single_instance(self) -> None:
        """Terminate any previous Butler instance so two voices can never run at once."""
        pid_file = self.config.data_dir / "butler.pid"
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        my_pid = os.getpid()
        if pid_file.exists():
            try:
                old_pid = int(pid_file.read_text().strip())
                if old_pid != my_pid:
                    os.kill(old_pid, signal.SIGTERM)
                    time.sleep(0.3)
            except (ValueError, ProcessLookupError, PermissionError):
                pass
        pid_file.write_text(str(my_pid))

    def _build_system_instruction(self, live_context: str = "") -> str:
        parts = [_BASE_SYSTEM_PROMPT]
        skills_text = load_skills()
        if skills_text:
            parts.append(skills_text)
        startup_ctx = self.memory.get_startup_context()
        if startup_ctx:
            parts.append(startup_ctx)
        if live_context:
            parts.append(live_context)
        return "\n\n".join(parts)

    async def run(self) -> None:
        if not self.config.api_key or self.config.api_key == "your_gemini_api_key_here":
            raise RuntimeError(
                "GEMINI_API_KEY is missing or still set to the placeholder in .env. "
                "Get a key from https://aistudio.google.com/apikey and set GEMINI_API_KEY in .env."
            )
        self._ensure_single_instance()

        client = genai.Client(
            api_key=self.config.api_key,
            http_options={"api_version": "v1beta"},
        )

        interaction = await client.aio.interactions.create(
            model=self.config.model,
            store=False,
            system_instruction=self._build_system_instruction(),
            tools=TOOL_DECLARATIONS,
            generation_config={
                "thinking_level": self.config.thinking_level,
                "speech_config": [
                    {"voice": self.config.voice, "language": self.config.language}
                ],
                "audio_config": {
                    "input_stream": f"audio/pcm;rate={self.config.audio_in_rate}",
                    "vad_mode": "auto",
                    "start_of_speech_sensitivity": "high",
                    "end_of_speech_sensitivity": "high",
                    "silence_duration_ms": self.config.silence_duration_ms,
                },
            },
            api_version="v1beta",
        )

        loop = asyncio.get_running_loop()
        self._loop = loop
        self.audio.start(loop)
        self.actions.start_kill_switch(
            on_toggle=lambda paused: (
                self._emit_log(f"[Kill Switch] Butler {'PAUSED' if paused else 'RESUMED'}"),
                self._emit_status("Paused" if paused else "Live"),
            )
        )

        self._emit_status("Paused" if self.actions.paused else "Live")
        if not self.actions.paused:
            self.audio.play_ready_chime()
        self._emit_log(
            f"[Butler] Live session ready (id={interaction.id}). Speak anytime; Ctrl+Alt+Esc to pause/resume."
        )

        try:
            while not self._stop_event.is_set():
                reconnect = await self._run_session(client, interaction.id)
                if not reconnect:
                    break
                print("[Butler] Reconnecting to live interaction...", flush=True)
        finally:
            self.actions.stop_kill_switch()
            self.audio.stop()
            self.screen.close()
            self.context.close()
            self.memory.close()
            self._emit_status("Stopped")

    async def _run_session(self, client: genai.Client, interaction_id: str) -> bool:
        """Run one WebSocket connection lifecycle. Returns True if reconnection is requested."""
        needs_reconnect = False
        async with client.aio.interactions.connect(
            interaction_id, api_version="v1beta"
        ) as session:
            async def _receive_loop() -> None:
                nonlocal needs_reconnect
                async for event in session.receive():
                    if self._stop_event.is_set():
                        break
                    etype = getattr(event, "event_type", None)

                    if etype == "output.audio.append":
                        data_b64 = getattr(event, "data", None)
                        if data_b64:
                            self.audio.push_playback(base64.b64decode(data_b64))

                    elif etype == "output.interrupted":
                        self.audio.flush_playback()

                    elif etype == "output.transcript.start":
                        tid = getattr(event, "transcript_id", "")
                        src = getattr(event, "source", "model")
                        if tid:
                            self._transcript_sources[tid] = src

                    elif etype == "output.transcript.delta":
                        text = getattr(event, "text", "")
                        tid = getattr(event, "transcript_id", "")
                        source = self._transcript_sources.get(
                            tid, getattr(event, "source", "model")
                        )
                        if text:
                            prefix = "You" if source == "user" else "Butler"
                            print(f"[{prefix}] {text}", end="", flush=True)

                    elif etype == "output.transcript.stop":
                        print("", flush=True)

                    elif etype == "function_call":
                        asyncio.create_task(
                            self._handle_tool_call(session, event)
                        )

                    elif etype == "interaction.requires_reconnection":
                        needs_reconnect = True
                        await session.detach()
                        break

                    elif etype == "error":
                        print(f"\n[Butler Error] {event}", file=sys.stderr, flush=True)

            recv_task = asyncio.create_task(_receive_loop(), name="receiver")
            stop_task = asyncio.create_task(self._stop_event.wait(), name="stop_watcher")
            tasks = [
                asyncio.create_task(self._audio_sender(session), name="audio_sender"),
                asyncio.create_task(self._screen_sender(session), name="screen_sender"),
                asyncio.create_task(self._cli_sender(session), name="cli_sender"),
            ]
            try:
                done, _ = await asyncio.wait(
                    {recv_task, stop_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if stop_task in done:
                    recv_task.cancel()
                    try:
                        await session.detach()
                    except Exception:
                        pass
            finally:
                recv_task.cancel()
                stop_task.cancel()
                for t in tasks:
                    t.cancel()
                await asyncio.gather(recv_task, stop_task, *tasks, return_exceptions=True)

        return needs_reconnect

    async def _handle_tool_call(self, session: Any, event: Any) -> None:
        call_id = getattr(event, "call_id", "")
        name = getattr(event, "name", "")
        args = getattr(event, "arguments", {}) or {}
        if not isinstance(args, dict):
            args = {}
        self._emit_log(f"[Action] {name}({args})")
        if name == "stop_butler":
            is_error, result_json = False, '{"ok": true, "stopping": true}'
            await session.send(
                {
                    "event_type": "function_result",
                    "call_id": call_id,
                    "name": name,
                    "is_error": is_error,
                    "result": result_json,
                }
            )
            self.stop()
            return
        if name == "capture_hd_screen":
            if self.actions.paused:
                is_error, result_json = True, '{"error": "Butler is paused."}'
            else:
                b64 = await asyncio.to_thread(
                    self.screen.capture_hd_crop,
                    float(args.get("x", 0)),
                    float(args.get("y", 0)),
                    float(args.get("w", 1000)),
                    float(args.get("h", 1000)),
                )
                if b64:
                    await session.send(
                        {
                            "event_type": "input.video.append",
                            "data": b64,
                            "mime_type": "image/jpeg",
                        }
                    )
                    is_error, result_json = False, '{"ok": true, "hd_frame_sent": true}'
                else:
                    is_error, result_json = True, '{"error": "Privacy pause active"}'
        else:
            is_error, result_json = await self.actions.execute(name, args)
        self.context.record_action(f"Ran {name}({args})")
        self._force_frame_event.set()
        await session.send(
            {
                "event_type": "function_result",
                "call_id": call_id,
                "name": name,
                "is_error": is_error,
                "result": result_json,
            }
        )

    async def _audio_sender(self, session: Any) -> None:
        while not self._stop_event.is_set():
            pcm = await self.audio.in_queue.get()
            if self.actions.paused:
                continue
            b64 = base64.b64encode(pcm).decode("ascii")
            await session.send({"event_type": "input.audio.append", "data": b64})

    async def _screen_sender(self, session: Any) -> None:
        interval = 1.0 / max(0.2, self.config.capture_fps)
        while not self._stop_event.is_set():
            force = False
            try:
                await asyncio.wait_for(self._force_frame_event.wait(), timeout=interval)
                self._force_frame_event.clear()
                force = True
                await asyncio.sleep(0.08)  # brief settle after tool execution
            except asyncio.TimeoutError:
                pass
            if self.actions.paused:
                continue
            frame = await asyncio.to_thread(self.screen.capture_if_changed, force)
            if frame is None:
                continue

            if frame.is_private:
                if not self._was_private:
                    self._was_private = True
                    await session.send(
                        {
                            "event_type": "input",
                            "content": [
                                {
                                    "type": "text",
                                    "text": f"[Privacy Pause: sensitive window focused ({frame.app_class})]",
                                }
                            ],
                        }
                    )
                continue
            self._was_private = False

            cur_win = (frame.app_class, frame.window_title)
            if cur_win != self._last_window and (cur_win[0] or cur_win[1]):
                self._last_window = cur_win
                # Non-blocking episode logging
                asyncio.create_task(
                    asyncio.to_thread(
                        self.memory.log_episode, cur_win[0], cur_win[1]
                    )
                )

            await session.send(
                {
                    "event_type": "input.video.append",
                    "data": frame.jpeg_b64,
                    "mime_type": "image/jpeg",
                }
            )

    async def _cli_sender(self, session: Any) -> None:
        """Optional stdin text commands alongside live voice (skipped in background daemon mode)."""
        if not sys.stdin or not sys.stdin.isatty():
            return
        while not self._stop_event.is_set():
            line: Optional[str] = await asyncio.to_thread(sys.stdin.readline)
            if not line:
                await asyncio.sleep(0.2)
                continue
            cmd = line.strip()
            if not cmd:
                continue
            if cmd.lower() in {"quit", "exit"}:
                self._stop_event.set()
                break
            await session.send(
                {
                    "event_type": "input",
                    "content": [{"type": "text", "text": cmd}],
                    "mode": "immediate",
                }
            )
