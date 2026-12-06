from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from mod_optimizer.analyzer import analyze_directory, read_dds_info
from mod_optimizer.ini_parser import parse_ini_filenames


class AnalyzerTests(unittest.TestCase):
    def test_ini_references_windows_paths_case_insensitively(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Textures").mkdir()
            (root / "Textures" / "Skin.DDS").write_bytes(b"texture")
            ini = root / "mod.ini"
            ini.write_text(
                "[ResourceSkin]\\nfilename = textures\\\\skin.dds ; comment\\n",
                encoding="utf-8",
            )

            refs, diagnostics = parse_ini_filenames(ini, root)
            self.assertEqual(refs, {"Textures/Skin.DDS"})
            self.assertEqual(diagnostics, [])

    def test_analyzer_marks_unreferenced_and_exact_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "mod.ini").write_text(
                "[ResourceA]\\nfilename = used.dds\\n"
                "[ResourceMesh]\\nfilename = mesh.buf\\n",
                encoding="utf-8",
            )
            (root / "used.dds").write_bytes(b"used texture")
            (root / "unused.dds").write_bytes(b"unreferenced texture")
            (root / "mesh.buf").write_bytes(b"same bytes")
            (root / "mesh-copy.buf").write_bytes(b"same bytes")

            report = analyze_directory(root)
            by_name = {Path(item.path).name: item for item in report.files}

            self.assertEqual(by_name["used.dds"].reference_status, "referenced")
            self.assertEqual(by_name["mesh.buf"].reference_status, "referenced")
            self.assertEqual(by_name["unused.dds"].reference_status, "unreferenced")
            self.assertEqual(by_name["mesh.buf"].duplicate_count, 2)
            self.assertEqual(by_name["mesh-copy.buf"].duplicate_count, 2)
            self.assertEqual(report.unreferenced_candidate_count, 2)

    def test_dds_dx10_header_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sample.dds"
            header = bytearray(148)
            header[0:4] = b"DDS "
            struct.pack_into("<I", header, 4, 124)       # DDS_HEADER size
            struct.pack_into("<I", header, 12, 2048)    # height
            struct.pack_into("<I", header, 16, 1024)    # width
            struct.pack_into("<I", header, 28, 12)      # mip count
            struct.pack_into("<I", header, 80, 0x4)     # FOURCC flag
            header[84:88] = b"DX10"
            struct.pack_into("<I", header, 128, 98)    # BC7_UNORM
            path.write_bytes(header)

            info = read_dds_info(path)
            self.assertIsNotNone(info)
            self.assertEqual(info["width"], 1024)
            self.assertEqual(info["height"], 2048)
            self.assertEqual(info["mip_count"], 12)
            self.assertEqual(info["format"], "BC7_UNORM")


if __name__ == "__main__":
    unittest.main()
