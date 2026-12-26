"""Configuration for the real-time streaming Butler."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

_PROJECT_ENV = Path(__file__).resolve().parents[2] / ".env"
if _PROJECT_ENV.exists():
    load_dotenv(_PROJECT_ENV, override=True)
else:
    load_dotenv(override=True)


@dataclass(slots=True)
class ButlerConfig:
    """Runtime settings for perception, Live API, actions, and memory."""

    api_key: str = field(
        default_factory=lambda: (
            os.environ.get("GEMINI_API_KEY")
            or os.environ.get("GOOGLE_API_KEY")
            or ""
        ).strip()
    )
    model: str = "gemini-live-1"
    voice: str = "Fola"
    language: str = "en-US"
    thinking_level: str = "high"  # maximum reasoning accuracy for complex tasks

    # Screen streaming (Live Interactions supports up to 1 FPS video.append)
    capture_fps: float = 1.0
    max_width: int = 1280
    max_height: int = 720
    jpeg_quality: int = 80
    diff_threshold: float = 2.0  # skip identical frames (mean pixel diff 0..255)
    heartbeat_seconds: float = 10.0

    # Audio streaming (16 kHz mono PCM in, 24 kHz mono PCM out)
    audio_in_rate: int = 16000
    audio_out_rate: int = 24000
    audio_chunk_ms: int = 60
    mic_rms_threshold: float = 180.0  # local noise gate to avoid flooding server VAD
    mic_hangover_ms: int = 450
    silence_duration_ms: int = 220  # ultra-snappy end-of-speech detection
    mute_mic_during_playback: bool = False  # set True if using speakers without AEC

    # Safety & privacy
    allow_shell: bool = True
    start_paused: bool = False  # start in 0-token standby until Ctrl+Alt+Esc
    privacy_blacklist: tuple[str, ...] = (
        "keepass",
        "bitwarden",
        "1password",
        "incognito",
        "private browsing",
        "gnupg",
    )

    # Local persistent memory
    data_dir: Path = field(
        default_factory=lambda: Path.home() / ".local" / "share" / "butler"
    )

    @property
    def memory_db_path(self) -> Path:
        return self.data_dir / "memory.db"
