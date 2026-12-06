from __future__ import annotations

import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path

from scripts.inspect_xxmi_runtime import RuntimeInspectionError, inspect_runtime_dll


def make_pe_dll(path: Path, payload: bytes = b"runtime-dll") -> Path:
    header = bytearray(70)
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 0x3C, 64)
    header[64:68] = b"PE\0\0"
    struct.pack_into("<H", header, 68, 0x8664)
    path.write_bytes(bytes(header) + payload)
    return path


class RuntimeInspectorTests(unittest.TestCase):
    def test_reports_sha256_and_pe_architecture(self):
        with tempfile.TemporaryDirectory() as temp:
            dll = make_pe_dll(Path(temp) / "d3d11.dll")
            result = inspect_runtime_dll(dll)
            expected = hashlib.sha256(dll.read_bytes()).hexdigest()
            self.assertEqual(result["dll_sha256"], expected)
            self.assertEqual(result["architecture"], "x64")
            self.assertTrue(result["pe_header_valid"])

    def test_baseline_detects_unchanged_and_changed_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dll = make_pe_dll(root / "d3d11.dll")
            baseline = root / "known-good.json"
            inspect_runtime_dll(dll, save_baseline_path=baseline)
            self.assertEqual(inspect_runtime_dll(dll, baseline_path=baseline)["baseline_status"], "unchanged")
            dll.write_bytes(dll.read_bytes() + b"-updated")
            self.assertEqual(inspect_runtime_dll(dll, baseline_path=baseline)["baseline_status"], "changed")

    def test_manifest_hash_mismatch_fails_and_does_not_save_baseline(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dll = make_pe_dll(root / "d3d11.dll")
            manifest = root / "runtime-build-manifest.json"
            manifest.write_text(
                json.dumps({"dll_filename": "d3d11.dll", "dll_sha256": "0" * 64}),
                encoding="utf-8",
            )
            baseline = root / "known-good.json"
            with self.assertRaises(RuntimeInspectionError):
                inspect_runtime_dll(dll, manifest_path=manifest, save_baseline_path=baseline)
            self.assertFalse(baseline.exists())

    def test_manifest_filename_match_is_case_insensitive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dll = make_pe_dll(root / "D3D11.DLL")
            manifest = root / "runtime-build-manifest.json"
            manifest.write_text(
                json.dumps({
                    "dll_filename": "d3d11.dll",
                    "dll_sha256": hashlib.sha256(dll.read_bytes()).hexdigest(),
                }),
                encoding="utf-8",
            )
            self.assertTrue(inspect_runtime_dll(dll, manifest_path=manifest)["manifest_check"]["matched"])

    def test_manifest_match_is_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dll = make_pe_dll(root / "d3d11.dll")
            manifest = root / "runtime-build-manifest.json"
            manifest.write_text(
                json.dumps({
                    "dll_filename": "d3d11.dll",
                    "dll_sha256": hashlib.sha256(dll.read_bytes()).hexdigest(),
                }),
                encoding="utf-8",
            )
            self.assertTrue(inspect_runtime_dll(dll, manifest_path=manifest)["manifest_check"]["matched"])

    def test_baseline_parent_directory_is_created(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dll = make_pe_dll(root / "d3d11.dll")
            baseline = root / "snapshots" / "nested" / "known-good.json"
            result = inspect_runtime_dll(dll, save_baseline_path=baseline)
            self.assertTrue(baseline.is_file())
            self.assertEqual(result["saved_baseline"], str(baseline.resolve()))

    def test_baseline_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dll = make_pe_dll(root / "d3d11.dll")
            baseline = root / "known-good.json"
            baseline.write_text("keep me", encoding="utf-8")
            with self.assertRaises(RuntimeInspectionError):
                inspect_runtime_dll(dll, save_baseline_path=baseline)
            self.assertEqual(baseline.read_text(encoding="utf-8"), "keep me")

    def test_invalid_baseline_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dll = make_pe_dll(root / "d3d11.dll")
            baseline = root / "known-good.json"
            baseline.write_text("{}", encoding="utf-8")
            with self.assertRaises(RuntimeInspectionError):
                inspect_runtime_dll(dll, baseline_path=baseline)


if __name__ == "__main__":
    unittest.main()
