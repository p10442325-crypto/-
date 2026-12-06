from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import zstandard
except ImportError:  # pragma: no cover - dependency is declared in pyproject
    zstandard = None

from mod_optimizer.analyzer import analyze_directory
from mod_optimizer import runtime_package
from mod_optimizer.runtime_package import RuntimePackageError, create_runtime_candidate


@unittest.skipIf(zstandard is None, "zstandard package is required")
class RuntimePackageTests(unittest.TestCase):
    def test_compresses_referenced_assets_and_rewrites_ini_but_preserves_source(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            textures = source / "Textures"
            textures.mkdir(parents=True)

            diffuse = b"texture-data-pattern-1234567890" * 32768
            mesh = b"vertex-buffer-pattern" * 8192
            unused = b"unused-asset-pattern" * 4096
            (textures / "Diffuse.dds").write_bytes(diffuse)
            (source / "Body.buf").write_bytes(mesh)
            (source / "Unused.dds").write_bytes(unused)
            ini_bytes = (
                "[ResourceDiffuse]\r\n"
                'filename = "Textures\\Diffuse.dds" ; keep comment\r\n'
                "[ResourceBody]\r\n"
                "type = Buffer\r\n"
                "filename = Body.buf\r\n"
            ).encode("utf-8")
            (source / "Mod.ini").write_bytes(ini_bytes)
            (source / "preview.jpg").write_bytes(b"not a payload")

            report = analyze_directory(source, hash_duplicates=False)
            output = base / "runtime_candidate"
            result = create_runtime_candidate(report, output, level=9)

            self.assertTrue((source / "Textures" / "Diffuse.dds").is_file())
            self.assertEqual((source / "Mod.ini").read_bytes(), ini_bytes)
            self.assertTrue((output / "Textures" / "Diffuse.dds.zst").is_file())
            self.assertTrue((output / "Body.buf.zst").is_file())
            self.assertEqual((output / "Unused.dds").read_bytes(), unused)
            self.assertTrue((output / "preview.jpg").is_file())

            rewritten_ini = (output / "Mod.ini").read_text(encoding="utf-8")
            self.assertIn('"Textures\\Diffuse.dds.zst" ; keep comment', rewritten_ini)
            self.assertIn("filename = Body.buf.zst", rewritten_ini)

            diffuse_frame = (output / "Textures" / "Diffuse.dds.zst").read_bytes()
            mesh_frame = (output / "Body.buf.zst").read_bytes()
            self.assertEqual(zstandard.frame_content_size(diffuse_frame), len(diffuse))
            self.assertEqual(zstandard.frame_content_size(mesh_frame), len(mesh))
            self.assertEqual(zstandard.ZstdDecompressor().decompress(diffuse_frame), diffuse)
            self.assertEqual(zstandard.ZstdDecompressor().decompress(mesh_frame), mesh)

            manifest = json.loads(
                (output / "runtime-manifest.json").read_text(encoding="utf-8")
            )
            self.assertTrue(manifest["requires_custom_runtime"])
            self.assertEqual(manifest["runtime_family"], "XXMI")
            self.assertEqual(manifest["runtime_source_version"], "v1.4.4")
            self.assertEqual(manifest["runtime_patch_version"], "xxmi-zstd-resource-loader-v1")
            self.assertEqual(manifest["runtime_architecture"], "x64")
            self.assertEqual(manifest["runtime_build_configuration"], "Release")
            self.assertEqual(manifest["intended_importers"], ["GIMI", "SRMI", "ZZMI"])
            self.assertEqual(manifest["importer_compatibility_verified"], [])
            self.assertFalse(manifest["installable_by_stock_xxmi"])
            self.assertFalse(manifest["installable_by_stock_3dmigoto"])
            self.assertEqual(manifest["compressed_files"], 2)
            self.assertEqual(manifest["unreferenced_payload_files_left_raw"], 1)
            self.assertTrue((output / "REQUIRES_CUSTOM_XXMI_RUNTIME.txt").is_file())
            self.assertTrue(Path(result["output"]).samefile(output))
            self.assertEqual(result["compressed_files"], 2)
            self.assertEqual(result["saved_bytes"], result["original_bytes"] - result["output_bytes"])
            # Runtime compression totals use only resources statically referenced by INI.
            self.assertEqual(manifest["compressed_input_bytes"], len(diffuse) + len(mesh))
            stored_referenced = (output / "Textures" / "Diffuse.dds.zst").stat().st_size + (output / "Body.buf.zst").stat().st_size
            self.assertEqual(manifest["static_ini_referenced_payload_stored_bytes"], stored_referenced)
            self.assertEqual(manifest["static_ini_referenced_payload_saved_bytes"], len(diffuse) + len(mesh) - stored_referenced)
            self.assertEqual(result["static_ini_referenced_payload_saved_percent"], manifest["static_ini_referenced_payload_saved_percent"])

    def test_keeps_assets_above_runtime_restore_limit_raw(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            source.mkdir()
            payload = b"large-buffer-test-pattern" * 256
            (source / "Mod.ini").write_text(
                "[Resource]\nfilename = Large.buf\n",
                encoding="utf-8",
            )
            (source / "Large.buf").write_bytes(payload)
            report = analyze_directory(source, hash_duplicates=False)
            output = base / "candidate"

            # Lower the limit in this test so the boundary is exercised without
            # creating a real 512 MiB test fixture.
            with patch.object(runtime_package, "MAX_RUNTIME_RESOURCE_BYTES", len(payload) - 1):
                result = create_runtime_candidate(report, output, level=5)

            self.assertTrue((output / "Large.buf").is_file())
            self.assertFalse((output / "Large.buf.zst").exists())
            self.assertIn("filename = Large.buf", (output / "Mod.ini").read_text(encoding="utf-8"))

            manifest = json.loads((output / "runtime-manifest.json").read_text(encoding="utf-8"))
            row = next(item for item in manifest["resources"] if item["source_path"] == "Large.buf")
            self.assertEqual(row["codec"], "raw_runtime_limit")
            self.assertEqual(manifest["runtime_max_resource_bytes"], len(payload) - 1)
            self.assertEqual(manifest["runtime_limit_fallback_files"], 1)
            self.assertEqual(manifest["static_ini_referenced_payload_saved_bytes"], 0)
            self.assertEqual(result["static_ini_referenced_payload_saved_percent"], 0.0)

    def test_rejects_stale_report(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            source.mkdir()
            (source / "Mod.ini").write_text(
                "[Resource]\nfilename = Body.buf\n",
                encoding="utf-8",
            )
            (source / "Body.buf").write_bytes(b"vertex-data" * 2000)
            report = analyze_directory(source, hash_duplicates=False)
            (source / "extra.buf").write_bytes(b"new file")

            with self.assertRaises(RuntimePackageError):
                create_runtime_candidate(report, base / "candidate", level=5)
            self.assertFalse((base / "candidate").exists())

    def test_rejects_output_inside_source(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            source.mkdir()
            (source / "Mod.ini").write_text(
                "[Resource]\nfilename = Body.buf\n",
                encoding="utf-8",
            )
            (source / "Body.buf").write_bytes(b"vertex-data" * 1000)
            report = analyze_directory(source, hash_duplicates=False)

            with self.assertRaises(ValueError):
                create_runtime_candidate(report, source / "candidate", level=5)


if __name__ == "__main__":
    unittest.main()
