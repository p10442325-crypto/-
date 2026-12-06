from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Callable, Sequence

from .analyzer import ScanReport, analyze_directory

KTX2_IDENTIFIER = b"\xABKTX 20\xBB\r\n\x1A\n"
KTX2_SS_XUBC7 = 6
KTX2_DF_MODEL_XUBC7 = 170


class TexturePreviewError(RuntimeError):
    """Raised when the optional XUBC7 preview conversion fails."""


def read_ktx2_info(path: Path) -> dict[str, int] | None:
    """Read KTX2 header and DFD color model without decoding texture data."""
    try:
        with path.open("rb") as stream:
            header = stream.read(80)
            if len(header) < 80 or header[:12] != KTX2_IDENTIFIER:
                return None
            dfd_offset, dfd_length = struct.unpack_from("<II", header, 48)
            file_size = path.stat().st_size
            if dfd_length < 16 or dfd_offset < 80 or dfd_offset + dfd_length > file_size:
                return None
            stream.seek(dfd_offset + 12)
            dfd_color_model_raw = stream.read(1)
            if len(dfd_color_model_raw) != 1:
                return None
            dfd_color_model = dfd_color_model_raw[0]
    except OSError:
        return None

    (
        vk_format,
        type_size,
        width,
        height,
        depth,
        layer_count,
        face_count,
        level_count,
        supercompression,
    ) = struct.unpack_from("<9I", header, 12)
    return {
        "vk_format": vk_format,
        "type_size": type_size,
        "width": width,
        "height": height,
        "depth": depth,
        "layer_count": layer_count,
        "face_count": face_count,
        "level_count": level_count or 1,
        "supercompression": supercompression,
        "dfd_color_model": dfd_color_model,
    }


def _run_process(
    command: Sequence[str],
    *,
    runner: Callable = subprocess.run,
    timeout_seconds: int = 900,
):
    return runner(
        list(command),
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )


def create_xubc7_preview(
    report: ScanReport,
    basisu_executable: Path | str,
    output_dir: Path | str,
    *,
    progress_callback: Callable[[int, int, str], None] | None = None,
    runner: Callable = subprocess.run,
) -> dict:
    """Create a separate, non-installable XUBC7 preview folder from BC7 DDS files.

    This intentionally does not replace DDS files or edit INI files. XUBC7 KTX2
    assets require a compatible runtime before they can be used by 3DMigoto.
    """
    source = Path(report.root).resolve(strict=True)
    if not source.is_dir():
        raise NotADirectoryError(f"원본 모드 폴더가 아닙니다: {source}")

    output = Path(output_dir).expanduser().resolve(strict=False)
    if output.exists():
        raise FileExistsError(f"출력 폴더가 이미 존재합니다: {output}")
    if output == source or source in output.parents:
        raise ValueError("미리보기 결과는 원본 모드 폴더 바깥에 만들어야 합니다.")

    basisu = Path(basisu_executable).expanduser().resolve(strict=True)
    if not basisu.is_file():
        raise FileNotFoundError(f"basisu 실행 파일을 찾을 수 없습니다: {basisu}")

    # Re-scan and reject stale input lists or changed DDS data.
    current = analyze_directory(source, hash_duplicates=False)
    original_records = {record.path: record for record in report.files}
    current_records = {record.path: record for record in current.files}
    if set(original_records) != set(current_records):
        raise TexturePreviewError("분석 후 모드 파일 목록이 바뀌었습니다. 다시 분석해주세요.")

    changed = sorted(
        path
        for path, record in current_records.items()
        if record.size_bytes != original_records[path].size_bytes
        or record.dds_info != original_records[path].dds_info
    )
    if changed:
        raise TexturePreviewError(
            "분석 후 파일 크기 또는 DDS 정보가 바뀌었습니다. 다시 분석해주세요: "
            + ", ".join(changed[:10])
        )

    candidates = [
        record
        for record in current.files
        if record.extension == ".dds"
        and record.dds_info
        and record.dds_info.get("valid_header")
        and record.dds_info.get("format") in {"BC7_UNORM", "BC7_UNORM_SRGB"}
    ]
    if not candidates:
        raise TexturePreviewError("XUBC7 시험 변환 대상인 BC7 DDS를 찾지 못했습니다.")

    # Require a Basis Universal build with XUBC7 support before writing output.
    help_result = _run_process([str(basisu), "-help"], runner=runner, timeout_seconds=60)
    help_text = (help_result.stdout or "") + "\n" + (help_result.stderr or "")
    if "-xubc7" not in help_text.casefold():
        raise TexturePreviewError(
            "선택한 basisu에서 XUBC7 옵션을 확인하지 못했습니다. Basis Universal v2.50 이상이 필요합니다."
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.tmp-", dir=output.parent))
    results: list[dict] = []
    total_input_bytes = 0
    total_output_bytes = 0

    try:
        total = len(candidates)
        for index, record in enumerate(candidates, start=1):
            relative = PurePosixPath(record.path)
            source_file = source.joinpath(*relative.parts).resolve(strict=True)
            try:
                source_file.relative_to(source)
            except ValueError as exc:
                raise TexturePreviewError(
                    f"모드 폴더 바깥 DDS는 처리할 수 없습니다: {record.path}"
                ) from exc

            destination = stage.joinpath(*relative.parent.parts, relative.stem + ".ktx2")
            destination.parent.mkdir(parents=True, exist_ok=True)

            # Quality 100 disables XUBC7's lossy DCT; RDO is disabled by default.
            # bc7e_scalar level 4 prioritizes base BC7 quality over encode speed.
            command = [
                str(basisu),
                "-xubc7",
                "-quality",
                "100",
                "-xubc7_bc7e_scalar_level",
                "4",
                "-xubc7_stripes",
                "1",
                "-output_file",
                str(destination),
            ]
            if record.dds_info["format"] == "BC7_UNORM":
                command.append("-linear")
            command.append(str(source_file))

            completed = _run_process(command, runner=runner)
            if completed.returncode != 0:
                details = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
                raise TexturePreviewError(
                    f"{record.path} 변환 실패 (exit {completed.returncode}): {details[-2000:]}"
                )
            if not destination.is_file():
                raise TexturePreviewError(
                    f"{record.path}: basisu가 요청한 KTX2 출력 파일을 만들지 않았습니다."
                )

            ktx_info = read_ktx2_info(destination)
            if ktx_info is None:
                raise TexturePreviewError(f"{record.path}: 출력 파일이 올바른 KTX2가 아닙니다.")
            if (
                ktx_info["vk_format"] != 0
                or ktx_info["supercompression"] != KTX2_SS_XUBC7
                or ktx_info["dfd_color_model"] != KTX2_DF_MODEL_XUBC7
                or ktx_info["width"] != record.dds_info["width"]
                or ktx_info["height"] != record.dds_info["height"]
                or ktx_info["level_count"] != record.dds_info["mip_count"]
                or ktx_info["depth"] not in (0, 1)
                or ktx_info["layer_count"] not in (0, 1)
                or ktx_info["face_count"] != 1
            ):
                raise TexturePreviewError(
                    f"{record.path}: KTX2 출력의 포맷/해상도/밉맵 수가 원본과 맞지 않습니다."
                )

            input_size = record.size_bytes
            output_size = destination.stat().st_size
            total_input_bytes += input_size
            total_output_bytes += output_size
            results.append(
                {
                    "source": record.path,
                    "preview": destination.relative_to(stage).as_posix(),
                    "source_format": record.dds_info["format"],
                    "width": record.dds_info["width"],
                    "height": record.dds_info["height"],
                    "mip_count": record.dds_info["mip_count"],
                    "input_bytes": input_size,
                    "output_bytes": output_size,
                    "saved_bytes": input_size - output_size,
                    "smaller": output_size < input_size,
                }
            )
            if progress_callback:
                progress_callback(index, total, record.path)

        saved_bytes = total_input_bytes - total_output_bytes
        manifest = {
            "schema_version": 1,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "codec": "Basis Universal XUBC7",
            "mode": "quality=100, bc7e_scalar_level=4, RDO disabled, stripes=1",
            "installable_by_stock_3dmigoto": False,
            "warning": (
                "Preview only. Stock 3DMigoto does not load these KTX2 files. A compatible runtime is required. "
                "XUBC7 lossless mode preserves the BC7 blocks produced by its base encoder; DDS input may be "
                "decoded and re-encoded before supercompression, so source BC7 blocks are not guaranteed bit-identical."
            ),
            "input_bytes": total_input_bytes,
            "output_bytes": total_output_bytes,
            "saved_bytes": saved_bytes,
            "saved_percent": (
                round((saved_bytes / total_input_bytes) * 100, 2) if total_input_bytes else 0.0
            ),
            "textures": results,
        }
        (stage / "xubc7-preview-report.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.rename(stage, output)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise

    manifest["output_dir"] = str(output)
    return manifest
