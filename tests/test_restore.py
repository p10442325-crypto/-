from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

import zstandard

from mod_optimizer.auto_optimize import optimize_mods_folder
from mod_optimizer.restore import (
    RestoreError,
    restore_mod_folder_contents,
    restore_optimized_output,
)
from mod_optimizer.single_mod import optimize_single_mod_folder


class RestoreOptimizedOutputTests(unittest.TestCase):
    @staticmethod
    def _snapshot(root: Path) -> dict[str, bytes]:
        return {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file() and not path.is_symlink()
        }

    def test_full_mods_candidate_restores_original_files_and_ini_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            mods = base / "Mods"
            mod = mods / "CharacterA" / "Variant"
            (mod / "Textures").mkdir(parents=True)

            original_ini = (
                "[Texture]\r\n"
                'filename = "Textures\\Face.DDS" ; keep this comment\r\n'
                "[Mesh]\r\n"
                "filename = Mesh.buf\r\n"
                "[Preview]\r\n"
                "filename = Preview.png\r\n"
            ).encode("utf-8")
            originals = {
                "Mod.ini": original_ini,
                "Textures/Face.DDS": b"texture-pattern-1234567890" * 12000,
                "Mesh.buf": b"mesh-pattern-1234567890" * 16000,
                "Preview.png": b"png-preview-data",
                "Unused.buf": b"unreferenced-buffer-data" * 1000,
                "archive.bin.zst": b"unrelated-pre-existing-zstd-file",
            }
            for relative, data in originals.items():
                path = mod / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)

            (mods / "readme.txt").write_text("outside selected mod", encoding="utf-8")
            source_snapshot = self._snapshot(mods)

            optimized = optimize_mods_folder(mods, level=5)
            self.assertEqual(optimized["status"], "candidate_ready")
            compressed_mod = Path(optimized["candidate_mods"]) / "CharacterA" / "Variant"
            self.assertTrue((compressed_mod / "Mesh.buf.zst").is_file())
            self.assertTrue((compressed_mod / "Textures" / "Face.DDS.zst").is_file())
            self.assertFalse((compressed_mod / "Mesh.buf").exists())

            optimized_snapshot = self._snapshot(Path(optimized["candidate_mods"]))
            restored = restore_optimized_output(optimized["output_root"])
            self.assertEqual(restored["status"], "restored")
            restored_mods = Path(restored["restored_candidate"])
            self.assertEqual(self._snapshot(restored_mods), source_snapshot)
            self.assertEqual(self._snapshot(Path(optimized["candidate_mods"])), optimized_snapshot)
            self.assertEqual(restored["restored_file_count"], 2)
            self.assertEqual(restored["restored_ini_count"], 1)
            self.assertEqual((mod / "Mod.ini").read_bytes(), original_ini)

            report = Path(restored["report"])
            self.assertTrue(report.is_file())
            self.assertTrue((Path(restored["output_root"]) / "RESTORED_README.txt").is_file())
            self.assertTrue((restored_mods / "CharacterA" / "Variant" / "archive.bin.zst").is_file())

    def test_single_mod_candidate_restores_only_selected_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            mods = base / "Game" / "Mods"
            selected = mods / "Aino"
            shared = mods / "Shared"
            selected.mkdir(parents=True)
            shared.mkdir()

            original_ini = (
                "[Shared]\n"
                "filename = ../Shared/common.buf\n"
                "[Mesh]\n"
                "filename = Mesh.buf\n"
            ).encode("utf-8")
            (selected / "Mod.ini").write_bytes(original_ini)
            original_mesh = b"selected-mesh-pattern" * 10000
            (selected / "Mesh.buf").write_bytes(original_mesh)
            (selected / "notes.txt").write_text("keep me", encoding="utf-8")
            (shared / "common.buf").write_bytes(b"shared resource outside selection")

            source_snapshot = self._snapshot(selected)
            optimized = optimize_single_mod_folder(selected, level=5)
            self.assertEqual(optimized["status"], "candidate_ready")

            # The restore action can be launched by selecting the candidate folder itself.
            optimized_snapshot = self._snapshot(Path(optimized["selected_mod_candidate"]))
            restored = restore_optimized_output(optimized["selected_mod_candidate"])
            restored_mod = Path(restored["restored_candidate"])
            self.assertEqual(self._snapshot(restored_mod), source_snapshot)
            self.assertEqual(
                self._snapshot(Path(optimized["selected_mod_candidate"])),
                optimized_snapshot,
            )
            self.assertFalse((restored_mod.parent / "Shared").exists())
            self.assertEqual((restored_mod / "Mod.ini").read_bytes(), original_ini)
            self.assertEqual((restored_mod / "Mesh.buf").read_bytes(), original_mesh)

    def test_rejects_tampered_compressed_resource_without_publishing_partial_restore(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            mods = base / "Mods"
            mod = mods / "OneMod"
            mod.mkdir(parents=True)
            (mod / "Mod.ini").write_text(
                "[Mesh]\nfilename = Mesh.buf\n",
                encoding="utf-8",
            )
            (mod / "Mesh.buf").write_bytes(b"original-mesh-payload" * 10000)

            optimized = optimize_mods_folder(mods, level=5)
            candidate_mod = Path(optimized["candidate_mods"]) / "OneMod"
            compressed = candidate_mod / "Mesh.buf.zst"
            tampered_payload = b"t" * len(b"original-mesh-payload" * 10000)
            compressed.write_bytes(zstandard.ZstdCompressor().compress(tampered_payload))

            with self.assertRaisesRegex(RestoreError, "SHA-256"):
                restore_optimized_output(optimized["output_root"])

            self.assertTrue(compressed.is_file())
            self.assertFalse((candidate_mod / "Mesh.buf").exists())
            self.assertFalse(any(base.glob("XXMI_Restored_*")))


    def test_restores_standalone_mod_contents_after_optimizer_wrapper_is_deleted(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            original_mod = base / "Game" / "Mods" / "Aino"
            (original_mod / "Textures").mkdir(parents=True)

            original_ini = (
                "[Texture]\r\n"
                'filename = "Textures\\Face.DDS" ; keep comment\r\n'
                "[Mesh]\r\n"
                "filename = Mesh.buf\r\n"
            ).encode("utf-8")
            originals = {
                "Mod.ini": original_ini,
                "Textures/Face.DDS": b"face-texture-pattern-0123456789" * 9000,
                "Mesh.buf": b"mesh-buffer-pattern-0123456789" * 10000,
                "notes.txt": b"do not change",
                "custom.buf.zst": b"unrelated zst file",
            }
            for relative, payload in originals.items():
                path = original_mod / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(payload)
            original_snapshot = self._snapshot(original_mod)

            optimized = optimize_single_mod_folder(original_mod, level=5)
            packaged_mod = Path(optimized["selected_mod_candidate"])
            self.assertTrue((packaged_mod / "Mesh.buf.zst").is_file())
            self.assertTrue((packaged_mod / "Textures" / "Face.DDS.zst").is_file())

            # Keep only the optimized mod folder contents, then delete the optimizer wrapper.
            detached_mod = base / "detached" / "Aino"
            detached_mod.parent.mkdir(parents=True)
            shutil.copytree(packaged_mod, detached_mod)
            shutil.rmtree(optimized["output_root"])
            self.assertFalse((Path(optimized["output_root"]) / "batch-report.json").exists())

            optimized_snapshot = self._snapshot(detached_mod)
            restored = restore_mod_folder_contents(detached_mod)
            restored_mod = Path(restored["restored_candidate"])

            self.assertEqual(self._snapshot(restored_mod), original_snapshot)
            self.assertEqual(self._snapshot(detached_mod), optimized_snapshot)
            self.assertEqual((restored_mod / "Mod.ini").read_bytes(), original_ini)
            self.assertTrue((restored_mod / "custom.buf.zst").is_file())
            self.assertFalse((restored_mod / "Mesh.buf.zst").exists())
            self.assertFalse(restored["sha256_verified"])
            self.assertEqual(restored["restored_file_count"], 2)
            self.assertEqual(restored["restored_ini_count"], 1)

    def test_restores_full_mods_tree_from_contents_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            mods = base / "Mods"
            for mod_name, payload in (
                ("First", b"first-model-buffer" * 9000),
                ("Second", b"second-model-buffer" * 9000),
            ):
                mod = mods / mod_name
                mod.mkdir(parents=True)
                (mod / "Mod.ini").write_text(
                    "[Mesh]\nfilename = Mesh.buf\n",
                    encoding="utf-8",
                )
                (mod / "Mesh.buf").write_bytes(payload)

            optimized = optimize_mods_folder(mods, level=5)
            detached_mods = base / "only-mods-contents"
            shutil.copytree(optimized["candidate_mods"], detached_mods)
            shutil.rmtree(optimized["output_root"])

            restored = restore_mod_folder_contents(detached_mods)
            restored_mods = Path(restored["restored_candidate"])
            self.assertTrue((restored_mods / "First" / "Mesh.buf").is_file())
            self.assertTrue((restored_mods / "Second" / "Mesh.buf").is_file())
            self.assertIn(
                "filename = Mesh.buf",
                (restored_mods / "First" / "Mod.ini").read_text(encoding="utf-8"),
            )
            self.assertFalse((restored_mods / "First" / "Mesh.buf.zst").exists())
            self.assertFalse((restored_mods / "Second" / "Mesh.buf.zst").exists())

    def test_standalone_restore_refuses_to_overwrite_existing_raw_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            mod = Path(temp) / "Aino"
            mod.mkdir()
            (mod / "Mod.ini").write_text(
                "[Mesh]\nfilename = Mesh.buf.zst\n",
                encoding="utf-8",
            )
            (mod / "Mesh.buf").write_bytes(b"existing raw data")
            (mod / "Mesh.buf.zst").write_bytes(
                zstandard.ZstdCompressor(write_checksum=True).compress(b"compressed data")
            )
            with self.assertRaisesRegex(RestoreError, "이미 존재합니다"):
                restore_mod_folder_contents(mod)
            self.assertEqual((mod / "Mesh.buf").read_bytes(), b"existing raw data")
            self.assertTrue((mod / "Mesh.buf.zst").is_file())

    def test_standalone_restore_rejects_invalid_zstd_without_partial_output(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            mod = base / "Aino"
            mod.mkdir()
            (mod / "Mod.ini").write_text(
                "[Mesh]\nfilename = Mesh.buf.zst\n",
                encoding="utf-8",
            )
            (mod / "Mesh.buf.zst").write_bytes(b"not a zstandard frame")
            with self.assertRaisesRegex(RestoreError, "압축 해제에 실패"):
                restore_mod_folder_contents(mod)
            self.assertTrue((mod / "Mesh.buf.zst").is_file())
            self.assertFalse((mod / "Mesh.buf").exists())
            self.assertFalse(any(base.glob("XXMI_Restored_*")))


if __name__ == "__main__":
    unittest.main()
