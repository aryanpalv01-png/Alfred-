"""Unit tests for Butler memory, coordinate mapping, and safety guardrails."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from butler.actions import ActionExecutor
from butler.config import ButlerConfig
from butler.memory import MemoryStore


class ButlerTests(unittest.TestCase):
    def test_memory_save_recall_and_startup_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "memory.db"
            store = MemoryStore(db)
            try:
                mid = store.save_memory(
                    "When user says 'ship it', run pytest and git push",
                    category="workflow",
                )
                self.assertGreater(mid, 0)
                store.log_episode("Code", "main.py - VS Code", "Editing LiveButler")

                res = store.recall("pytest")
                self.assertEqual(len(res["memories"]), 1)
                self.assertIn("ship it", res["memories"][0]["content"])

                ep_res = store.recall("VS Code")
                self.assertEqual(len(ep_res["episodes"]), 1)

                ctx = store.get_startup_context()
                self.assertIn("ship it", ctx)
                self.assertIn("VS Code", ctx)
            finally:
                store.close()

    def test_coordinate_mapping_and_shell_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "memory.db")
            try:
                ex = ActionExecutor(
                    memory=store,
                    get_screen_size=lambda: (1920, 1080),
                    allow_shell=True,
                )
                self.assertEqual(ex._to_pixels(0, 0), (0, 0))
                self.assertEqual(ex._to_pixels(500, 500), (960, 540))
                self.assertEqual(ex._to_pixels(1000, 1000), (1919, 1079))

                is_err, out = asyncio.run(
                    ex.execute("run_shell", {"command": "rm -rf /"})
                )
                self.assertTrue(is_err)
                self.assertIn("Blocked", json.loads(out)["error"])

                is_err2, out2 = asyncio.run(
                    ex.execute("run_shell", {"command": "echo butler_ok"})
                )
                self.assertFalse(is_err2)
                self.assertEqual(json.loads(out2)["stdout"].strip(), "butler_ok")
            finally:
                store.close()

    def test_kill_switch_blocks_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "memory.db")
            try:
                ex = ActionExecutor(
                    memory=store,
                    get_screen_size=lambda: (1920, 1080),
                )
                ex.paused = True
                is_err, out = asyncio.run(ex.execute("click", {"x": 500, "y": 500}))
                self.assertTrue(is_err)
                self.assertIn("paused", json.loads(out)["error"])
            finally:
                store.close()

    def test_config_defaults(self) -> None:
        cfg = ButlerConfig()
        self.assertEqual(cfg.model, "gemini-live-1")
        self.assertEqual(cfg.thinking_level, "high")
        self.assertEqual(cfg.max_width, 1280)
        self.assertEqual(cfg.max_height, 720)

    def test_context_tracker_and_batch_actions(self) -> None:
        from butler.context import ContextTracker

        tracker = ContextTracker()
        try:
            tracker.record_action("Opened YouTube: Lofi Beats")
            changed, text = tracker.build_live_context("Code", "agent.py - VS Code")
            self.assertTrue(changed)
            self.assertIn("[LIVE DESKTOP CONTEXT]", text)
            self.assertIn("Opened YouTube: Lofi Beats", text)
            self.assertIn("Code: agent.py - VS Code", text)
        finally:
            tracker.close()

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "memory.db")
            try:
                ex = ActionExecutor(
                    memory=store,
                    get_screen_size=lambda: (1920, 1080),
                    allow_shell=True,
                )
                is_err, out = asyncio.run(
                    ex.execute(
                        "run_actions",
                        {
                            "steps": [
                                {"name": "run_shell", "args": {"command": "echo step1"}},
                                {"name": "run_shell", "args": {"command": "echo step2"}},
                            ]
                        },
                    )
                )
                self.assertFalse(is_err)
                data = json.loads(out)
                self.assertEqual(len(data["results"]), 2)
                self.assertEqual(data["results"][0]["stdout"].strip(), "step1")
                self.assertEqual(data["results"][1]["stdout"].strip(), "step2")
            finally:
                store.close()

    def test_write_spreadsheet_and_run_python(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "memory.db")
            try:
                ex = ActionExecutor(
                    memory=store,
                    get_screen_size=lambda: (1920, 1080),
                    allow_shell=True,
                )
                xlsx_path = str(Path(tmp) / "names.xlsx")
                is_err, out = asyncio.run(
                    ex.execute(
                        "write_spreadsheet",
                        {
                            "path": xlsx_path,
                            "rows": [["Name", "Role"], ["Alice", "Eng"], ["Bob", "PM"]],
                        },
                    )
                )
                self.assertFalse(is_err)
                self.assertEqual(json.loads(out)["rows_written"], 3)

                is_err2, out2 = asyncio.run(
                    ex.execute(
                        "run_python",
                        {
                            "code": (
                                "import openpyxl; "
                                f"wb = openpyxl.load_workbook({xlsx_path!r}); "
                                "ws = wb.active; "
                                "print(ws['A2'].value, ws['B3'].value)"
                            )
                        },
                    )
                )
                self.assertFalse(is_err2)
                self.assertEqual(json.loads(out2)["stdout"].strip(), "Alice PM")
            finally:
                store.close()

    def test_blueprint_fuzzy_matching_and_id_lookup(self) -> None:
        from butler.blueprint import UIBlueprint
        from unittest.mock import patch

        fake_tree = {
            "ok": True,
            "count": 3,
            "elements": [
                {"role": "link", "name": "Inbox", "value": "", "states": [], "x": 10, "y": 100, "w": 80, "h": 30, "cx": 26.0, "cy": 106.5},
                {"role": "link", "name": "Sent", "value": "", "states": [], "x": 10, "y": 140, "w": 80, "h": 30, "cx": 26.0, "cy": 143.5},
                {"role": "entry", "name": "Search mail", "value": "", "states": ["editable"], "x": 200, "y": 20, "w": 400, "h": 36, "cx": 208.3, "cy": 35.2},
            ],
        }
        bp = UIBlueprint()
        with patch("butler.blueprint.get_ui_tree", return_value=fake_tree):
            res = bp.refresh()
            self.assertTrue(res["ok"])
            self.assertIn('#2 link "Sent"', res["blueprint"])

            el = bp.find_best("sent")
            self.assertIsNotNone(el)
            self.assertEqual(el["px_cx"], 50)
            self.assertEqual(el["px_cy"], 155)

            el2 = bp.get_by_id(3)
            self.assertIsNotNone(el2)
            self.assertEqual(el2["name"], "Search mail")


if __name__ == "__main__":
    unittest.main()
