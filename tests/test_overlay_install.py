from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mod_optimizer.overlay_install import OverlayInstallError, install_runtime_overlay


class RuntimeOverlayInstallTests(unittest.TestCase):
    def _fixture(self, base: Path, *, include_required_texture: bool = True) -> tuple[Path, Path, Path, Path]:
        layout_root = base / "source-layout"
        source_mod = layout_root / "Characters" / "Aino"
        source_mod.mkdir(parents=True)

        target_root = base / "game" / "Mods"
        target_mod = target_root / "Characters" / "Aino"
        (target_mod / "textures").mkdir(parents=True)
        (target_mod / "buffers").mkdir(parents=True)
        original_ini = b"[Resource]\nfilename = buffers\\Mesh.buf\n"
        (target_mod / "Aino.ini").write_bytes(original_ini)
        if include_required_texture:
            (target_mod / "textures" / "Head.png").write_bytes(b"original-png")
        (target_mod / "buffers" / "RawFallback.buf").write_bytes(b"original-raw-buffer")

        batch_root = base / "batch"
        overlay_mod = batch_root / "Mods" / "Characters" / "Aino"
        (overlay_mod / "buffers").mkdir(parents=True)
        (overlay_mod / "Aino.ini").write_bytes(
            b"[Resource]\nfilename = buffers\\Mesh.buf.zst\n"
        )
        (overlay_mod / "buffers" / "Mesh.buf.zst").write_bytes(b"zstd-frame-for-test")

        manifest_path = batch_root / "manifests" / "001_Aino.runtime-manifest.json"
        manifest_path.parent.mkdir(parents=True)
        manifest_path.write_text(
            json.dumps({
                "package_mode": "delta_overlay",
                "overlay_only": True,
                "overlay_files": ["Aino.ini", "buffers/Mesh.buf.zst"],
                "required_existing_files": [
                    "textures/Head.png",
                    "buffers/RawFallback.buf",
                ],
            }),
            encoding="utf-8",
        )
        (batch_root / "batch-report.json").write_text(
            json.dumps({
                "action": "runtime",
                "layout_root": str(layout_root),
                "mods": [{
                    "name": "Aino",
                    "source": str(source_mod),
                    "status": "success",
                    "output": str(overlay_mod),
                    "manifest": str(manifest_path),
                }],
            }),
            encoding="utf-8",
        )
        return batch_root, target_root, target_mod, Path(str(target_mod / "Aino.ini"))

    def test_installs_only_overlay_and_keeps_unchanged_assets(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            batch_root, target_root, target_mod, ini_path = self._fixture(base)
            original_ini = ini_path.read_bytes()
            original_png = (target_mod / "textures" / "Head.png").read_bytes()
            original_raw = (target_mod / "buffers" / "RawFallback.buf").read_bytes()

            result = install_runtime_overlay(batch_root, target_root)

            self.assertEqual(result["installed_count"], 2)
            self.assertTrue((target_mod / "buffers" / "Mesh.buf.zst").is_file())
            self.assertEqual(
                ini_path.read_bytes(),
                b"[Resource]\nfilename = buffers\\Mesh.buf.zst\n",
            )
            self.assertEqual((target_mod / "textures" / "Head.png").read_bytes(), original_png)
            self.assertEqual((target_mod / "buffers" / "RawFallback.buf").read_bytes(), original_raw)

            backup_ini = Path(result["backup_directory"]) / "Characters" / "Aino" / "Aino.ini"
            self.assertTrue(backup_ini.is_file())
            self.assertEqual(backup_ini.read_bytes(), original_ini)
            self.assertTrue(Path(result["deployment_report"]).is_file())
            self.assertEqual(result["required_existing_files_checked"], 2)

    def test_missing_referenced_passthrough_file_aborts_before_any_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            batch_root, target_root, target_mod, ini_path = self._fixture(
                base, include_required_texture=False
            )
            original_ini = ini_path.read_bytes()

            with self.assertRaisesRegex(OverlayInstallError, "누락"):
                install_runtime_overlay(batch_root, target_root)

            self.assertEqual(ini_path.read_bytes(), original_ini)
            self.assertFalse((target_mod / "buffers" / "Mesh.buf.zst").exists())
            self.assertFalse(any(batch_root.glob("deployment-backup_*")))

    def test_rejects_traversal_in_overlay_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            batch_root, target_root, _target_mod, ini_path = self._fixture(base)
            manifest_path = batch_root / "manifests" / "001_Aino.runtime-manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["overlay_files"].append("../outside.ini")
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            original_ini = ini_path.read_bytes()

            with self.assertRaisesRegex(OverlayInstallError, "안전하지 않은 상대 경로"):
                install_runtime_overlay(batch_root, target_root)

            self.assertEqual(ini_path.read_bytes(), original_ini)


if __name__ == "__main__":
    unittest.main()
