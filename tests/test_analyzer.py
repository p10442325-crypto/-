from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from mod_optimizer.analyzer import analyze_directory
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

    def test_analyzer_marks_static_references_and_unreferenced_payloads(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "mod.ini").write_text(
                "[Texture]\nfilename = used.dds\n"
                "[Mesh]\nfilename = mesh.buf\n",
                encoding="utf-8",
            )
            (root / "used.dds").write_bytes(b"used texture")
            (root / "unused.dds").write_bytes(b"unused texture")
            (root / "mesh.buf").write_bytes(b"mesh data")
            (root / "readme.txt").write_text("metadata", encoding="utf-8")

            report = analyze_directory(root)
            by_name = {Path(item.path).name: item for item in report.files}

            self.assertEqual(by_name["used.dds"].reference_status, "referenced")
            self.assertEqual(by_name["mesh.buf"].reference_status, "referenced")
            self.assertEqual(by_name["unused.dds"].reference_status, "unreferenced")
            self.assertEqual(by_name["readme.txt"].reference_status, "unknown")
            self.assertEqual(report.ini_count, 1)
            self.assertEqual(report.referenced_file_count, 2)
            self.assertEqual(report.unreferenced_candidate_count, 1)

    def test_analyzer_reports_unresolved_static_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "mod.ini").write_text(
                "[Resource]\nfilename = missing.dds\n",
                encoding="utf-8",
            )
            report = analyze_directory(root)
            self.assertTrue(any("경로를 모드 폴더 안의 파일로 해석하지 못함" in item for item in report.diagnostics))


if __name__ == "__main__":
    unittest.main()
