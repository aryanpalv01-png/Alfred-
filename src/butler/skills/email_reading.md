### Skill: Reading Email, Small Text & Copying Accurately
- The live video stream is downscaled for speed, so small text (names, emails, numbers, URLs) can look blurry.
- **Before reading names, emails, code, or numbers from the screen:** Call `capture_hd_screen` (optionally with a region `x, y, w, h` in `0..1000` normalized coordinates) to inspect a crisp full-resolution image, OR select and copy text with `hotkey(['ctrl', 'c'])` / `read_clipboard`.
- Never guess or hallucinate partially blurry letters—zoom in with `capture_hd_screen` first so every name is 100% exact.
