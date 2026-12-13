from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import zstandard

from mod_optimizer.auto_optimize import optimize_mods_folder
from mod_optimizer.restore import RestoreError, restore_optimized_output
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


if __name__ == "__main__":
    unittest.main()
