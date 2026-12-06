from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from mod_optimizer.analyzer import analyze_directory, read_dds_info
from mod_optimizer.cleanup import create_clean_copy
from mod_optimizer.ini_parser import parse_ini_filenames


class AnalyzerTests(unittest.TestCase):
    def test_ini_references_windows_paths_case_insensitively(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Textures").mkdir()
            (root / "Textures" / "Skin.DDS").write_bytes(b"texture")
            ini = root / "mod.ini"
            ini.write_text(
                "[ResourceSkin]\nfilename = textures\\skin.dds ; comment\n",
                encoding="utf-8",
            )

            refs, diagnostics = parse_ini_filenames(ini, root)
            self.assertEqual(refs, {"Textures/Skin.DDS"})
            self.assertEqual(diagnostics, [])

    def test_analyzer_marks_unreferenced_and_exact_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "mod.ini").write_text(
                "[ResourceA]\nfilename = used.dds\n"
                "[ResourceMesh]\nfilename = mesh.buf\n",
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
            struct.pack_into("<I", header, 4, 124)
            struct.pack_into("<I", header, 12, 2048)
            struct.pack_into("<I", header, 16, 1024)
            struct.pack_into("<I", header, 28, 12)
            struct.pack_into("<I", header, 80, 0x4)
            header[84:88] = b"DX10"
            struct.pack_into("<I", header, 128, 98)
            path.write_bytes(header)

            info = read_dds_info(path)
            self.assertIsNotNone(info)
            self.assertEqual(info["width"], 1024)
            self.assertEqual(info["height"], 2048)
            self.assertEqual(info["mip_count"], 12)
            self.assertEqual(info["format"], "BC7_UNORM")

    def test_clean_copy_excludes_only_selected_candidate_and_preserves_source(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            source.mkdir()
            (source / "mod.ini").write_text(
                "[ResourceUsed]\nfilename = used.dds\n",
                encoding="utf-8",
            )
            (source / "used.dds").write_bytes(b"used")
            (source / "unused.dds").write_bytes(b"candidate")

            report = analyze_directory(source)
            result = create_clean_copy(report, base / "cleaned", {"unused.dds"})

            self.assertTrue((source / "unused.dds").is_file())
            result_path = Path(result.output)
            self.assertTrue(result_path.is_dir())
            self.assertTrue((result_path / "mod.ini").is_file())
            self.assertTrue((result_path / "used.dds").is_file())
            self.assertFalse((result_path / "unused.dds").exists())
            self.assertEqual(result.removed_bytes, len(b"candidate"))
            self.assertEqual(
                result.copied_bytes,
                len(b"used") + (source / "mod.ini").stat().st_size,
            )

    def test_clean_copy_rejects_referenced_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            source.mkdir()
            (source / "mod.ini").write_text(
                "[ResourceUsed]\nfilename = used.dds\n",
                encoding="utf-8",
            )
            (source / "used.dds").write_bytes(b"used")
            report = analyze_directory(source)

            with self.assertRaises(ValueError):
                create_clean_copy(report, base / "cleaned", {"used.dds"})

    def test_clean_copy_rejects_output_inside_source(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "sample_mod"
            source.mkdir()
            (source / "mod.ini").write_text(
                "[ResourceA]\nfilename = used.dds\n",
                encoding="utf-8",
            )
            (source / "used.dds").write_bytes(b"used")
            (source / "unused.dds").write_bytes(b"candidate")
            report = analyze_directory(source)

            with self.assertRaises(ValueError):
                create_clean_copy(report, source / "cleaned", {"unused.dds"})

    def test_clean_copy_rejects_stale_ini_analysis(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "sample_mod"
            source.mkdir()
            ini = source / "mod.ini"
            ini.write_text(
                "[ResourceA]\nfilename = used.dds\n",
                encoding="utf-8",
            )
            (source / "used.dds").write_bytes(b"used")
            (source / "unused.dds").write_bytes(b"candidate")
            report = analyze_directory(source)

            ini.write_text(
                "[ResourceA]\nfilename = used.dds\n"
                "[ResourceB]\nfilename = unused.dds\n",
                encoding="utf-8",
            )

            with self.assertRaises(ValueError):
                create_clean_copy(report, base / "cleaned", {"unused.dds"})


if __name__ == "__main__":
    unittest.main()
