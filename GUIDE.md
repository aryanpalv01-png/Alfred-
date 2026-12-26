# How Butler Works — User & Developer Guide

## 1. Turning Butler On & Off Completely (Save Tokens & Cursor Control)

### If You Installed the Background Service (`install_service.sh`)
- **Turn it OFF right now:**
  ```bash
  systemctl --user stop butler.service
  ```
- **Prevent it from auto-starting on login:**
  ```bash
  systemctl --user disable butler.service
  ```
- **Turn it ON when you want it:**
  ```bash
  systemctl --user start butler.service
  ```
- **Check if it is running:**
  ```bash
  systemctl --user status butler.service
  ```

### If Running Manually in a Terminal
- **Start in 0-token Standby Mode** (it will NOT stream audio/video or touch your cursor until you press `Ctrl+Alt+Escape`):
  ```bash
  cd /home/aryan/.gemini/antigravity/scratch/butler
  uv run butler --paused
  ```
- **Pause / Resume anytime across any app:** Press **`Ctrl+Alt+Escape`**. While paused, **0 audio frames and 0 video frames** are sent to Gemini (0 tokens used, cursor is completely yours).
- **Quit completely:** Type `quit` in the terminal or press `Ctrl+C`.

---

## 2. How Butler Is Built (Architecture)

Butler connects your Linux (X11) desktop directly to **`gemini-live-1`** over a persistent `v1beta` WebSocket (`Live Interactions API`).

```
  [Mic 16kHz + RMS Gate] ──▶┐
                             ├──▶ [Gemini Live WebSocket] ──▶ [Speaker 24kHz (Flush on Barge-in)]
  [X11 Screen 480p JPEG] ──▶┘              │
                                           ▼ (function_call)
                        [ActionExecutor + Skills + Context + Memory]
```

### Module Map
| File | Role |
| :--- | :--- |
| `src/butler/main.py` | CLI entrypoint (`--speakers`, `--paused`, `--no-shell`, `--voice`). |
| `src/butler/config.py` | Loads `.env` (`GEMINI_API_KEY`) and all audio/video/safety settings. |
| `src/butler/audio.py` | Full-duplex `sounddevice` 16 kHz mic input (with RMS noise gate so silence doesn't flood VAD) and 24 kHz speaker output (with instant buffer flush on `output.interrupted`). |
| `src/butler/screen.py` | Fast `mss` screen capture (`854×480` JPEG for low-latency awareness) + `capture_hd_crop` for crisp full-res reading of small text + privacy blacklist auto-pause. |
| `src/butler/agent.py` | Manages the `gemini-live-1` session, runs `audio_sender` / `screen_sender` / `receive()` concurrently, and injects skills + startup memory. |
| `src/butler/actions.py` | Executes desktop actions (`click`, `click_and_type`, `paste_table`, `focus_window`, `close_window`, `media_control`, `open_youtube`, `run_shell`, `run_actions`) and the `Ctrl+Alt+Escape` kill switch. |
| `src/butler/context.py` | Reads open X11 windows (`_NET_CLIENT_LIST`) and active MPRIS media players (`dbus-send`) on demand via `get_context`. |
| `src/butler/accessibility.py` | Queries the focused window's AT-SPI2 accessibility tree (`get_ui_tree`) for exact button names, text fields, states, values, and `(x, y, w, h, cx, cy)` bounding boxes. |
| `src/butler/memory.py` | Local Hybrid RAG (Gemini `gemini-embedding-001` vector similarity + SQLite FTS5) stored in `~/.local/share/butler/memory.db`. |
| `src/butler/skills/*.md` | Expert operator playbooks loaded into the system prompt so Butler uses fast, structured techniques (e.g., `capture_hd_screen` before reading email names, `paste_table` for Excel/Sheets). |

---

## 3. Where Is Your Data Stored?
- **Live Audio & Video Stream:** Streamed in-memory over WebSocket to Gemini Live API with `store=False`—not saved to disk locally and not persisted server-side.
- **RAG Memory & Activity Episodes:** Stored 100% locally on your disk at `~/.local/share/butler/memory.db` (SQLite with FTS5 text index + `gemini-embedding-001` vector embeddings).
<!-- - **API Key:** Stored locally in `/home/aryan/.gemini/antigravity/scratch/butler/.env`. -->

---

## 4. Adding Your Own Skills
Drop any `.md` file into `src/butler/skills/` (for example, `coding.md` or `notion.md`) describing the exact shortcuts or tools Butler should prefer. They are loaded automatically on startup.
