from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mod_optimizer.auto_optimize import AutoOptimizeError, optimize_mods_folder
from mod_optimizer.single_mod import optimize_single_mod_folder


class SingleModOptimizerTests(unittest.TestCase):
    def test_copies_only_selected_mod_folder(self) -> None:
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
            candidate = Path(result["candidate_mods"])
            self.assertEqual(output_root, candidate)
            self.assertEqual(output_root.parent.resolve(), mod.parent.resolve())
            self.assertEqual(candidate.name, "Aino_Optimized")
            selected_candidate = candidate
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
            self.assertEqual(batch["selected_mod"], "Aino")
            self.assertEqual(batch["summary"]["mods_total"], 1)
            self.assertFalse((candidate / "OtherMod").exists())
            self.assertEqual((other_mod / "Other.buf").read_bytes(), other_payload)
            self.assertEqual(batch["install_tree"], str(candidate))
            self.assertEqual(batch["mods"][0]["output"], str(selected_candidate))

            self.assertIsNone(result["deployment"]["deployment_report"])
            self.assertEqual(
                {item.name for item in mod.parent.iterdir()},
                {"Aino", "Aino_Optimized"},
            )

    def test_finds_nested_ini_and_writes_only_clean_candidate_beside_selection(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            selected = base / "Mods" / "NestedMod"
            config = selected / "Config"
            config.mkdir(parents=True)
            payload = b"nested-ini-resource-pattern-0123456789" * 12000
            (config / "Mod.ini").write_text(
                "[Resource]\\nfilename = ../Mesh.buf\\n",
                encoding="utf-8",
            )
            (selected / "Mesh.buf").write_bytes(payload)
            (selected / "readme.txt").write_text("keep this file", encoding="utf-8")

            result = optimize_single_mod_folder(selected, level=5)

            self.assertEqual(result["status"], "candidate_ready")
            candidate = Path(result["candidate_mods"])
            self.assertEqual(candidate, Path(result["output_root"]))
            self.assertEqual(candidate.parent.resolve(), selected.parent.resolve())
            self.assertEqual(candidate.name, "NestedMod_Optimized")
            self.assertTrue((candidate / "Config" / "Mod.ini").is_file())
            self.assertIn(
                "../Mesh.buf.zst",
                (candidate / "Config" / "Mod.ini").read_text(encoding="utf-8"),
            )
            self.assertTrue((candidate / "Mesh.buf.zst").is_file())
            self.assertFalse((candidate / "Mesh.buf").exists())
            self.assertTrue((selected / "Mesh.buf").is_file())
            self.assertEqual(
                {item.name for item in selected.parent.iterdir()},
                {"NestedMod", "NestedMod_Optimized"},
            )
            self.assertIsNone(result["deployment"]["deployment_report"])
            self.assertIsNone(result["batch"]["mods"][0]["manifest"])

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

    def test_does_not_copy_sibling_resources_outside_selected_folder(self) -> None:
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
            candidate = Path(result["candidate_mods"])
            self.assertFalse((candidate / "Shared").exists())
            self.assertTrue((candidate / "Own.buf.zst").is_file())
            self.assertFalse((candidate / "Own.buf").exists())
            self.assertIn(
                "../Shared/common.buf",
                (candidate / "Mod.ini").read_text(encoding="utf-8"),
            )
            self.assertTrue(
                any("../Shared/common.buf" in item
                    for item in result["batch"]["mods"][0]["diagnostics"])
            )

    def test_ignores_stale_zstd_pair_in_sibling_mod(self) -> None:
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
            self.assertFalse((candidate / "Unrelated").exists())
            self.assertTrue((candidate / "Own.buf.zst").is_file())

    def test_external_stale_zstd_pair_does_not_block_selected_mod(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            mods = Path(temp) / "Mods"
            selected = mods / "Selected"
            shared = mods / "Shared"
            selected.mkdir(parents=True)
            shared.mkdir()
            (selected / "Mod.ini").write_text(
                "[SharedResource]\n"
                "filename = ../Shared/Old.buf.zst\n"
                "[OwnResource]\n"
                "filename = Own.buf\n",
                encoding="utf-8",
            )
            (selected / "Own.buf").write_bytes(b"own-mesh-data" * 5000)
            (shared / "Old.buf").write_bytes(b"old-raw-resource")
            (shared / "Old.buf.zst").write_bytes(b"old-compressed-resource")

            result = optimize_single_mod_folder(selected, level=5)

            self.assertEqual(result["status"], "candidate_ready")
            candidate = Path(result["candidate_mods"])
            self.assertTrue((candidate / "Own.buf.zst").is_file())
            self.assertFalse((candidate / "Shared").exists())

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
            self.assertIsNone(result["output_root"])
            self.assertFalse(any(
                item.name.startswith("XXMI_Optimized_")
                for item in mod.parent.iterdir()
            ))
            self.assertEqual(result["batch"]["selection_mode"], "single_mod")
            self.assertEqual(result["batch"]["selected_mod"], "EmptyMod")
            self.assertIsNone(result["candidate_mods"])


if __name__ == "__main__":
    unittest.main()
