from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mod_optimizer.auto_optimize import AutoOptimizeError, optimize_mods_folder
from mod_optimizer.single_mod import optimize_single_mod_folder


class SingleModOptimizerTests(unittest.TestCase):
    def test_preserves_full_mods_tree_and_optimizes_only_selected_mod(self) -> None:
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

            other_mod = mods_root / "OtherMod"
            other_mod.mkdir()
            (other_mod / "Mod.ini").write_text(
                "[Resource]\nfilename = Other.buf\n",
                encoding="utf-8",
            )
            other_payload = b"other-mod-must-remain-raw" * 4000
            (other_mod / "Other.buf").write_bytes(other_payload)

            result = optimize_single_mod_folder(mod, level=5)

            self.assertEqual(result["status"], "candidate_ready")
            output_root = Path(result["output_root"])
            self.assertEqual(output_root.parent.resolve(), base.resolve())
            self.assertNotIn(mods_root.resolve(), output_root.resolve().parents)

            candidate = Path(result["candidate_mods"])
            self.assertEqual(candidate.name, "Mods")
            selected_candidate = candidate / "CharacterGroup" / "Aino"
            self.assertEqual(
                Path(result["selected_mod_candidate"]),
                selected_candidate,
            )
            self.assertTrue((selected_candidate / "Mod.ini").is_file())
            self.assertTrue((selected_candidate / "Mesh.buf.zst").is_file())
            self.assertFalse((selected_candidate / "Mesh.buf").exists())
            self.assertEqual(
                (selected_candidate / "readme.txt").read_text(encoding="utf-8"),
                "keep this file",
            )

            self.assertEqual((mod / "Mod.ini").read_bytes(), original_ini)
            self.assertEqual((mod / "Mesh.buf").read_bytes(), original_payload)
            self.assertFalse((mod / "Mesh.buf.zst").exists())

            batch = result["batch"]
            self.assertEqual(batch["selection_mode"], "single_mod")
            self.assertEqual(batch["selected_mod"], "CharacterGroup/Aino")
            self.assertEqual(batch["summary"]["mods_total"], 1)
            self.assertEqual(
                (candidate / "OtherMod" / "Other.buf").read_bytes(),
                other_payload,
            )
            self.assertFalse((candidate / "OtherMod" / "Other.buf.zst").exists())
            self.assertEqual(batch["install_tree"], str(candidate))
            self.assertEqual(batch["mods"][0]["output"], str(selected_candidate))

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
            single_candidate = Path(single_result["selected_mod_candidate"])

            def snapshot(root: Path) -> dict[str, bytes]:
                return {
                    path.relative_to(root).as_posix(): path.read_bytes()
                    for path in root.rglob("*")
                    if path.is_file()
                }

            self.assertEqual(snapshot(single_candidate), snapshot(legacy_candidate))

    def test_keeps_sibling_resources_used_by_parent_relative_ini_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            game = Path(temp) / "Game"
            mods = game / "Mods"
            selected = mods / "Aino"
            shared = mods / "Shared"
            selected.mkdir(parents=True)
            shared.mkdir()
            (selected / "Mod.ini").write_text(
                "[SharedResource]\n"
                "filename = ../Shared/common.buf\n"
                "[OwnResource]\n"
                "filename = Own.buf\n",
                encoding="utf-8",
            )
            (selected / "Own.buf").write_bytes(b"own-mesh-data" * 5000)
            shared_bytes = b"shared-resource-data" * 3000
            (shared / "common.buf").write_bytes(shared_bytes)

            result = optimize_single_mod_folder(selected, level=5)

            self.assertEqual(result["status"], "candidate_ready")
            candidate_mods = Path(result["candidate_mods"])
            candidate_selected = candidate_mods / "Aino"
            self.assertTrue((candidate_mods / "Shared" / "common.buf").is_file())
            self.assertEqual(
                (candidate_mods / "Shared" / "common.buf").read_bytes(),
                shared_bytes,
            )
            self.assertTrue((candidate_selected / "Own.buf.zst").is_file())
            self.assertFalse((candidate_selected / "Own.buf").exists())
            self.assertIn(
                "../Shared/common.buf",
                (candidate_selected / "Mod.ini").read_text(encoding="utf-8"),
            )

    def test_ignores_stale_zstd_pair_in_an_unselected_mod(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            mods = Path(temp) / "Mods"
            selected = mods / "Selected"
            unrelated = mods / "Unrelated"
            selected.mkdir(parents=True)
            unrelated.mkdir()
            (selected / "Mod.ini").write_text(
                "[Resource]\nfilename = Own.buf\n",
                encoding="utf-8",
            )
            (selected / "Own.buf").write_bytes(b"selected-resource" * 5000)
            (unrelated / "Mod.ini").write_text(
                "[OldResource]\nfilename = Old.buf.zst\n",
                encoding="utf-8",
            )
            (unrelated / "Old.buf").write_bytes(b"old-raw-resource")
            (unrelated / "Old.buf.zst").write_bytes(b"old-compressed-resource")

            result = optimize_single_mod_folder(selected, level=5)

            self.assertEqual(result["status"], "candidate_ready")
            candidate = Path(result["candidate_mods"])
            self.assertTrue((candidate / "Unrelated" / "Old.buf").is_file())
            self.assertTrue((candidate / "Unrelated" / "Old.buf.zst").is_file())
            self.assertTrue((candidate / "Selected" / "Own.buf.zst").is_file())

    def test_rejects_stale_zstd_reference_from_selected_mod_to_shared_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            mods = Path(temp) / "Mods"
            selected = mods / "Selected"
            shared = mods / "Shared"
            selected.mkdir(parents=True)
            shared.mkdir()
            (selected / "Mod.ini").write_text(
                "[SharedResource]\nfilename = ../Shared/Old.buf.zst\n",
                encoding="utf-8",
            )
            (shared / "Old.buf").write_bytes(b"old-raw-resource")
            (shared / "Old.buf.zst").write_bytes(b"old-compressed-resource")

            with self.assertRaisesRegex(RuntimeError, "이전 실험 버전"):
                optimize_single_mod_folder(selected, level=5)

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
            self.assertEqual(
                Path(result["output_root"]).parent.resolve(),
                mod.parent.parent.resolve(),
            )
            self.assertEqual(result["batch"]["selection_mode"], "single_mod")
            self.assertEqual(result["batch"]["selected_mod"], "EmptyMod")
            self.assertIsNone(result["candidate_mods"])


if __name__ == "__main__":
    unittest.main()
