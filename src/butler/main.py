"""CLI entrypoint for the real-time Butler."""

from __future__ import annotations

import argparse
import asyncio
import sys

from .agent import LiveButler
from .config import ButlerConfig


def main() -> None:
    parser = argparse.ArgumentParser(description="Real-time Skydive-style Linux Butler")
    parser.add_argument(
        "--speakers",
        action="store_true",
        help="Mute mic while Butler speaks (useful on speakers without hardware echo cancellation).",
    )
    parser.add_argument(
        "--no-shell",
        action="store_true",
        help="Disable direct shell execution tool.",
    )
    parser.add_argument(
        "--voice",
        default="Fola",
        help="Gemini Live preset voice name (default: Fola).",
    )
    parser.add_argument(
        "--paused",
        action="store_true",
        help="Start in 0-token standby mode until you press Ctrl+Alt+Escape.",
    )
    args = parser.parse_args()

    cfg = ButlerConfig(
        mute_mic_during_playback=args.speakers,
        allow_shell=not args.no_shell,
        start_paused=args.paused,
        voice=args.voice,
    )

    butler = LiveButler(cfg)
    try:
        asyncio.run(butler.run())
    except KeyboardInterrupt:
        print("\n[Butler] Stopped.", flush=True)
    except Exception as exc:
        print(f"[Butler] Fatal: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
