from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mod_optimizer.auto_optimize import optimize_mods_folder


class AutoOptimizeTests(unittest.TestCase):
    def test_one_mods_folder_is_discovered_optimized_and_installed_in_place(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            mods = base / "Mods"
            mod = mods / "CharacterA" / "Variant"
            textures = mod / "textures"
            textures.mkdir(parents=True)
            (textures / "Face.png").write_bytes(b"png-support-file")
            original_payload = b"mesh-data-pattern-0123456789" * 12000
            (mod / "Mesh.buf").write_bytes(original_payload)
            original_ini = (
                "[Texture]\nfilename = textures/Face.png\n"
                "[Mesh]\nfilename = Mesh.buf\n"
            ).encode("utf-8")
            (mod / "Mod.ini").write_bytes(original_ini)

            result = optimize_mods_folder(mods, level=5)

            self.assertEqual(result["status"], "installed")
            self.assertEqual(result["batch"]["summary"]["mods_total"], 1)
            self.assertEqual(result["batch"]["summary"]["mods_succeeded"], 1)
            self.assertTrue((mod / "Mesh.buf.zst").is_file())
            self.assertIn(b"filename = Mesh.buf.zst", (mod / "Mod.ini").read_bytes())
            self.assertEqual((mod / "Mesh.buf").read_bytes(), original_payload)
            self.assertEqual((textures / "Face.png").read_bytes(), b"png-support-file")

            output_root = Path(result["output_root"])
            self.assertEqual(output_root.parent.resolve(), mods.parent.resolve())
            self.assertNotEqual(output_root.parent, mods)
            deployment = result["deployment"]
            self.assertEqual(deployment["installed_count"], 2)
            self.assertEqual(deployment["required_existing_files_checked"], 1)
            backup_ini = Path(deployment["backup_directory"]) / "CharacterA" / "Variant" / "Mod.ini"
            self.assertEqual(backup_ini.read_bytes(), original_ini)
            self.assertTrue(Path(deployment["deployment_report"]).is_file())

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
            install.assert_not_called()
            self.assertEqual(
                (mod / "Mod.ini").read_text(encoding="utf-8"),
                "[Resource]\nfilename = Mesh.buf\n",
            )


if __name__ == "__main__":
    unittest.main()
