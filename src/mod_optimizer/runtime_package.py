from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Callable

from .analyzer import PAYLOAD_EXTENSIONS, ScanReport, analyze_directory
from .ini_parser import rewrite_ini_file_for_zstd

CHUNK_SIZE = 1024 * 1024
MAX_RUNTIME_RESOURCE_BYTES = 512 * 1024 * 1024


class RuntimePackageError(RuntimeError):
    """Raised when a runtime overlay cannot be created safely."""


def _sha256(path: Path, progress: Callable[[int], None] | None = None) -> str:
    digest = hashlib.sha256()
    total = 0
    next_report = 16 * CHUNK_SIZE
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK_SIZE):
            digest.update(chunk)
            total += len(chunk)
            if progress and total >= next_report:
                progress(total)
                next_report += 16 * CHUNK_SIZE
    if progress:
        progress(total)
    return digest.hexdigest()


def _restore_and_hash(
    path: Path,
    zstandard_module,
    progress: Callable[[int], None] | None = None,
) -> tuple[int, str]:
    digest = hashlib.sha256()
    total = 0
    next_report = 16 * CHUNK_SIZE
    with path.open("rb") as compressed_file:
        # The outer context owns the file handle. Do not let Zstandard close it.
        with zstandard_module.ZstdDecompressor().stream_reader(
            compressed_file,
            closefd=False,
        ) as reader:
            while chunk := reader.read(CHUNK_SIZE):
                digest.update(chunk)
                total += len(chunk)
                if progress and total >= next_report:
                    progress(total)
                    next_report += 16 * CHUNK_SIZE
    if progress:
        progress(total)
    return total, digest.hexdigest()


def create_runtime_candidate(
    report: ScanReport,
    output_dir: Path | str,
    *,
    level: int = 19,
    progress_callback: Callable[[int, int, str], None] | None = None,
    zstandard_module=None,
) -> dict:
    """Create only the compressed payloads and rewritten INIs needed for a Mods copy."""
    if not 1 <= level <= 22:
        raise ValueError("Zstandard 압축 레벨은 1~22 사이여야 합니다.")

    if zstandard_module is None:
        try:
            import zstandard as zstandard_module
        except ImportError as exc:
            raise RuntimePackageError(
                "Zstandard Python 패키지가 없습니다. 'py -m pip install zstandard'을 실행해주세요."
            ) from exc

    source = Path(report.root).resolve(strict=True)
    if not source.is_dir():
        raise NotADirectoryError(f"원본 모드 폴더가 아닙니다: {source}")

    output = Path(output_dir).expanduser().resolve(strict=False)
    if output.exists():
        raise FileExistsError(f"출력 폴더가 이미 있습니다: {output}")
    if output == source or source in output.parents:
        raise ValueError("변경분 출력은 원본 모드 폴더 바깥에 만들어야 합니다.")

    original_records = {record.path: record for record in report.files}
    if not original_records or not any(record.extension == ".ini" for record in report.files):
        raise RuntimePackageError("INI와 모드 파일을 찾지 못했습니다.")

    current = analyze_directory(
        source,
        path_progress_callback=(
            (lambda relative: progress_callback(0, len(report.files), f"원본 재검사: {relative}"))
            if progress_callback else None
        ),
    )
    current_records = {record.path: record for record in current.files}
    if set(current_records) != set(original_records):
        raise RuntimePackageError("분석 후 모드 파일 목록이 바뀌었습니다. 다시 실행해주세요.")

    changed = sorted(
        path for path, current_record in current_records.items()
        if current_record.size_bytes != original_records[path].size_bytes
        or current_record.reference_status != original_records[path].reference_status
    )
    if changed:
        raise RuntimePackageError(
            "분석 후 파일 크기 또는 INI 참조가 바뀌었습니다. 다시 실행해주세요: "
            + ", ".join(changed[:10])
        )

    source_files: list[tuple[str, Path, object]] = []
    for relative, record in current_records.items():
        rel_path = PurePosixPath(relative)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise RuntimePackageError(f"잘못된 상대 경로입니다: {relative}")
        source_file = source.joinpath(*rel_path.parts).resolve(strict=True)
        try:
            source_file.relative_to(source)
        except ValueError as exc:
            raise RuntimePackageError(f"모드 폴더 바깥 파일은 처리할 수 없습니다: {relative}") from exc
        if not source_file.is_file():
            raise RuntimePackageError(f"파일이 아닙니다: {relative}")
        source_files.append((relative, source_file, record))

    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.tmp-", dir=output.parent))
    compressor = zstandard_module.ZstdCompressor(
        level=level,
        write_checksum=True,
        write_content_size=True,
    )

    ini_sources: list[tuple[str, Path]] = []
    compressed_paths: set[str] = set()
    overlay_files: list[str] = []
    source_files_to_remove: list[str] = []
    resource_rows: list[dict] = []
    ini_rows: list[dict] = []

    total_original_bytes = sum(record.size_bytes for _, _, record in source_files)
    payload_input_bytes = 0
    compressed_input_bytes = 0
    compressed_stored_bytes = 0
    referenced_payload_stored_bytes = 0
    unreferenced_payload_bytes = 0
    compressed_count = 0
    raw_fallback_count = 0
    unreferenced_count = 0
    runtime_limit_fallback_count = 0

    total_progress = len(source_files) + sum(
        1 for _, _, record in source_files if record.extension == ".ini"
    )
    processed = 0

    try:
        for relative, source_file, record in source_files:
            if progress_callback:
                progress_callback(processed + 1, total_progress, f"준비: {relative}")

            if record.extension == ".ini":
                ini_sources.append((relative, source_file))
                processed += 1
                if progress_callback:
                    progress_callback(processed, total_progress, relative)
                continue

            if record.extension not in PAYLOAD_EXTENSIONS:
                processed += 1
                if progress_callback:
                    progress_callback(processed, total_progress, relative)
                continue

            payload_input_bytes += record.size_bytes

            def report_bytes(phase: str) -> Callable[[int], None] | None:
                if not progress_callback:
                    return None

                def callback(done: int) -> None:
                    progress_callback(
                        processed + 1,
                        total_progress,
                        f"{phase}: {relative} ({done / (1024 * 1024):,.1f} / "
                        f"{record.size_bytes / (1024 * 1024):,.1f} MiB)",
                    )
                return callback

            if record.reference_status != "referenced":
                unreferenced_payload_bytes += record.size_bytes
                unreferenced_count += 1
                resource_rows.append({
                    "source_path": relative,
                    "stored_path": None,
                    "included_in_overlay": False,
                    "format": record.extension,
                    "codec": "raw_unreferenced",
                    "source_bytes": record.size_bytes,
                    "stored_bytes": record.size_bytes,
                    "sha256": _sha256(source_file, report_bytes("원본 확인")),
                    "restored_and_verified": True,
                    "note": "정적 INI 참조가 없어 변경하지 않음",
                })
            else:
                compressed_input_bytes += record.size_bytes
                if record.size_bytes > MAX_RUNTIME_RESOURCE_BYTES:
                    referenced_payload_stored_bytes += record.size_bytes
                    runtime_limit_fallback_count += 1
                    resource_rows.append({
                        "source_path": relative,
                        "stored_path": None,
                        "included_in_overlay": False,
                        "format": record.extension,
                        "codec": "raw_runtime_limit",
                        "source_bytes": record.size_bytes,
                        "stored_bytes": record.size_bytes,
                        "sha256": _sha256(source_file, report_bytes("원본 확인")),
                        "restored_and_verified": True,
                        "note": "커스텀 런타임의 512 MiB 제한을 초과하여 원본 유지",
                    })
                else:
                    compressed_relative = PurePosixPath(relative + ".zst")
                    compressed_path = stage.joinpath(*compressed_relative.parts)
                    compressed_path.parent.mkdir(parents=True, exist_ok=True)

                    before = source_file.stat()
                    source_hash = _sha256(source_file, report_bytes("원본 해시"))
                    bytes_compressed = 0
                    next_report = 16 * CHUNK_SIZE

                    with source_file.open("rb") as source_stream:
                        with compressed_path.open("wb") as compressed_stream:
                            with compressor.stream_writer(
                                compressed_stream,
                                size=record.size_bytes,
                                closefd=False,
                            ) as writer:
                                while chunk := source_stream.read(CHUNK_SIZE):
                                    writer.write(chunk)
                                    bytes_compressed += len(chunk)
                                    if progress_callback and bytes_compressed >= next_report:
                                        progress_callback(
                                            processed + 1,
                                            total_progress,
                                            f"압축 중: {relative} ({bytes_compressed / (1024 * 1024):,.1f} / "
                                            f"{record.size_bytes / (1024 * 1024):,.1f} MiB)",
                                        )
                                        next_report += 16 * CHUNK_SIZE

                    after = source_file.stat()
                    if (
                        before.st_size != after.st_size
                        or before.st_mtime_ns != after.st_mtime_ns
                        or source_hash != _sha256(source_file, report_bytes("원본 재확인"))
                    ):
                        raise RuntimePackageError(f"압축 중 원본 파일이 변경되었습니다: {relative}")

                    restored_size, restored_hash = _restore_and_hash(
                        compressed_path,
                        zstandard_module,
                        report_bytes("압축 복원 검증"),
                    )
                    if restored_size != record.size_bytes or restored_hash != source_hash:
                        raise RuntimePackageError(f"무손실 복원 검증에 실패했습니다: {relative}")

                    compressed_size = compressed_path.stat().st_size
                    # DDS payloads are often block-compressed already. Still emit
                    # .dds.zst for referenced DDS files so the runtime/INI format is
                    # consistent even when Zstandard adds a small amount of overhead.
                    if compressed_size < record.size_bytes or record.extension == ".dds":
                        stored_path = compressed_relative.as_posix()
                        codec = "zstd"
                        compressed_paths.add(relative)
                        compressed_count += 1
                        compressed_stored_bytes += compressed_size
                        referenced_payload_stored_bytes += compressed_size
                        overlay_files.append(stored_path)
                        source_files_to_remove.append(relative)
                    else:
                        compressed_path.unlink()
                        stored_path = None
                        codec = "raw_not_smaller"
                        raw_fallback_count += 1
                        referenced_payload_stored_bytes += record.size_bytes

                    resource_rows.append({
                        "source_path": relative,
                        "stored_path": stored_path,
                        "included_in_overlay": codec == "zstd",
                        "format": record.extension,
                        "codec": codec,
                        "source_bytes": record.size_bytes,
                        "stored_bytes": compressed_size if codec == "zstd" else record.size_bytes,
                        "sha256": source_hash,
                        "restored_and_verified": True,
                    })

            processed += 1
            if progress_callback:
                progress_callback(processed, total_progress, relative)

        for relative, source_ini in ini_sources:
            if progress_callback:
                progress_callback(processed + 1, total_progress, f"INI 변경 검사: {relative}")
            destination = stage.joinpath(*PurePosixPath(relative).parts)
            rewritten = rewrite_ini_file_for_zstd(
                source_ini,
                destination,
                source,
                compressed_paths,
            )
            if rewritten:
                ini_rows.append({
                    "source_path": relative,
                    "stored_path": relative,
                    "rewritten_references": rewritten,
                })
                overlay_files.append(relative)
            else:
                destination.unlink(missing_ok=True)
            processed += 1
            if progress_callback:
                progress_callback(processed, total_progress, relative)

        required_existing_files = sorted(
            path
            for path, record in current_records.items()
            if record.reference_status == "referenced" and path not in compressed_paths
        )
        manifest = {
            "schema_version": 2,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "format": "xxmi-zstandard-runtime-overlay",
            "package_mode": "delta_overlay",
            "overlay_files": sorted(set(overlay_files)),
            "source_files_to_remove": sorted(set(source_files_to_remove)),
            "runtime_family": "XXMI",
            "runtime_source_version": "v1.4.4",
            "runtime_patch_version": "xxmi-zstd-resource-loader-v1",
            "runtime_architecture": "x64",
            "runtime_build_configuration": "Release",
            "intended_importers": ["GIMI", "SRMI", "ZZMI"],
            "importer_compatibility_verified": [],
            "codec": "Zstandard",
            "level": level,
            "requires_custom_runtime": True,
            "installable_by_stock_xxmi": False,
            "installable_by_stock_3dmigoto": False,
            "runtime_source_repository": "https://github.com/SpectrumQT/XXMI-Libs-Package",
            "runtime_source_commit": "78849a075731366c6e302353adff16bfcf23cf74",
            "runtime_max_resource_bytes": MAX_RUNTIME_RESOURCE_BYTES,
            "source": str(source),
            "required_existing_files": required_existing_files,
            "original_bytes": total_original_bytes,
            "payload_input_bytes": payload_input_bytes,
            "unreferenced_payload_bytes_left_raw": unreferenced_payload_bytes,
            "compressed_input_bytes": compressed_input_bytes,
            "compressed_stored_bytes": compressed_stored_bytes,
            "static_ini_referenced_payload_stored_bytes": referenced_payload_stored_bytes,
            "static_ini_referenced_payload_saved_bytes": compressed_input_bytes - referenced_payload_stored_bytes,
            "static_ini_referenced_payload_saved_percent": (
                round(
                    (compressed_input_bytes - referenced_payload_stored_bytes)
                    * 100 / compressed_input_bytes,
                    2,
                )
                if compressed_input_bytes else 0.0
            ),
            "compressed_files": compressed_count,
            "raw_fallback_files": raw_fallback_count,
            "unreferenced_payload_files_left_raw": unreferenced_count,
            "runtime_limit_fallback_files": runtime_limit_fallback_count,
            "payload_format_counts": {
                extension: sum(1 for item in resource_rows if item["format"] == extension)
                for extension in sorted(PAYLOAD_EXTENSIONS)
            },
            "resources": resource_rows,
            "ini_files": ini_rows,
            "warning": (
                "This overlay requires the matching custom XXMI runtime with Zstandard support. "
                "It is not installable with stock XXMI/3DMigoto."
            ),
        }

        for directory in sorted(
            (item for item in stage.rglob("*") if item.is_dir()),
            key=lambda item: len(item.parts),
            reverse=True,
        ):
            try:
                directory.rmdir()
            except OSError:
                pass

        output_bytes = sum(path.stat().st_size for path in stage.rglob("*") if path.is_file())
        os.rename(stage, output)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise

    saved_bytes = compressed_input_bytes - referenced_payload_stored_bytes
    saved_percent = (
        round(saved_bytes * 100 / compressed_input_bytes, 2)
        if compressed_input_bytes else 0.0
    )
    return {
        **manifest,
        "manifest": manifest,
        "output": str(output),
        "output_bytes": output_bytes,
        "saved_bytes": saved_bytes,
        "saved_percent": saved_percent,
    }
