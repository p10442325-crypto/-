from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mod_optimizer.auto_optimize import optimize_mods_folder


class AutoOptimizeTests(unittest.TestCase):
    def test_one_mods_folder_creates_full_original_shaped_copy_without_touching_source(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            mods = base / "Mods"
            mod = mods / "CharacterA" / "Variant"
            textures = mod / "textures"
            textures.mkdir(parents=True)
            (textures / "Face.png").write_bytes(b"png-support-file")
            (mod / "empty-folder").mkdir()
            original_payload = b"mesh-data-pattern-0123456789" * 12000
            (mod / "Mesh.buf").write_bytes(original_payload)
            (mod / "archive.bin").write_bytes(b"unrelated raw companion")
            (mod / "Unreferenced.buf").write_bytes(b"unreferenced raw buffer")
            (mod / "archive.bin.zst").write_bytes(b"unrelated compressed companion")
            original_ini = (
                "[Texture]\nfilename = textures/Face.png\n"
                "[Mesh]\nfilename = Mesh.buf\n"
            ).encode("utf-8")
            (mod / "Mod.ini").write_bytes(original_ini)

            result = optimize_mods_folder(mods, level=5)

            self.assertEqual(result["status"], "candidate_ready")
            self.assertEqual(result["batch"]["summary"]["mods_total"], 1)
            self.assertEqual(result["batch"]["summary"]["mods_succeeded"], 1)

            candidate = Path(result["candidate_mods"])
            candidate_mod = candidate / "CharacterA" / "Variant"
            self.assertTrue((candidate_mod / "Mesh.buf.zst").is_file())
            self.assertIn(b"filename = Mesh.buf.zst", (candidate_mod / "Mod.ini").read_bytes())
            self.assertFalse((candidate_mod / "Mesh.buf").exists())
            self.assertTrue((candidate_mod / "Mesh.buf.zst").is_file())
            self.assertTrue((candidate_mod / "Unreferenced.buf").is_file())
            self.assertEqual(result["batch"]["summary"]["original_files_removed"], 1)
            self.assertEqual((candidate_mod / "textures" / "Face.png").read_bytes(), b"png-support-file")
            self.assertTrue((candidate_mod / "archive.bin").is_file())
            self.assertTrue((candidate_mod / "archive.bin.zst").is_file())

            original_files = {
                path.relative_to(mods).as_posix()
                for path in mods.rglob("*") if path.is_file()
            }
            candidate_files = {
                path.relative_to(candidate).as_posix()
                for path in candidate.rglob("*") if path.is_file()
            }
            self.assertEqual(
                (original_files - {"CharacterA/Variant/Mesh.buf"})
                | {"CharacterA/Variant/Mesh.buf.zst"},
                candidate_files,
            )
            self.assertTrue((candidate_mod / "empty-folder").is_dir())
            original_dirs = {
                path.relative_to(mods).as_posix()
                for path in mods.rglob("*") if path.is_dir() and not path.is_symlink()
            }
            candidate_dirs = {
                path.relative_to(candidate).as_posix()
                for path in candidate.rglob("*") if path.is_dir() and not path.is_symlink()
            }
            self.assertEqual(original_dirs, candidate_dirs)
            self.assertEqual((mod / "Mod.ini").read_bytes(), original_ini)
            self.assertEqual((mod / "Mesh.buf").read_bytes(), original_payload)
            self.assertFalse((mod / "Mesh.buf.zst").exists())

            output_root = Path(result["output_root"])
            self.assertEqual(output_root.parent.resolve(), mods.parent.resolve())
            self.assertEqual(Path(result["batch"]["install_tree"]).resolve(), candidate.resolve())
            self.assertFalse((output_root / "Overlay").exists())
            deployment = result["deployment"]
            self.assertEqual(deployment["installed_count"], 2)
            self.assertEqual(deployment["required_existing_files_checked"], 1)
            backup_ini = Path(deployment["backup_directory"]) / "CharacterA" / "Variant" / "Mod.ini"
            self.assertEqual(backup_ini.read_bytes(), original_ini)
            self.assertTrue(Path(deployment["deployment_report"]).is_file())
            self.assertEqual(deployment["removed_original_files"], ["CharacterA/Variant/Mesh.buf"])
            removed_list = output_root / "removed-originals-from-candidate.txt"
            self.assertIn("CharacterA/Variant/Mesh.buf", removed_list.read_text(encoding="utf-8").splitlines())
            self.assertTrue((output_root / "CANDIDATE_README.txt").is_file())

    def test_rejects_previously_optimized_tree_with_raw_and_zst_pair(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            mods = Path(temp) / "Mods"
            mod = mods / "OneMod"
            mod.mkdir(parents=True)
            (mod / "Mod.ini").write_text("[Resource]\nfilename = Mesh.buf.zst\n", encoding="utf-8")
            (mod / "Mesh.buf").write_bytes(b"original")
            (mod / "Mesh.buf.zst").write_bytes(b"compressed")

            with self.assertRaisesRegex(RuntimeError, "이전 실험 버전"):
                optimize_mods_folder(mods)

            self.assertEqual((mod / "Mod.ini").read_text(encoding="utf-8"), "[Resource]\nfilename = Mesh.buf.zst\n")
            self.assertEqual((mod / "Mesh.buf").read_bytes(), b"original")

    def test_mod_discovery_ignores_windows_desktop_ini_in_mods_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            mods = Path(temp) / "Mods"
            mods.mkdir()
            (mods / "desktop.ini").write_text("[.ShellClassInfo]\n", encoding="utf-8")
            mod = mods / "CharacterA" / "Variant"
            mod.mkdir(parents=True)
            (mod / "Mod.ini").write_text("[Resource]\n", encoding="utf-8")

            result = optimize_mods_folder(mods, level=5)

            self.assertEqual(result["status"], "no_changes")
            self.assertEqual(result["batch"]["summary"]["mods_total"], 1)
            self.assertEqual(Path(result["batch"]["mods"][0]["source"]).resolve(), mod.resolve())
            self.assertTrue((mods / "desktop.ini").is_file())

    def test_any_failed_mod_prevents_partial_install(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            mods = base / "Mods"
            mod = mods / "OneMod"
            mod.mkdir(parents=True)
            (mod / "Mod.ini").write_text("[Resource]\nfilename = Mesh.buf\n", encoding="utf-8")

            batch_result = {
                "summary": {
                    "mods_total": 2,
                    "mods_succeeded": 1,
                    "mods_failed": 1,
                    "mods_cancelled": 0,
                    "changed_files": 2,
                },
                "mods": [
                    {"name": "OneMod", "status": "success"},
                    {"name": "BrokenMod", "status": "failed", "error": "test error"},
                ],
            }
            with (
                patch("mod_optimizer.auto_optimize.discover_mod_roots", return_value=[mod]),
                patch("mod_optimizer.auto_optimize.run_batch", return_value=batch_result),
                patch("mod_optimizer.auto_optimize.install_runtime_overlay") as install,
            ):
                result = optimize_mods_folder(mods)

            self.assertEqual(result["status"], "incomplete")
            self.assertIsNone(result["deployment"])
            self.assertIsNone(result["candidate_mods"])
            self.assertIsNone(result["batch"]["install_tree"])
            self.assertFalse((Path(result["output_root"]) / "Overlay").exists())
            self.assertTrue((Path(result["output_root"]) / "batch-report.json").is_file())
            install.assert_not_called()
            self.assertEqual(
                (mod / "Mod.ini").read_text(encoding="utf-8"),
                "[Resource]\nfilename = Mesh.buf\n",
            )


if __name__ == "__main__":
    unittest.main()
