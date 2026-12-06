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

    def test_overlay_contains_only_changed_ini_and_all_supported_payload_formats(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "source_mod"
            textures = source / "Textures"
            buffers = source / "Model" / "Buffers"
            textures.mkdir(parents=True)
            buffers.mkdir(parents=True)

            payloads = {
                "Textures/Albedo.DDS": b"dds-pattern-0123456789" * 12000,
                "Model/Buffers/Weights.BUF": b"buf-pattern-0123456789" * 12000,
                "Model/Buffers/Indices.IB": b"ib-pattern-0123456789" * 12000,
                "Model/Buffers/Vertices.VB": b"vb-pattern-0123456789" * 12000,
            }
            for relative, data in payloads.items():
                target = source / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)

            ini_bytes = (
                "[Texture]\nfilename = Textures\\Albedo.DDS\n"
                "[Weights]\nfilename = Model\\Buffers\\Weights.BUF\n"
                "[Indices]\nfilename = Model\\Buffers\\Indices.IB\n"
                "[Vertices]\nfilename = Model\\Buffers\\Vertices.VB\n"
            ).encode("utf-8")
            (source / "mod.ini").write_bytes(ini_bytes)
            (source / "notes.txt").write_text("leave this alone", encoding="utf-8")
            (source / "Unused.dds").write_bytes(b"unused-payload" * 1000)

            report = analyze_directory(source, hash_duplicates=False)
            output = base / "overlay"
            progress_updates = []
            result = create_runtime_candidate(
                report, output, level=5, overlay_only=True,
                progress_callback=lambda current, total, relative: progress_updates.append((current, total, relative)),
            )

            expected_overlay_files = {
                "mod.ini",
                "Textures/Albedo.DDS.zst",
                "Model/Buffers/Weights.BUF.zst",
                "Model/Buffers/Indices.IB.zst",
                "Model/Buffers/Vertices.VB.zst",
            }
            actual_overlay_files = {
                item.relative_to(output).as_posix()
                for item in output.rglob("*") if item.is_file()
            }
            self.assertEqual(actual_overlay_files, expected_overlay_files)
            self.assertFalse((output / "notes.txt").exists())
            self.assertFalse((output / "Unused.dds").exists())
            self.assertFalse((output / "runtime-manifest.json").exists())
            self.assertFalse((output / "REQUIRES_CUSTOM_XXMI_RUNTIME.txt").exists())

            rewritten = (output / "mod.ini").read_text(encoding="utf-8")
            self.assertIn("Textures\\Albedo.DDS.zst", rewritten)
            self.assertIn("Model\\Buffers\\Weights.BUF.zst", rewritten)
            self.assertIn("Model\\Buffers\\Indices.IB.zst", rewritten)
            self.assertIn("Model\\Buffers\\Vertices.VB.zst", rewritten)

            for relative, original in payloads.items():
                compressed = output / f"{relative}.zst"
                self.assertEqual(zstandard.ZstdDecompressor().decompress(compressed.read_bytes()), original)
                self.assertEqual((source / relative).read_bytes(), original)

            manifest = result["manifest"]
            self.assertTrue(manifest["overlay_only"])
            self.assertEqual(manifest["package_mode"], "delta_overlay")
            self.assertEqual(set(manifest["source_files_to_remove"]), set(payloads))
            self.assertEqual(
                {row["format"] for row in manifest["resources"]},
                {".dds", ".buf", ".ib", ".vb"},
            )
            self.assertEqual(
                manifest["payload_format_counts"],
                {".buf": 1, ".dds": 2, ".ib": 1, ".vb": 1},
            )
            self.assertTrue(progress_updates)
            self.assertEqual(progress_updates[-1][0], progress_updates[-1][1])
            self.assertEqual((source / "mod.ini").read_bytes(), ini_bytes)
            self.assertTrue((source / "notes.txt").is_file())
            self.assertTrue((source / "Unused.dds").is_file())
            self.assertEqual(result["output_bytes"], sum(
                (output / relative).stat().st_size for relative in expected_overlay_files
            ))

    def test_overlay_manifest_lists_unchanged_referenced_png_for_install_preflight(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            textures = source / "textures"
            textures.mkdir(parents=True)
            (textures / "Face.png").write_bytes(b"png-support-file")
            payload = b"mesh-data-pattern-0123456789" * 12000
            (source / "Mesh.buf").write_bytes(payload)
            (source / "Mod.ini").write_text(
                "[Texture]\\nfilename = textures/Face.png\\n"
                "[Mesh]\\nfilename = Mesh.buf\\n",
                encoding="utf-8",
            )

            report = analyze_directory(source, hash_duplicates=False)
            output = base / "overlay"
            result = create_runtime_candidate(report, output, level=5, overlay_only=True)

            self.assertTrue((output / "Mesh.buf.zst").is_file())
            self.assertFalse((output / "textures" / "Face.png").exists())
            self.assertEqual(
                result["manifest"]["required_existing_files"],
                ["textures/Face.png"],
            )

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
