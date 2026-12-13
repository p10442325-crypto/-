from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mod_optimizer.auto_optimize import AutoOptimizeError, optimize_mods_folder
from mod_optimizer.single_mod import optimize_single_mod_folder


class SingleModOptimizerTests(unittest.TestCase):
    def test_creates_named_standalone_candidate_without_touching_source(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            mods_root = base / "Mods"
            mod = mods_root / "CharacterGroup" / "Aino"
            mod.mkdir(parents=True)

            original_ini = (
                "[Resource]\n"
                "filename = Mesh.buf\n"
            ).encode("utf-8")
            original_payload = b"mesh-data-pattern-0123456789" * 12000
            (mod / "Mod.ini").write_bytes(original_ini)
            (mod / "Mesh.buf").write_bytes(original_payload)
            (mod / "readme.txt").write_text("keep this file", encoding="utf-8")

            result = optimize_single_mod_folder(mod, level=5)

            self.assertEqual(result["status"], "candidate_ready")
            output_root = Path(result["output_root"])
            self.assertEqual(output_root.parent.resolve(), base.resolve())
            self.assertNotIn(mods_root.resolve(), output_root.resolve().parents)

            candidate = Path(result["candidate_mods"])
            self.assertEqual(candidate.name, "Aino")
            self.assertTrue((candidate / "Mod.ini").is_file())
            self.assertTrue((candidate / "Mesh.buf.zst").is_file())
            self.assertFalse((candidate / "Mesh.buf").exists())
            self.assertEqual((candidate / "readme.txt").read_text(encoding="utf-8"), "keep this file")

            self.assertEqual((mod / "Mod.ini").read_bytes(), original_ini)
            self.assertEqual((mod / "Mesh.buf").read_bytes(), original_payload)
            self.assertFalse((mod / "Mesh.buf.zst").exists())

            batch = result["batch"]
            self.assertEqual(batch["selection_mode"], "single_mod")
            self.assertEqual(batch["selected_mod"], "Aino")
            self.assertEqual(batch["install_tree"], str(candidate))
            self.assertEqual(batch["mods"][0]["output"], str(candidate))

            deployment_report = Path(result["deployment"]["deployment_report"])
            report_data = json.loads(deployment_report.read_text(encoding="utf-8"))
            self.assertEqual(report_data["target_root"], str(candidate))

    def test_single_mod_candidate_matches_existing_full_folder_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            single_mod = base / "Game" / "Mods" / "Aino"
            legacy_mod = base / "Legacy" / "Aino"
            single_mod.mkdir(parents=True)
            legacy_mod.mkdir(parents=True)

            ini = (
                "[Texture]\n"
                "filename = textures/Face.dds\n"
                "[Mesh]\n"
                "filename = Mesh.buf\n"
            ).encode("utf-8")
            texture = b"DDS-asset-pattern-0123456789" * 2000
            mesh = b"mesh-data-pattern-0123456789" * 12000

            for mod in (single_mod, legacy_mod):
                (mod / "Mod.ini").write_bytes(ini)
                (mod / "Mesh.buf").write_bytes(mesh)
                (mod / "textures").mkdir()
                (mod / "textures" / "Face.dds").write_bytes(texture)

            legacy_result = optimize_mods_folder(legacy_mod, level=5)
            single_result = optimize_single_mod_folder(single_mod, level=5)

            self.assertEqual(legacy_result["status"], "candidate_ready")
            self.assertEqual(single_result["status"], "candidate_ready")

            legacy_candidate = Path(legacy_result["candidate_mods"])
            single_candidate = Path(single_result["candidate_mods"])

            def snapshot(root: Path) -> dict[str, bytes]:
                return {
                    path.relative_to(root).as_posix(): path.read_bytes()
                    for path in root.rglob("*")
                    if path.is_file()
                }

            self.assertEqual(snapshot(single_candidate), snapshot(legacy_candidate))

    def test_rejects_folder_without_a_root_level_mod_ini(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "NotAMod"
            folder.mkdir()
            (folder / "notes.txt").write_text("no ini here", encoding="utf-8")

            with self.assertRaisesRegex(AutoOptimizeError, "모드 INI"):
                optimize_single_mod_folder(folder)

    def test_no_change_result_is_still_marked_as_single_mod(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            mod = Path(temp) / "EmptyMod"
            mod.mkdir()
            (mod / "Mod.ini").write_text("[Constants]\n", encoding="utf-8")
            (mod / "texture.png").write_bytes(b"not a compressible payload")

            result = optimize_single_mod_folder(mod, level=5)

            self.assertEqual(result["status"], "no_changes")
            self.assertEqual(Path(result["output_root"]).parent.resolve(), mod.parent.resolve())
            self.assertEqual(result["batch"]["selection_mode"], "single_mod")
            self.assertEqual(result["batch"]["selected_mod"], "EmptyMod")
            self.assertIsNone(result["candidate_mods"])


if __name__ == "__main__":
    unittest.main()
