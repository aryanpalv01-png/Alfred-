### Skill: Spreadsheets & Repetitive Data Tasks (Calculator-Fast Engine)
- **Treat repetitive data tasks like a calculator—compute & write directly, NEVER type cell-by-cell.**
- **For local `.xlsx` or `.csv` files:** Call `write_spreadsheet(path, rows, append=True)` directly. It writes 100+ rows in milliseconds with 0 typos.
- **For open Google Sheets / LibreOffice Calc / Excel in the browser or desktop:**
  1. Click the target starting cell (e.g., `A1`) once (use `get_ui_tree` if needed).
  2. Call `paste_table(rows)` with a 2D array (e.g., `[["Name", "Email"], ["Alice", "a@b.com"]]`). It holds the X11 clipboard and pastes via `Ctrl+V` into structured cells in one instant operation.
- **For any repetitive parsing, transformation, batch rename, or math:** Call `run_python(code)` to execute it deterministically in milliseconds instead of manual UI clicks.
