from __future__ import annotations

import csv
import json
import tempfile
import unittest
from threading import Event
from pathlib import Path
from unittest.mock import patch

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


    def test_runtime_batch_preserves_tree_in_one_install_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source_parent = base / "GameMods"
            first = self._mod(source_parent, "CharacterA" )
            second = self._mod(source_parent / "Collection", "CharacterB")
            output = base / "batch-output"

            file_updates = []

            def fake_candidate(report, output_dir, **kwargs):
                target = Path(output_dir)
                target.mkdir(parents=True)
                (target / "mod.ini").write_text("[ResourceA]\nfilename = used.dds.zst\n", encoding="utf-8")
                (target / "used.dds.zst").write_bytes(b"compressed")
                kwargs["progress_callback"](1, 2, "mod.ini")
                manifest = {
                    "overlay_files": ["mod.ini", "used.dds.zst"],
                    "source_files_to_remove": ["used.dds"],
                }
                return {
                    "output": str(target), "output_bytes": 20, "saved_bytes": 90,
                    "saved_percent": 90.0, "compressed_files": 1,
                    "raw_fallback_files": 0, "unreferenced_payload_files_left_raw": 0,
                    "runtime_limit_fallback_files": 0, "compressed_input_bytes": 100,
                    "static_ini_referenced_payload_stored_bytes": 10,
                    "compressed_stored_bytes": 10, "manifest": manifest,
                }

            with patch("mod_optimizer.runtime_package.create_runtime_candidate", side_effect=fake_candidate):
                result = run_batch(
                    [first, second], output, action="runtime", source_parent=source_parent,
                    file_progress_callback=lambda *args: file_updates.append(args),
                )

            install_tree = output / "Mods"
            self.assertTrue(Path(result["install_tree"]).samefile(install_tree))
            self.assertTrue((install_tree / "CharacterA" / "mod.ini").is_file())
            self.assertTrue((install_tree / "CharacterA" / "used.dds.zst").is_file())
            self.assertTrue((install_tree / "Collection" / "CharacterB" / "mod.ini").is_file())
            self.assertTrue(Path(result["mods"][0]["output"]).samefile(install_tree / "CharacterA"))
            self.assertTrue(Path(result["mods"][1]["output"]).samefile(install_tree / "Collection" / "CharacterB"))
            self.assertTrue((output / "batch-report.json").is_file())
            self.assertTrue((output / "batch-report.csv").is_file())
            self.assertTrue((output / "manifests" / "001_CharacterA.runtime-manifest.json").is_file())
            self.assertIn("CharacterA/used.dds", (output / "remove-originals-after-testing.txt").read_text(encoding="utf-8"))
            self.assertTrue(file_updates)
            # The source is never overwritten; overlay output contains only changed files.
            self.assertTrue((first / "used.dds").is_file())
            self.assertFalse((install_tree / "CharacterA" / "used.dds").exists())

    def test_runtime_batch_root_is_not_duplicated_when_selected_parent_is_mod_root(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            mod = self._mod(base, "OneMod")
            output = base / "batch-output"

            def fake_candidate(report, output_dir, **kwargs):
                target = Path(output_dir)
                target.mkdir(parents=True)
                (target / "config.ini").write_text("filename = tex.dds.zst\n", encoding="utf-8")
                (target / "tex.dds.zst").write_bytes(b"zst")
                return {
                    "output": str(target), "output_bytes": 10, "saved_bytes": 5,
                    "saved_percent": 50.0, "compressed_files": 1,
                    "raw_fallback_files": 0, "unreferenced_payload_files_left_raw": 0,
                    "runtime_limit_fallback_files": 0, "compressed_input_bytes": 10,
                    "static_ini_referenced_payload_stored_bytes": 5,
                    "compressed_stored_bytes": 5,
                    "manifest": {
                        "overlay_files": ["config.ini", "tex.dds.zst"],
                        "source_files_to_remove": ["tex.dds"],
                    },
                }

            with patch("mod_optimizer.runtime_package.create_runtime_candidate", side_effect=fake_candidate):
                result = run_batch(
                    [mod], output, action="runtime", source_parent=mod,
                )

            self.assertTrue((output / "Mods" / "config.ini").is_file())
            self.assertTrue((output / "Mods" / "tex.dds.zst").is_file())
            self.assertFalse((output / "Mods" / "OneMod").exists())
            self.assertTrue(Path(result["mods"][0]["output"]).samefile(output / "Mods"))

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
