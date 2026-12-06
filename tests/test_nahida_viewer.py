from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mod_optimizer.nahida_viewer import (
    NahidaViewerError,
    find_nahida_desktop_executable,
    launch_model_viewer,
)


class NahidaViewerTests(unittest.TestCase):
    def test_finds_standard_per_user_installation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            local_app_data = Path(temp) / "Local"
            executable = (
                local_app_data / "Programs" / "Nahida Desktop" / "nahida-desktop.exe"
            )
            executable.parent.mkdir(parents=True)
            executable.write_bytes(b"test exe")

            with (
                patch.dict(os.environ, {"LOCALAPPDATA": str(local_app_data)}),
                patch("mod_optimizer.nahida_viewer.shutil.which", return_value=None),
            ):
                self.assertEqual(find_nahida_desktop_executable(), executable.resolve())

    def test_refuses_ini_that_references_zstd_resource(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            mod = Path(temp) / "Mod"
            mod.mkdir()
            (mod / "Mod.ini").write_text(
                "[Resource]\nfilename = Mesh.buf.zst\n",
                encoding="utf-8",
            )
            (mod / "Mesh.buf.zst").write_bytes(b"zstd")
            executable = Path(temp) / "nahida-desktop.exe"
            executable.write_bytes(b"test exe")

            with patch("mod_optimizer.nahida_viewer.sys.platform", "win32"):
                with self.assertRaisesRegex(NahidaViewerError, r"\.zst"):
                    launch_model_viewer(mod, executable=executable)

    def test_launches_nahida_with_the_selected_mod_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            mod = Path(temp) / "Mods" / "ModA"
            mod.mkdir(parents=True)
            (mod / "Mod.ini").write_text(
                "[Resource]\nfilename = Mesh.buf\n",
                encoding="utf-8",
            )
            (mod / "Mesh.buf").write_bytes(b"mesh")
            executable = Path(temp) / "nahida-desktop.exe"
            executable.write_bytes(b"test exe")

            with (
                patch("mod_optimizer.nahida_viewer.sys.platform", "win32"),
                patch("mod_optimizer.nahida_viewer.subprocess.Popen") as popen,
            ):
                process = launch_model_viewer(mod, executable=executable)

            self.assertIs(process, popen.return_value)
            popen.assert_called_once_with(
                [
                    str(executable.resolve()),
                    "--model-viewer",
                    str(mod.resolve()),
                ],
                cwd=str(mod.parent.resolve()),
                close_fds=True,
            )


if __name__ == "__main__":
    unittest.main()
