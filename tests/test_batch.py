from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from threading import Event

from mod_optimizer.batch import BatchError, discover_mod_roots, run_batch


class BatchTests(unittest.TestCase):
    def _mod(self, parent: Path, name: str) -> Path:
        root = parent / name
        root.mkdir(parents=True)
        (root / "mod.ini").write_text(
            "[Resource]\nfilename = mesh.buf\n",
            encoding="utf-8",
        )
        (root / "mesh.buf").write_bytes(b"mesh-data-pattern-0123456789" * 4000)
        return root

    def test_discovery_finds_mods_and_ignores_nested_option_inis(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            one = self._mod(base, "one")
            nested = one / "options"
            nested.mkdir()
            (nested / "option.ini").write_text("[Option]\n", encoding="utf-8")
            two = self._mod(base, "two")
            (base / "desktop.ini").write_text("[.ShellClassInfo]\n", encoding="utf-8")

            self.assertEqual(discover_mod_roots(base, max_depth=3), [one.resolve(), two.resolve()])

    def test_discovery_ignores_generated_optimized_sibling_folders(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            mods = Path(temp) / "Mods"
            original = self._mod(mods, "CharacterA")
            self._mod(mods, "CharacterA_Optimized")
            self._mod(mods, "CharacterB_Optimized_2")

            self.assertEqual(discover_mod_roots(mods), [original.resolve()])

    def test_discovery_respects_max_depth(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            deep = base / "group" / "mod"
            deep.mkdir(parents=True)
            (deep / "mod.ini").write_text("[Resource]\n", encoding="utf-8")
            self.assertEqual(discover_mod_roots(base, max_depth=1), [])
            self.assertEqual(discover_mod_roots(base, max_depth=2), [deep.resolve()])

    def test_runtime_batch_preserves_relative_mod_paths_and_writes_one_report(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source_parent = base / "Mods"
            first = self._mod(source_parent, "CharacterA")
            second = self._mod(source_parent / "Collection", "CharacterB")
            output = base / "work"
            progress = []

            result = run_batch(
                [first, second],
                output,
                source_parent=source_parent,
                level=5,
                progress_callback=lambda *args: progress.append(args),
            )

            overlay = output / "Overlay"
            self.assertEqual(result["summary"]["mods_total"], 2)
            self.assertEqual(result["summary"]["mods_succeeded"], 2)
            self.assertEqual(result["summary"]["mods_failed"], 0)
            self.assertTrue((overlay / "CharacterA" / "mod.ini").is_file())
            self.assertTrue((overlay / "CharacterA" / "mesh.buf.zst").is_file())
            self.assertTrue((overlay / "Collection" / "CharacterB" / "mod.ini").is_file())
            self.assertTrue((overlay / "Collection" / "CharacterB" / "mesh.buf.zst").is_file())
            self.assertEqual(
                Path(result["mods"][0]["output"]).resolve(),
                (overlay / "CharacterA").resolve(),
            )
            self.assertEqual(
                Path(result["mods"][1]["output"]).resolve(),
                (overlay / "Collection" / "CharacterB").resolve(),
            )
            report = json.loads((output / "batch-report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["action"], "runtime")
            self.assertEqual(report["summary"]["changed_files"], 4)
            self.assertTrue((output / "manifests" / "001_CharacterA.manifest.json").is_file())
            self.assertIn(
                "CharacterA/mesh.buf",
                (output / "remove-originals-after-testing.txt").read_text(encoding="utf-8"),
            )
            self.assertTrue(progress)
            self.assertTrue((first / "mesh.buf").is_file())
            self.assertFalse((first / "mesh.buf.zst").exists())

    def test_selected_mods_folder_itself_can_be_a_single_mod(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            mods = base / "Mods"
            mods.mkdir()
            (mods / "Mod.ini").write_text(
                "[Resource]\nfilename = Mesh.buf\n",
                encoding="utf-8",
            )
            (mods / "Mesh.buf").write_bytes(b"mesh-data-pattern-0123456789" * 4000)

            result = run_batch(
                [mods],
                base / "work",
                source_parent=mods,
                level=5,
            )

            overlay = base / "work" / "Overlay"
            self.assertEqual(result["summary"]["mods_succeeded"], 1)
            self.assertTrue((overlay / "Mod.ini").is_file())
            self.assertTrue((overlay / "Mesh.buf.zst").is_file())
            self.assertEqual(Path(result["mods"][0]["output"]).resolve(), overlay.resolve())

    def test_cancel_before_processing_creates_report_but_no_mod_overlay(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source_parent = base / "Mods"
            first = self._mod(source_parent, "first")
            cancel = Event()
            cancel.set()

            result = run_batch(
                [first],
                base / "work",
                source_parent=source_parent,
                cancel_event=cancel,
            )

            self.assertEqual(result["summary"]["mods_succeeded"], 0)
            self.assertEqual(result["summary"]["mods_cancelled"], 1)
            self.assertEqual(result["mods"][0]["status"], "cancelled")
            self.assertTrue((base / "work" / "batch-report.json").is_file())
            self.assertFalse((base / "work" / "Overlay" / "first").exists())

    def test_rejects_overlapping_roots_and_output_inside_source(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            parent = base / "Mods"
            mod = self._mod(parent, "mod")
            nested = mod / "nested"
            nested.mkdir()
            (nested / "nested.ini").write_text("[x]\n", encoding="utf-8")

            with self.assertRaises(BatchError):
                run_batch([mod, nested], base / "work", source_parent=parent)
            with self.assertRaises(BatchError):
                run_batch([mod], mod / "work", source_parent=parent)


if __name__ == "__main__":
    unittest.main()
