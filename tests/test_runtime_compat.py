from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.verify_xxmi_runtime import RuntimeCompatibilityError, verify_candidate_runtime


class RuntimeVerificationTests(unittest.TestCase):
    def _fixture(self, base: Path) -> tuple[Path, Path]:
        candidate = base / "candidate"
        runtime = base / "runtime"
        candidate.mkdir()
        runtime.mkdir()
        dll_bytes = b"test-dll-build"
        (runtime / "d3d11.dll").write_bytes(dll_bytes)
        digest = hashlib.sha256(dll_bytes).hexdigest()
        common = {
            "runtime_family": "XXMI",
            "runtime_source_repository": "https://github.com/SpectrumQT/XXMI-Libs-Package",
            "runtime_source_commit": "78849a075731366c6e302353adff16bfcf23cf74",
            "runtime_patch_version": "xxmi-zstd-resource-loader-v1",
            "runtime_architecture": "x64",
            "runtime_build_configuration": "Release",
        }
        (candidate / "runtime-manifest.json").write_text(
            json.dumps({**common, "requires_custom_runtime": True}), encoding="utf-8"
        )
        (runtime / "runtime-build-manifest.json").write_text(
            json.dumps({**common, "dll_filename": "d3d11.dll", "dll_sha256": digest}),
            encoding="utf-8",
        )
        return candidate, runtime

    def test_matching_runtime_and_hash_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            candidate, runtime = self._fixture(Path(temp))
            self.assertTrue(verify_candidate_runtime(candidate, runtime)["compatible"])

    def test_unknown_or_mismatched_revision_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            candidate, runtime = self._fixture(Path(temp))
            path = runtime / "runtime-build-manifest.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data["runtime_source_commit"] = "unknown-revision"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(RuntimeCompatibilityError):
                verify_candidate_runtime(candidate, runtime)

    def test_modified_dll_is_rejected_by_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            candidate, runtime = self._fixture(Path(temp))
            (runtime / "d3d11.dll").write_bytes(b"modified-dll")
            with self.assertRaises(RuntimeCompatibilityError):
                verify_candidate_runtime(candidate, runtime)


if __name__ == "__main__":
    unittest.main()
