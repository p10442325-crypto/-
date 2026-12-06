from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Callable

from .analyzer import PAYLOAD_EXTENSIONS, ScanReport, analyze_directory
from .runtime_package import MAX_RUNTIME_RESOURCE_BYTES

CHUNK_SIZE = 1024 * 1024


class ZstdPreviewError(RuntimeError):
    """Raised when a lossless Zstandard preview cannot be created or verified."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _decompressed_digest(path: Path, zstandard_module) -> tuple[int, str]:
    digest = hashlib.sha256()
    total = 0
    decompressor = zstandard_module.ZstdDecompressor()
    with path.open("rb") as compressed_file:
        with decompressor.stream_reader(compressed_file) as reader:
            while chunk := reader.read(CHUNK_SIZE):
                digest.update(chunk)
                total += len(chunk)
    return total, digest.hexdigest()


def create_zstd_preview(
    report: ScanReport,
    output_dir: Path | str,
    *,
    level: int = 19,
    progress_callback: Callable[[int, int, str], None] | None = None,
    zstandard_module=None,
) -> dict:
    """Build a separate, lossless Zstandard asset-pack preview.

    DDS/BUF/IB/VB files are stored as .zst only when the compressed result is
    smaller. Otherwise their original bytes are copied unchanged. Non-payload
    files are copied under metadata/. The source tree and INI files are never
    modified. The output is deliberately NOT installable by stock 3DMigoto.
    """
    if not 1 <= level <= 22:
        raise ValueError("Zstandard 압축 레벨은 1~22 사이여야 합니다.")

    if zstandard_module is None:
        try:
            import zstandard as zstandard_module
        except ImportError as exc:
            raise ZstdPreviewError(
                "Zstandard Python 패키지가 없습니다. 'py -m pip install zstandard'을 실행해주세요."
            ) from exc

    source = Path(report.root).resolve(strict=True)
    if not source.is_dir():
        raise NotADirectoryError(f"원본 모드 폴더가 아닙니다: {source}")

    output = Path(output_dir).expanduser().resolve(strict=False)
    if output.exists():
        raise FileExistsError(f"출력 폴더가 이미 존재합니다: {output}")
    if output == source or source in output.parents:
        raise ValueError("압축 미리보기는 원본 모드 폴더 바깥에 만들어야 합니다.")

    original_records = {record.path: record for record in report.files}
    if not original_records:
        raise ZstdPreviewError("분석 결과에 파일이 없습니다.")

    current = analyze_directory(
        source,
        hash_duplicates=False,
        path_progress_callback=(
            (lambda relative: progress_callback(0, len(report.files), f"원본 재검사: {relative}"))
            if progress_callback else None
        ),
    )
    current_records = {record.path: record for record in current.files}
    if set(current_records) != set(original_records):
        raise ZstdPreviewError("분석 후 모드 파일 목록이 바뀌었습니다. 다시 분석해주세요.")

    changed = sorted(
        path
        for path, current_record in current_records.items()
        if current_record.size_bytes != original_records[path].size_bytes
    )
    if changed:
        raise ZstdPreviewError(
            "분석 후 파일 크기가 바뀌었습니다. 다시 분석해주세요: " + ", ".join(changed[:10])
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.tmp-", dir=output.parent))
    compressor = zstandard_module.ZstdCompressor(
        level=level,
        write_checksum=True,
        write_content_size=True,
    )

    asset_rows: list[dict] = []
    metadata_rows: list[dict] = []
    original_bytes = sum(record.size_bytes for record in current.files)
    asset_input_bytes = 0
    asset_stored_bytes = 0
    referenced_asset_input_bytes = 0
    referenced_asset_stored_bytes = 0
    referenced_asset_compressed_files = 0
    metadata_bytes = 0
    compressed_files = 0
    copied_raw_files = 0
    runtime_limit_fallback_files = 0
    static_ini_referenced_runtime_limit_fallback_files = 0

    try:
        total = len(current.files)
        for index, record in enumerate(current.files, start=1):
            relative = PurePosixPath(record.path)
            if relative.is_absolute() or ".." in relative.parts:
                raise ZstdPreviewError(f"잘못된 파일 상대 경로입니다: {record.path}")

            source_file = source.joinpath(*relative.parts).resolve(strict=True)
            try:
                source_file.relative_to(source)
            except ValueError as exc:
                raise ZstdPreviewError(
                    f"모드 폴더 바깥을 가리키는 파일은 처리할 수 없습니다: {record.path}"
                ) from exc
            if not source_file.is_file():
                raise ZstdPreviewError(f"파일이 아닙니다: {record.path}")

            if record.extension in PAYLOAD_EXTENSIONS:
                asset_input_bytes += record.size_bytes
                is_static_ini_referenced = record.reference_status == "referenced"
                if is_static_ini_referenced:
                    referenced_asset_input_bytes += record.size_bytes
                if record.size_bytes > MAX_RUNTIME_RESOURCE_BYTES:
                    raw_relative = PurePosixPath("assets") / relative
                    raw_path = stage.joinpath(*raw_relative.parts)
                    raw_path.parent.mkdir(parents=True, exist_ok=True)
                    source_hash = _sha256(source_file)
                    shutil.copy2(source_file, raw_path)
                    stored_path = raw_relative.as_posix()
                    stored_size = raw_path.stat().st_size
                    if _sha256(raw_path) != source_hash:
                        raise ZstdPreviewError(
                            f"원본 크기 제한 초과 파일의 복사 무결성 검증에 실패했습니다: {record.path}"
                        )
                    storage_codec = "raw_runtime_limit"
                    copied_raw_files += 1
                    runtime_limit_fallback_files += 1
                    if is_static_ini_referenced:
                        static_ini_referenced_runtime_limit_fallback_files += 1
                    asset_note = "커스텀 런타임의 512 MiB 한도를 초과해 압축하지 않음"
                    restored_and_verified = False
                else:
                    compressed_relative = PurePosixPath("assets") / PurePosixPath(record.path + ".zst")
                    compressed_path = stage.joinpath(*compressed_relative.parts)
                    compressed_path.parent.mkdir(parents=True, exist_ok=True)

                    source_hash_before = _sha256(source_file)
                    source_stat_before = source_file.stat()

                    with source_file.open("rb") as source_stream:
                        with compressed_path.open("wb") as compressed_stream:
                            with compressor.stream_writer(compressed_stream, size=record.size_bytes, closefd=False) as writer:
                                while chunk := source_stream.read(CHUNK_SIZE):
                                    writer.write(chunk)

                    source_stat_after = source_file.stat()
                    source_hash_after = _sha256(source_file)
                    if (
                        source_stat_before.st_size != source_stat_after.st_size
                        or source_stat_before.st_mtime_ns != source_stat_after.st_mtime_ns
                        or source_hash_before != source_hash_after
                    ):
                        raise ZstdPreviewError(
                            f"압축 중 원본 파일이 변경되었습니다. 다시 분석해주세요: {record.path}"
                        )

                    restored_size, restored_hash = _decompressed_digest(
                        compressed_path, zstandard_module
                    )
                    if restored_size != record.size_bytes or restored_hash != source_hash_before:
                        raise ZstdPreviewError(
                            f"무손실 복원 검증에 실패했습니다: {record.path}"
                        )

                    compressed_size = compressed_path.stat().st_size
                    if compressed_size < record.size_bytes:
                        stored_path = compressed_relative.as_posix()
                        stored_size = compressed_size
                        storage_codec = "zstd"
                        compressed_files += 1
                    else:
                        compressed_path.unlink()
                        raw_relative = PurePosixPath("assets") / relative
                        raw_path = stage.joinpath(*raw_relative.parts)
                        raw_path.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(source_file, raw_path)
                        stored_path = raw_relative.as_posix()
                        stored_size = raw_path.stat().st_size
                        storage_codec = "raw"
                        copied_raw_files += 1

                    source_hash = source_hash_before
                    asset_note = None
                    restored_and_verified = True

                asset_stored_bytes += stored_size
                if is_static_ini_referenced:
                    referenced_asset_stored_bytes += stored_size
                    if storage_codec == "zstd":
                        referenced_asset_compressed_files += 1
                asset_row = {
                    "source_path": relative.as_posix(),
                    "stored_path": stored_path,
                    "codec": storage_codec,
                    "source_bytes": record.size_bytes,
                    "stored_bytes": stored_size,
                    "sha256": source_hash,
                    "restored_and_verified": restored_and_verified,
                }
                if asset_note is not None:
                    asset_row["note"] = asset_note
                asset_rows.append(asset_row)

            else:
                metadata_relative = PurePosixPath("metadata") / relative
                metadata_path = stage.joinpath(*metadata_relative.parts)
                metadata_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_file, metadata_path)
                copied_size = metadata_path.stat().st_size
                metadata_bytes += copied_size
                metadata_rows.append(
                    {
                        "source_path": relative.as_posix(),
                        "stored_path": metadata_relative.as_posix(),
                        "bytes": copied_size,
                    }
                )

            if progress_callback:
                progress_callback(index, total, record.path)

        readme = (
            "3DMigoto Mod Optimizer - Zstandard asset preview\n"
            "This folder is an experimental storage preview, NOT an installable mod.\n"
            "Stock 3DMigoto cannot load .zst resources. A compatible runtime/loader is required.\n"
            "Original INI and metadata files are stored under metadata/; packed assets are under assets/.\n"
            "All compressed assets were decompressed and SHA-256 verified during creation.\n"
            "The source mod folder was not modified.\n"
        )
        readme_path = stage / "NOT_INSTALLABLE.txt"
        readme_path.write_text(readme, encoding="utf-8")

        data_output_bytes = asset_stored_bytes + metadata_bytes + readme_path.stat().st_size
        saved_data_bytes = original_bytes - data_output_bytes
        manifest = {
            "schema_version": 1,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "codec": "Zstandard",
            "level": level,
            "target_runtime_family": "XXMI",
            "intended_importers": ["GIMI", "SRMI", "ZZMI"],
            "runtime_max_resource_bytes": MAX_RUNTIME_RESOURCE_BYTES,
            "runtime_limit_fallback_files": runtime_limit_fallback_files,
            "static_ini_referenced_runtime_limit_fallback_files": static_ini_referenced_runtime_limit_fallback_files,
            "installable_by_stock_xxmi": False,
            "installable_by_stock_3dmigoto": False,
            "warning": (
                "Preview only. Stock 3DMigoto does not load .zst resources. "
                "A compatible runtime is required. The original mod was not modified."
            ),
            "source": str(source),
            "original_bytes": original_bytes,
            "asset_input_bytes": asset_input_bytes,
            "asset_stored_bytes": asset_stored_bytes,
            "static_ini_referenced_asset_input_bytes": referenced_asset_input_bytes,
            "static_ini_referenced_asset_stored_bytes": referenced_asset_stored_bytes,
            "static_ini_referenced_asset_saved_bytes": referenced_asset_input_bytes - referenced_asset_stored_bytes,
            "static_ini_referenced_asset_saved_percent": (
                round(((referenced_asset_input_bytes - referenced_asset_stored_bytes) / referenced_asset_input_bytes) * 100, 2)
                if referenced_asset_input_bytes else 0.0
            ),
            "static_ini_referenced_asset_compressed_files": referenced_asset_compressed_files,
            "metadata_bytes": metadata_bytes,
            "preview_readme_bytes": readme_path.stat().st_size,
            "data_output_bytes_excluding_manifest": data_output_bytes,
            "saved_bytes_excluding_manifest": saved_data_bytes,
            "saved_percent_excluding_manifest": (
                round((saved_data_bytes / original_bytes) * 100, 2)
                if original_bytes else 0.0
            ),
            "compressed_asset_files": compressed_files,
            "raw_asset_files": copied_raw_files,
            "assets": asset_rows,
            "metadata": metadata_rows,
        }
        (stage / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        os.rename(stage, output)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise

    output_bytes = sum(path.stat().st_size for path in output.rglob("*") if path.is_file())
    return {
        **manifest,
        "output": str(output),
        "output_bytes": output_bytes,
        "saved_bytes": original_bytes - output_bytes,
        "saved_percent": (
            round(((original_bytes - output_bytes) / original_bytes) * 100, 2)
            if original_bytes else 0.0
        ),
    }
