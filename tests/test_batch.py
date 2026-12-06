from __future__ import annotations

import csv
import json
import tempfile
import unittest
from threading import Event
from pathlib import Path

from mod_optimizer.batch import BatchError, discover_mod_roots, run_batch


class BatchTests(unittest.TestCase):
    def _mod(self, parent: Path, name: str) -> Path:
        root = parent / name
        root.mkdir(parents=True)
        (root / "mod.ini").write_text(
            "[ResourceA]\nfilename = used.dds\n", encoding="utf-8",
        )
        (root / "used.dds").write_bytes(b"texture-data")
        return root

    def test_batch_continues_after_failure_and_writes_json_csv(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            first = self._mod(base, "first")
            second = self._mod(base, "second")
            result = run_batch([first, base / "missing", second], base / "batch-output")

            self.assertEqual(result["summary"]["mods_total"], 3)
            self.assertEqual(result["summary"]["mods_succeeded"], 2)
            self.assertEqual(result["summary"]["mods_failed"], 1)
            self.assertEqual(result["summary"]["original_bytes"], 2 * (
                (first / "mod.ini").stat().st_size + (first / "used.dds").stat().st_size
            ))
            self.assertEqual([row["status"] for row in result["mods"]], [
                "success", "failed", "success",
            ])
            payload = json.loads((base / "batch-output" / "batch-report.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["summary"]["mods_failed"], 1)
            with (base / "batch-output" / "batch-report.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[1]["status"], "failed")

    def test_discovery_finds_mod_roots_and_ignores_nested_option_ini(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            one = self._mod(base, "one")
            nested = one / "options"
            nested.mkdir()
            (nested / "option.ini").write_text("[Option]\n", encoding="utf-8")
            two = self._mod(base, "two")
            found = discover_mod_roots(base, max_depth=3)
            self.assertEqual(found, [one.resolve(), two.resolve()])

    def test_discovery_respects_max_depth(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            deep = base / "group" / "mod"
            deep.mkdir(parents=True)
            (deep / "mod.ini").write_text("[Resource]\n", encoding="utf-8")
            self.assertEqual(discover_mod_roots(base, max_depth=1), [])
            self.assertEqual(discover_mod_roots(base, max_depth=2), [deep.resolve()])

    def test_batch_rejects_existing_and_overlapping_output(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            mod = self._mod(base, "mod")
            existing = base / "existing"
            existing.mkdir()
            with self.assertRaises(FileExistsError):
                run_batch([mod], existing)
            with self.assertRaises(BatchError):
                run_batch([mod], mod / "output")

    def test_batch_rejects_nested_roots(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            mod = self._mod(base, "mod")
            nested = mod / "nested"
            nested.mkdir()
            (nested / "nested.ini").write_text("[x]\n", encoding="utf-8")
            with self.assertRaises(BatchError):
                run_batch([mod, nested], base / "out")


    def test_cancel_event_stops_before_next_mod_and_still_writes_report(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            first = self._mod(base, "first")
            second = self._mod(base, "second")
            cancel = Event()
            cancel.set()
            result = run_batch([first, second], base / "cancelled", cancel_event=cancel)
            self.assertEqual(result["summary"]["mods_succeeded"], 0)
            self.assertEqual(result["summary"]["mods_failed"], 0)
            self.assertEqual(result["summary"]["mods_cancelled"], 2)
            self.assertEqual([row["status"] for row in result["mods"]], ["cancelled", "cancelled"])
            self.assertTrue((base / "cancelled" / "batch-report.json").is_file())


if __name__ == "__main__":
    unittest.main()
