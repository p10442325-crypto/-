from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import zstandard
except ImportError:  # pragma: no cover
    zstandard = None

from mod_optimizer import runtime_package
from mod_optimizer.analyzer import analyze_directory
from mod_optimizer.runtime_package import RuntimePackageError, create_runtime_candidate


@unittest.skipIf(zstandard is None, "zstandard package is required")
class RuntimePackageTests(unittest.TestCase):
    def test_compresses_referenced_assets_and_emits_only_changed_files(self):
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

            report = analyze_directory(source)
            output = base / "overlay"
            result = create_runtime_candidate(report, output, level=9)

            self.assertEqual((source / "Mod.ini").read_bytes(), ini_bytes)
            self.assertTrue((source / "Textures" / "Diffuse.dds").is_file())
            self.assertTrue((output / "Textures" / "Diffuse.dds.zst").is_file())
            self.assertTrue((output / "Body.buf.zst").is_file())
            self.assertFalse((output / "Unused.dds").exists())
            self.assertFalse((output / "preview.jpg").exists())

            rewritten_ini = (output / "Mod.ini").read_text(encoding="utf-8")
            self.assertIn('"Textures\\Diffuse.dds.zst" ; keep comment', rewritten_ini)
            self.assertIn("filename = Body.buf.zst", rewritten_ini)

            diffuse_frame = (output / "Textures" / "Diffuse.dds.zst").read_bytes()
            mesh_frame = (output / "Body.buf.zst").read_bytes()
            self.assertEqual(zstandard.ZstdDecompressor().decompress(diffuse_frame), diffuse)
            self.assertEqual(zstandard.ZstdDecompressor().decompress(mesh_frame), mesh)

            manifest = result["manifest"]
            self.assertEqual(manifest["package_mode"], "delta_overlay")
            self.assertTrue(manifest["requires_custom_runtime"])
            self.assertEqual(manifest["runtime_family"], "XXMI")
            self.assertEqual(manifest["runtime_source_version"], "v1.4.4")
            self.assertEqual(manifest["runtime_patch_version"], "xxmi-zstd-resource-loader-v1")
            self.assertEqual(manifest["intended_importers"], ["GIMI", "SRMI", "ZZMI"])
            self.assertFalse(manifest["installable_by_stock_xxmi"])
            self.assertFalse(manifest["installable_by_stock_3dmigoto"])
            self.assertEqual(manifest["compressed_files"], 2)
            self.assertEqual(manifest["unreferenced_payload_files_left_raw"], 1)
            self.assertEqual(manifest["compressed_input_bytes"], len(diffuse) + len(mesh))

            stored = (
                (output / "Textures" / "Diffuse.dds.zst").stat().st_size
                + (output / "Body.buf.zst").stat().st_size
            )
            self.assertEqual(manifest["static_ini_referenced_payload_stored_bytes"], stored)
            self.assertEqual(
                result["saved_bytes"],
                len(diffuse) + len(mesh) - stored,
            )
            expected = {
                "Mod.ini",
                "Textures/Diffuse.dds.zst",
                "Body.buf.zst",
            }
            actual = {
                item.relative_to(output).as_posix()
                for item in output.rglob("*") if item.is_file()
            }
            self.assertEqual(actual, expected)
            self.assertEqual(result["output_bytes"], sum((output / path).stat().st_size for path in expected))
            self.assertEqual((source / "Unused.dds").read_bytes(), unused)

    def test_nested_ini_root_relative_reference_always_emits_dds_zst(self):
        import random

        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            textures = source / "Textures"
            options = source / "Options"
            textures.mkdir(parents=True)
            options.mkdir(parents=True)

            # High-entropy DDS-like data intentionally does not shrink with Zstandard.
            dds_payload = random.Random(12345).randbytes(1024 * 1024)
            dds_path = textures / "Albedo.DDS"
            dds_path.write_bytes(dds_payload)
            ini_path = options / "Mod.ini"
            ini_path.write_text(
                "[Texture]\\nfilename = Textures/Albedo.DDS\\n",
                encoding="utf-8",
            )

            report = analyze_directory(source)
            records = {item.path: item for item in report.files}
            self.assertEqual(
                records["Textures/Albedo.DDS"].reference_status,
                "referenced",
            )

            output = base / "overlay"
            result = create_runtime_candidate(report, output, level=5)
            compressed = output / "Textures" / "Albedo.DDS.zst"
            self.assertTrue(compressed.is_file())
            self.assertGreater(compressed.stat().st_size, len(dds_payload))
            self.assertIn(
                "filename = Textures/Albedo.DDS.zst",
                (output / "Options" / "Mod.ini").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                zstandard.ZstdDecompressor().decompress(compressed.read_bytes()),
                dds_payload,
            )
            self.assertIn(
                "Textures/Albedo.DDS",
                result["manifest"]["source_files_to_remove"],
            )

    def test_restore_and_hash_keeps_file_handle_ownership_with_caller(self):
        with tempfile.TemporaryDirectory() as temp:
            compressed_path = Path(temp) / "resource.buf.zst"
            payload = b"resource-payload-" * 4096
            compressed_path.write_bytes(zstandard.ZstdCompressor().compress(payload))

            observed_options = {}

            class TrackingDecompressor:
                def stream_reader(self, source, **kwargs):
                    observed_options.update(kwargs)
                    return zstandard.ZstdDecompressor().stream_reader(source, **kwargs)

            class ZstandardShim:
                @staticmethod
                def ZstdDecompressor():
                    return TrackingDecompressor()

            restored_size, restored_hash = runtime_package._restore_and_hash(
                compressed_path,
                ZstandardShim,
            )

            self.assertEqual(restored_size, len(payload))
            self.assertEqual(
                restored_hash,
                runtime_package.hashlib.sha256(payload).hexdigest(),
            )
            self.assertIs(observed_options.get("closefd"), False)

    def test_supports_dds_buf_ib_and_vb_in_original_relative_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "source_mod"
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

            updates = []
            result = create_runtime_candidate(
                analyze_directory(source),
                base / "overlay",
                level=5,
                progress_callback=lambda current, total, relative: updates.append((current, total, relative)),
            )
            output = Path(result["output"])

            expected = {
                "mod.ini",
                "Textures/Albedo.DDS.zst",
                "Model/Buffers/Weights.BUF.zst",
                "Model/Buffers/Indices.IB.zst",
                "Model/Buffers/Vertices.VB.zst",
            }
            actual = {item.relative_to(output).as_posix() for item in output.rglob("*") if item.is_file()}
            self.assertEqual(actual, expected)
            self.assertEqual((source / "mod.ini").read_bytes(), ini_bytes)
            self.assertTrue((source / "notes.txt").is_file())
            self.assertTrue((source / "Unused.dds").is_file())

            for relative, original in payloads.items():
                compressed = output / f"{relative}.zst"
                self.assertEqual(zstandard.ZstdDecompressor().decompress(compressed.read_bytes()), original)

            manifest = result["manifest"]
            self.assertEqual(set(manifest["source_files_to_remove"]), set(payloads))
            self.assertEqual(
                {row["format"] for row in manifest["resources"]},
                {".dds", ".buf", ".ib", ".vb"},
            )
            self.assertTrue(updates)
            self.assertEqual(updates[-1][0], updates[-1][1])

    def test_records_unchanged_png_as_required_existing_file(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            (source / "textures").mkdir(parents=True)
            (source / "textures" / "Face.png").write_bytes(b"png-support-file")
            (source / "Mesh.buf").write_bytes(b"mesh-data-pattern-0123456789" * 12000)
            (source / "Mod.ini").write_text(
                "[Texture]\nfilename = textures/Face.png\n"
                "[Mesh]\nfilename = Mesh.buf\n",
                encoding="utf-8",
            )

            result = create_runtime_candidate(
                analyze_directory(source),
                base / "overlay",
                level=5,
            )

            self.assertTrue((base / "overlay" / "Mesh.buf.zst").is_file())
            self.assertFalse((base / "overlay" / "textures" / "Face.png").exists())
            self.assertEqual(result["manifest"]["required_existing_files"], ["textures/Face.png"])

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
            output = base / "overlay"

            with patch.object(runtime_package, "MAX_RUNTIME_RESOURCE_BYTES", len(payload) - 1):
                result = create_runtime_candidate(analyze_directory(source), output, level=5)

            self.assertTrue((source / "Large.buf").is_file())
            self.assertFalse((output / "Large.buf").exists())
            self.assertFalse((output / "Large.buf.zst").exists())
            self.assertFalse((output / "Mod.ini").exists())

            manifest = result["manifest"]
            row = next(item for item in manifest["resources"] if item["source_path"] == "Large.buf")
            self.assertEqual(row["codec"], "raw_runtime_limit")
            self.assertEqual(manifest["runtime_max_resource_bytes"], len(payload) - 1)
            self.assertEqual(manifest["runtime_limit_fallback_files"], 1)
            self.assertEqual(manifest["static_ini_referenced_payload_saved_bytes"], 0)
            self.assertEqual(manifest["required_existing_files"], ["Large.buf"])
            self.assertEqual(result["static_ini_referenced_payload_saved_percent"], 0.0)

    def test_rejects_stale_report(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            source.mkdir()
            (source / "Mod.ini").write_text("[Resource]\nfilename = Body.buf\n", encoding="utf-8")
            (source / "Body.buf").write_bytes(b"vertex-data" * 2000)
            report = analyze_directory(source)
            (source / "extra.buf").write_bytes(b"new file")

            with self.assertRaises(RuntimePackageError):
                create_runtime_candidate(report, base / "overlay", level=5)
            self.assertFalse((base / "overlay").exists())

    def test_rejects_output_inside_source(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "sample_mod"
            source.mkdir()
            (source / "Mod.ini").write_text("[Resource]\nfilename = Body.buf\n", encoding="utf-8")
            (source / "Body.buf").write_bytes(b"vertex-data" * 1000)
            report = analyze_directory(source)

            with self.assertRaises(ValueError):
                create_runtime_candidate(report, source / "overlay", level=5)


if __name__ == "__main__":
    unittest.main()
