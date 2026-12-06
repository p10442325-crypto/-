from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

try:
    import zstandard
except ImportError:  # pragma: no cover - dependency is declared in pyproject
    zstandard = None

from mod_optimizer.analyzer import analyze_directory
from mod_optimizer.zstd_preview import ZstdPreviewError, create_zstd_preview


@unittest.skipIf(zstandard is None, "zstandard package is required")
class ZstdPreviewTests(unittest.TestCase):
    def test_compresses_asset_and_verifies_exact_restoration(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            source.mkdir()

            raw_asset = (b"BC7-like repetitive binary pattern\\x00\\x01\\x02\\x03" * 65536)
            (source / "skin.dds").write_bytes(raw_asset)
            (source / "mesh.buf").write_bytes(b"vertex-data-" * 4096)
            (source / "mod.ini").write_text(
                "[ResourceSkin]\nfilename = skin.dds\n",
                encoding="utf-8",
            )
            (source / "preview.jpg").write_bytes(os.urandom(1024))

            report = analyze_directory(source, hash_duplicates=False)
            output = base / "compressed_preview"
            progress = []
            result = create_zstd_preview(
                report,
                output,
                level=9,
                progress_callback=lambda current, total, name: progress.append(
                    (current, total, name)
                ),
            )

            manifest = json.loads(
                (output / "manifest.json").read_text(encoding="utf-8")
            )
            skin_entry = next(item for item in manifest["assets"] if item["source_path"] == "skin.dds")
            mesh_entry = next(item for item in manifest["assets"] if item["source_path"] == "mesh.buf")
            compressed_skin = output / Path(skin_entry["stored_path"])
            self.assertEqual(skin_entry["codec"], "zstd")
            self.assertTrue(compressed_skin.is_file())

            compressed_bytes = compressed_skin.read_bytes()
            self.assertEqual(zstandard.frame_content_size(compressed_bytes), len(raw_asset))
            self.assertEqual(
                zstandard.ZstdDecompressor().decompress(compressed_bytes),
                raw_asset,
            )

            self.assertTrue((output / "metadata" / "mod.ini").is_file())
            self.assertTrue((output / "metadata" / "preview.jpg").is_file())
            self.assertTrue((output / "NOT_INSTALLABLE.txt").is_file())
            self.assertFalse(manifest["installable_by_stock_3dmigoto"])
            self.assertEqual(manifest["target_runtime_family"], "XXMI")
            self.assertEqual(manifest["intended_importers"], ["GIMI", "SRMI", "ZZMI"])
            self.assertFalse(manifest["installable_by_stock_xxmi"])
            self.assertTrue(all(item["restored_and_verified"] for item in manifest["assets"]))
            self.assertTrue(Path(result["output"]).samefile(output))
            self.assertEqual(progress[-1][0], 4)
            self.assertEqual((source / "skin.dds").read_bytes(), raw_asset)
            self.assertEqual(mesh_entry["codec"], "zstd")
            # The all-payload preview includes unreferenced mesh.buf, but this
            # metric uses only static INI references and is comparable to the
            # actual runtime candidate's eligible payload savings.
            self.assertEqual(manifest["static_ini_referenced_asset_input_bytes"], len(raw_asset))
            self.assertEqual(manifest["static_ini_referenced_asset_stored_bytes"], skin_entry["stored_bytes"])
            self.assertEqual(
                manifest["static_ini_referenced_asset_saved_bytes"],
                len(raw_asset) - skin_entry["stored_bytes"],
            )
            self.assertEqual(
                result["static_ini_referenced_asset_saved_percent"],
                manifest["static_ini_referenced_asset_saved_percent"],
            )

    def test_copies_incompressible_asset_raw_when_compression_is_not_smaller(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            source.mkdir()
            raw_asset = os.urandom(128 * 1024)
            (source / "random.buf").write_bytes(raw_asset)
            (source / "mod.ini").write_text(
                "[ResourceMesh]\nfilename = random.buf\n",
                encoding="utf-8",
            )

            report = analyze_directory(source, hash_duplicates=False)
            output = base / "preview"
            result = create_zstd_preview(report, output, level=5)

            manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
            entry = manifest["assets"][0]
            self.assertEqual(entry["codec"], "raw")
            self.assertEqual((output / entry["stored_path"]).read_bytes(), raw_asset)
            self.assertEqual(result["raw_asset_files"], 1)
            self.assertEqual(result["compressed_asset_files"], 0)

    def test_rejects_output_inside_source_and_stale_report(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            source.mkdir()
            ini = source / "mod.ini"
            ini.write_text(
                "[ResourceMesh]\nfilename = mesh.buf\n",
                encoding="utf-8",
            )
            (source / "mesh.buf").write_bytes(b"vertex data" * 1000)
            report = analyze_directory(source, hash_duplicates=False)

            with self.assertRaises(ValueError):
                create_zstd_preview(report, source / "preview", level=5)

            (source / "new.buf").write_bytes(b"new data")
            with self.assertRaises(ZstdPreviewError):
                create_zstd_preview(report, base / "stale_preview", level=5)
            self.assertFalse((base / "stale_preview").exists())


if __name__ == "__main__":
    unittest.main()
