from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from mod_optimizer.analyzer import analyze_directory
from mod_optimizer.texture_preview import KTX2_IDENTIFIER, create_xubc7_preview


def make_dds(path: Path, dxgi: int, width: int = 8, height: int = 8, mips: int = 2) -> None:
    header = bytearray(148)
    header[:4] = b"DDS "
    struct.pack_into("<I", header, 4, 124)
    struct.pack_into("<I", header, 12, height)
    struct.pack_into("<I", header, 16, width)
    struct.pack_into("<I", header, 28, mips)
    struct.pack_into("<I", header, 80, 0x4)
    header[84:88] = b"DX10"
    struct.pack_into("<I", header, 128, dxgi)
    path.write_bytes(header + b"D" * 256)


def make_ktx2(
    path: Path,
    width: int,
    height: int,
    mips: int,
    supercompression: int = 6,
    dfd_color_model: int = 170,
) -> None:
    header = bytearray(80)
    header[:12] = KTX2_IDENTIFIER
    struct.pack_into("<9I", header, 12, 0, 1, width, height, 0, 0, 1, mips, supercompression)
    struct.pack_into("<II", header, 48, 80, 28)
    dfd = bytearray(28)
    struct.pack_into("<I", dfd, 0, 28)
    struct.pack_into("<HHHH", dfd, 4, 0, 0, 2, 24)
    dfd[12] = dfd_color_model
    path.write_bytes(header + dfd + b"X" * 64)


class FakeBasisu:
    def __init__(self, mips_override: int | None = None, dfd_color_model: int = 170):
        self.commands: list[list[str]] = []
        self.mips_override = mips_override
        self.dfd_color_model = dfd_color_model

    def __call__(self, command, **kwargs):
        command = list(command)
        self.commands.append(command)
        if "-help" in command:
            return SimpleNamespace(returncode=0, stdout="-xubc7", stderr="")
        out_path = Path(command[command.index("-output_file") + 1])
        source = Path(command[-1])
        raw = source.read_bytes()
        height, width = struct.unpack_from("<II", raw, 12)
        mips = struct.unpack_from("<I", raw, 28)[0] or 1
        make_ktx2(
            out_path,
            width,
            height,
            self.mips_override or mips,
            dfd_color_model=self.dfd_color_model,
        )
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")


class TexturePreviewTests(unittest.TestCase):
    def _source(self, base: Path) -> tuple[Path, Path]:
        source = base / "mod"
        source.mkdir()
        (source / "mod.ini").write_text(
            "[Textures]\nfilename = srgb.dds\nfilename = linear.dds\n",
            encoding="utf-8",
        )
        make_dds(source / "srgb.dds", 99)
        make_dds(source / "linear.dds", 98)
        basisu = base / "basisu.exe"
        basisu.write_bytes(b"dummy test executable")
        return source, basisu

    def test_preview_keeps_original_and_reports_bc7_compression(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source, basisu = self._source(base)
            original = {
                name: (source / name).read_bytes()
                for name in ("srgb.dds", "linear.dds")
            }
            output = base / "preview"
            fake = FakeBasisu()
            progress = []

            report = analyze_directory(source, hash_duplicates=False)
            result = create_xubc7_preview(
                report,
                basisu,
                output,
                runner=fake,
                progress_callback=lambda current, total, name: progress.append((current, total, name)),
            )

            self.assertTrue(output.is_dir())
            self.assertEqual((source / "srgb.dds").read_bytes(), original["srgb.dds"])
            self.assertEqual((source / "linear.dds").read_bytes(), original["linear.dds"])
            self.assertTrue((output / "srgb.ktx2").is_file())
            self.assertTrue((output / "linear.ktx2").is_file())
            self.assertEqual(result["textures"][0]["mip_count"], 2)
            self.assertFalse(result["installable_by_stock_3dmigoto"])
            self.assertEqual(progress[-1][0], 2)

            conversion_commands = [cmd for cmd in fake.commands if "-output_file" in cmd]
            linear_command = next(cmd for cmd in conversion_commands if cmd[-1].endswith("linear.dds"))
            srgb_command = next(cmd for cmd in conversion_commands if cmd[-1].endswith("srgb.dds"))
            self.assertIn("-linear", linear_command)
            self.assertNotIn("-linear", srgb_command)
            self.assertIn("-xubc7_bc7e_scalar_level", linear_command)

            manifest = json.loads(
                (output / "xubc7-preview-report.json").read_text(encoding="utf-8")
            )
            self.assertFalse(manifest["installable_by_stock_3dmigoto"])

    def test_rejects_mipmap_mismatch_and_does_not_leave_output(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source, basisu = self._source(base)
            output = base / "preview"
            report = analyze_directory(source, hash_duplicates=False)

            with self.assertRaises(RuntimeError):
                create_xubc7_preview(
                    report, basisu, output, runner=FakeBasisu(mips_override=1)
                )
            self.assertFalse(output.exists())

    def test_rejects_invalid_xubc7_dfd_color_model(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source, basisu = self._source(base)
            output = base / "preview"
            report = analyze_directory(source, hash_duplicates=False)

            with self.assertRaises(RuntimeError):
                create_xubc7_preview(
                    report, basisu, output, runner=FakeBasisu(dfd_color_model=1)
                )
            self.assertFalse(output.exists())

    def test_rejects_stale_input_report(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source, basisu = self._source(base)
            report = analyze_directory(source, hash_duplicates=False)
            make_dds(source / "srgb.dds", 99, width=16, height=16)

            with self.assertRaises(RuntimeError):
                create_xubc7_preview(report, basisu, base / "preview", runner=FakeBasisu())
            self.assertFalse((base / "preview").exists())


if __name__ == "__main__":
    unittest.main()
