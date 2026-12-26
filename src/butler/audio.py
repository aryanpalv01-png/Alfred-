"""Full-duplex 16 kHz mic input & 24 kHz speaker output with instant barge-in flush."""

from __future__ import annotations

import asyncio
import collections
import threading
import time
from typing import Optional

import numpy as np
import sounddevice as sd


class AudioIO:
    """Manages low-latency PCM audio capture with RMS noise gate and interruptible playback."""

    def __init__(
        self,
        in_rate: int = 16000,
        out_rate: int = 24000,
        chunk_ms: int = 60,
        mute_mic_during_playback: bool = False,
        rms_threshold: float = 180.0,
        hangover_ms: int = 450,
    ) -> None:
        self.in_rate = in_rate
        self.out_rate = out_rate
        self.in_frames = int(in_rate * chunk_ms / 1000)
        self.mute_mic_during_playback = mute_mic_during_playback
        self.rms_threshold = rms_threshold
        self.hangover_sec = hangover_ms / 1000.0
        self._last_voice_at: float = 0.0
        self._last_keepalive_at: float = 0.0

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self.in_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=64)

        self._out_lock = threading.Lock()
        self._out_buf: collections.deque[np.ndarray] = collections.deque()
        self._is_playing = False

        self._in_stream: Optional[sd.InputStream] = None
        self._out_stream: Optional[sd.OutputStream] = None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._in_stream = sd.InputStream(
            samplerate=self.in_rate,
            channels=1,
            dtype="int16",
            blocksize=self.in_frames,
            callback=self._on_mic_audio,
        )
        self._out_stream = sd.OutputStream(
            samplerate=self.out_rate,
            channels=1,
            dtype="int16",
            blocksize=480,  # 20 ms at 24 kHz
            callback=self._on_speaker_audio,
        )
        self._in_stream.start()
        self._out_stream.start()

    def _on_mic_audio(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        if self.mute_mic_during_playback and self._is_playing:
            return
        if self._loop is None:
            return
        now = time.monotonic()
        rms = float(np.sqrt(np.mean(indata.astype(np.float32) ** 2)))
        if rms >= self.rms_threshold:
            self._last_voice_at = now
        elif (now - self._last_voice_at) > self.hangover_sec:
            # Send only a light keepalive every 1.5s during pure silence
            if (now - self._last_keepalive_at) < 1.5:
                return
            self._last_keepalive_at = now
        pcm_bytes = indata.copy().tobytes()
        try:
            self._loop.call_soon_threadsafe(self._enqueue_mic, pcm_bytes)
        except RuntimeError:
            pass

    def _enqueue_mic(self, pcm_bytes: bytes) -> None:
        if self.in_queue.full():
            try:
                self.in_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self.in_queue.put_nowait(pcm_bytes)
        except asyncio.QueueFull:
            pass

    def _on_speaker_audio(self, outdata: np.ndarray, frames: int, time_info, status) -> None:
        needed = frames
        written = 0
        with self._out_lock:
            while written < needed and self._out_buf:
                chunk = self._out_buf[0]
                take = min(needed - written, len(chunk))
                outdata[written : written + take, 0] = chunk[:take]
                written += take
                if take == len(chunk):
                    self._out_buf.popleft()
                else:
                    self._out_buf[0] = chunk[take:]
            self._is_playing = bool(self._out_buf) or written > 0
        if written < needed:
            outdata[written:, 0] = 0

    def push_playback(self, pcm_24k_bytes: bytes) -> None:
        """Queue 24 kHz 16-bit mono PCM bytes for immediate playback."""
        if not pcm_24k_bytes:
            return
        arr = np.frombuffer(pcm_24k_bytes, dtype=np.int16).copy()
        with self._out_lock:
            self._out_buf.append(arr)
            self._is_playing = True

    def flush_playback(self) -> None:
        """Immediately clear buffered output audio on barge-in."""
        with self._out_lock:
            self._out_buf.clear()
            self._is_playing = False

    def play_ready_chime(self) -> None:
        """Play a brief, gentle two-tone chime so the user knows Butler is live."""
        sr = self.out_rate
        t1 = np.linspace(0, 0.08, int(sr * 0.08), endpoint=False)
        t2 = np.linspace(0, 0.10, int(sr * 0.10), endpoint=False)
        env1 = np.sin(np.pi * t1 / 0.08)
        env2 = np.sin(np.pi * t2 / 0.10)
        tone1 = (np.sin(2 * np.pi * 587.33 * t1) * env1 * 2800).astype(np.int16)
        tone2 = (np.sin(2 * np.pi * 880.00 * t2) * env2 * 2800).astype(np.int16)
        self.push_playback(np.concatenate([tone1, tone2]).tobytes())

    def stop(self) -> None:
        for stream in (self._in_stream, self._out_stream):
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
        self._in_stream = None
        self._out_stream = None
