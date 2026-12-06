from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import zstandard
except ImportError:  # pragma: no cover - dependency is declared in pyproject
    zstandard = None

from mod_optimizer.analyzer import analyze_directory
from mod_optimizer import runtime_package, zstd_preview
from mod_optimizer.runtime_package import create_runtime_candidate
from mod_optimizer.zstd_preview import create_zstd_preview


@unittest.skipIf(zstandard is None, "zstandard package is required")
class ComparableSavingsMetricsTests(unittest.TestCase):
    def test_preview_and_runtime_candidate_match_on_static_ini_payloads(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "shared_xxmi_mod"
            source.mkdir()

            diffuse = (b"diffuse-texture-repeated-pattern-0123456789" * 32768)
            vertex = (b"vertex-buffer-repeated-pattern-abcdefghij" * 16384)
            index = (b"index-buffer-repeated-pattern-ABCDEFGHIJ" * 8192)
            unused = (b"unreferenced-payload-pattern-UVWXYZ" * 4096)
            oversized = (b"oversized-runtime-resource-pattern-1234567890" * 512)

            (source / "Diffuse.dds").write_bytes(diffuse)
            (source / "Body.buf").write_bytes(vertex)
            (source / "Body.ib").write_bytes(index)
            (source / "Unused.vb").write_bytes(unused)
            (source / "Oversized.vb").write_bytes(oversized)
            (source / "Mod.ini").write_text(
                "[TextureDiffuse]\n"
                "filename = Diffuse.dds\n"
                "[ResourceBody]\n"
                "type = Buffer\n"
                "filename = Body.buf\n"
                "[ResourceIndex]\n"
                "type = Buffer\n"
                "filename = Body.ib\n"
                "[ResourceOversized]\n"
                "filename = Oversized.vb\n",
                encoding="utf-8",
            )

            report = analyze_directory(source, hash_duplicates=False)
            with patch.object(runtime_package, "MAX_RUNTIME_RESOURCE_BYTES", 4096), patch.object(zstd_preview, "MAX_RUNTIME_RESOURCE_BYTES", 4096):
                preview = create_zstd_preview(report, base / "preview", level=9)
                runtime = create_runtime_candidate(report, base / "runtime", level=9)

            self.assertEqual(
                preview["static_ini_referenced_asset_input_bytes"],
                runtime["compressed_input_bytes"],
            )
            self.assertEqual(
                preview["static_ini_referenced_asset_stored_bytes"],
                runtime["static_ini_referenced_payload_stored_bytes"],
            )
            self.assertEqual(
                preview["static_ini_referenced_asset_saved_bytes"],
                runtime["static_ini_referenced_payload_saved_bytes"],
            )
            self.assertEqual(
                preview["static_ini_referenced_asset_saved_percent"],
                runtime["static_ini_referenced_payload_saved_percent"],
            )

            # The preview also compresses unreferenced payloads by design,
            # whereas the runtime candidate deliberately keeps them raw.
            self.assertGreater(
                preview["asset_input_bytes"],
                preview["static_ini_referenced_asset_input_bytes"],
            )
            self.assertEqual(runtime["unreferenced_payload_files_left_raw"], 1)
            self.assertEqual(preview["static_ini_referenced_runtime_limit_fallback_files"], 4)
            self.assertEqual(runtime["runtime_limit_fallback_files"], 4)
            self.assertTrue((base / "preview" / "assets" / "Oversized.vb").is_file())
            self.assertFalse((base / "preview" / "assets" / "Oversized.vb.zst").exists())
            self.assertTrue((base / "runtime" / "Oversized.vb").is_file())
            self.assertFalse((base / "runtime" / "Oversized.vb.zst").exists())


if __name__ == "__main__":
    unittest.main()
