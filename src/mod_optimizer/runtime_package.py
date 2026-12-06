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
from .ini_parser import rewrite_ini_file_for_zstd

CHUNK_SIZE = 1024 * 1024
MAX_RUNTIME_RESOURCE_BYTES = 512 * 1024 * 1024


class RuntimePackageError(RuntimeError):
    """Raised when a custom-runtime candidate cannot be created safely."""


def _sha256(
    path: Path,
    progress_callback: Callable[[int], None] | None = None,
) -> str:
    digest = hashlib.sha256()
    total = 0
    next_report = 16 * CHUNK_SIZE
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK_SIZE):
            digest.update(chunk)
            total += len(chunk)
            if progress_callback and total >= next_report:
                progress_callback(total)
                next_report += 16 * CHUNK_SIZE
    if progress_callback:
        progress_callback(total)
    return digest.hexdigest()


def _restore_and_hash(
    path: Path,
    zstandard_module,
    progress_callback: Callable[[int], None] | None = None,
) -> tuple[int, str]:
    digest = hashlib.sha256()
    total = 0
    next_report = 16 * CHUNK_SIZE
    decompressor = zstandard_module.ZstdDecompressor()
    with path.open("rb") as compressed_file:
        with decompressor.stream_reader(compressed_file) as reader:
            while chunk := reader.read(CHUNK_SIZE):
                digest.update(chunk)
                total += len(chunk)
                if progress_callback and total >= next_report:
                    progress_callback(total)
                    next_report += 16 * CHUNK_SIZE
    if progress_callback:
        progress_callback(total)
    return total, digest.hexdigest()


def create_runtime_candidate(
    report: ScanReport,
    output_dir: Path | str,
    *,
    level: int = 19,
    progress_callback: Callable[[int, int, str], None] | None = None,
    zstandard_module=None,
    overlay_only: bool = False,
) -> dict:
    """Create a mod-shaped candidate for a future/custom XXMI Zstandard runtime.

    Only statically INI-referenced DDS/BUF/IB/VB files are compressed. An INI
    filename gets a .zst suffix only when the corresponding compressed frame
    is smaller and passes a full byte-for-byte SHA-256 restoration check.
    Unreferenced or non-beneficial assets remain at their original path.

    When overlay_only=True, the output contains only newly compressed .zst
    files and INI files whose references changed. Existing raw assets and all
    unrelated files stay in the source game Mods tree and are not copied.

    This output is NOT usable with stock XXMI/3DMigoto. The matching custom
    runtime patch must be built and installed.
    """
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
        raise FileExistsError(f"출력 폴더가 이미 존재합니다: {output}")
    if output == source or source in output.parents:
        raise ValueError("패키지 결과는 원본 모드 폴더 바깥에 만들어야 합니다.")

    original_records = {record.path: record for record in report.files}
    if not original_records:
        raise RuntimePackageError("분석 결과에 파일이 없습니다.")
    if not any(record.extension == ".ini" for record in report.files):
        raise RuntimePackageError("INI 파일을 찾지 못했습니다. 런타임용 패키지는 INI가 필요합니다.")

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
        raise RuntimePackageError("분석 후 모드 파일 목록이 바뀌었습니다. 다시 분석해주세요.")

    changed = sorted(
        path
        for path, current_record in current_records.items()
        if current_record.size_bytes != original_records[path].size_bytes
        or current_record.reference_status != original_records[path].reference_status
    )
    if changed:
        raise RuntimePackageError(
            "분석 후 파일 크기 또는 INI 참조가 바뀌었습니다. 다시 분석해주세요: "
            + ", ".join(changed[:10])
        )

    source_files: list[tuple[str, Path, object]] = []
    for relative, record in current_records.items():
        rel_path = PurePosixPath(relative)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise RuntimePackageError(f"잘못된 파일 상대 경로입니다: {relative}")

        source_file = source.joinpath(*rel_path.parts).resolve(strict=True)
        try:
            source_file.relative_to(source)
        except ValueError as exc:
            raise RuntimePackageError(
                f"모드 폴더 바깥 파일은 처리할 수 없습니다: {relative}"
            ) from exc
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

    compressed_relative_paths: set[str] = set()
    resource_rows: list[dict] = []
    ini_rows: list[dict] = []
    total_original_bytes = sum(record.size_bytes for _, _, record in source_files)
    payload_input_bytes = 0
    payload_stored_bytes = 0
    compressed_input_bytes = 0
    compressed_stored_bytes = 0
    referenced_payload_stored_bytes = 0
    unreferenced_payload_bytes = 0
    unreferenced_payload_stored_bytes = 0
    compressed_count = 0
    raw_fallback_count = 0
    unreferenced_payload_count = 0
    runtime_limit_fallback_count = 0
    processed = 0
    overlay_files: list[str] = []
    source_files_to_remove: list[str] = []
    total_progress = len(source_files) + sum(
        1 for _, _, record in source_files if record.extension == ".ini"
    )

    try:
        ini_sources: list[tuple[str, Path]] = []
        for relative, source_file, record in source_files:
            rel_path = PurePosixPath(relative)
            if progress_callback:
                progress_callback(processed + 1, total_progress, f"준비: {relative}")
            if record.extension == ".ini":
                ini_sources.append((relative, source_file))
                processed += 1
                if progress_callback:
                    progress_callback(processed, total_progress, relative)
                continue

            if record.extension in PAYLOAD_EXTENSIONS:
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

                # Do not infer runtime usage from static analysis alone.
                # Keep unreferenced candidates untouched in the candidate folder.
                if record.reference_status != "referenced":
                    if overlay_only:
                        stored_path = None
                        stored_bytes = record.size_bytes
                    else:
                        destination = stage.joinpath(*rel_path.parts)
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(source_file, destination)
                        stored_path = relative
                        stored_bytes = destination.stat().st_size
                    payload_stored_bytes += stored_bytes
                    unreferenced_payload_bytes += record.size_bytes
                    unreferenced_payload_stored_bytes += stored_bytes
                    unreferenced_payload_count += 1
                    resource_rows.append(
                        {
                            "source_path": relative,
                            "stored_path": stored_path,
                            "included_in_overlay": False,
                            "format": record.extension, 
                            "codec": "raw_unreferenced",
                            "source_bytes": record.size_bytes,
                            "stored_bytes": stored_bytes,
                            "sha256": _sha256(source_file, report_bytes("원본 확인")),
                            "restored_and_verified": True,
                            "note": "정적 INI 참조가 없어 안전을 위해 압축하지 않음",
                        }
                    )
                else:
                    compressed_input_bytes += record.size_bytes
                    if record.size_bytes > MAX_RUNTIME_RESOURCE_BYTES:
                        if overlay_only:
                            stored_path = None
                            stored_bytes = record.size_bytes
                        else:
                            destination = stage.joinpath(*rel_path.parts)
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(source_file, destination)
                            stored_path = relative
                            stored_bytes = destination.stat().st_size
                        payload_stored_bytes += stored_bytes
                        referenced_payload_stored_bytes += stored_bytes
                        runtime_limit_fallback_count += 1
                        resource_rows.append(
                            {
                                "source_path": relative,
                                "stored_path": stored_path,
                                "included_in_overlay": False,
                                "format": record.extension,
                                "codec": "raw_runtime_limit",
                                "source_bytes": record.size_bytes,
                                "stored_bytes": stored_bytes,
                                "sha256": _sha256(source_file, report_bytes("원본 확인")),
                                "restored_and_verified": True,
                                "note": "원본 크기가 커스텀 런타임의 512 MiB 복원 한도를 초과하여 압축하지 않음",
                            }
                        )
                    else:
                        compressed_relative = PurePosixPath(relative + ".zst")
                        compressed_path = stage.joinpath(*compressed_relative.parts)
                        compressed_path.parent.mkdir(parents=True, exist_ok=True)

                        source_stat_before = source_file.stat()
                        source_hash_before = _sha256(source_file, report_bytes("원본 해시"))

                        bytes_compressed = 0
                        next_compress_report = 16 * CHUNK_SIZE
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
                                        if progress_callback and bytes_compressed >= next_compress_report:
                                            progress_callback(
                                                processed + 1,
                                                total_progress,
                                                f"압축 중: {relative} ({bytes_compressed / (1024 * 1024):,.1f} / "
                                                f"{record.size_bytes / (1024 * 1024):,.1f} MiB)",
                                            )
                                            next_compress_report += 16 * CHUNK_SIZE

                        source_stat_after = source_file.stat()
                        source_hash_after = _sha256(source_file, report_bytes("원본 재확인"))
                        if (
                            source_stat_before.st_size != source_stat_after.st_size
                            or source_stat_before.st_mtime_ns != source_stat_after.st_mtime_ns
                            or source_hash_before != source_hash_after
                        ):
                            raise RuntimePackageError(
                                f"압축 중 원본 파일이 변경되었습니다: {relative}"
                            )

                        restored_size, restored_hash = _restore_and_hash(
                            compressed_path,
                            zstandard_module,
                            report_bytes("압축 복원 검증"),
                        )
                        if restored_size != record.size_bytes or restored_hash != source_hash_before:
                            raise RuntimePackageError(
                                f"무손실 복원 검증에 실패했습니다: {relative}"
                            )

                        compressed_size = compressed_path.stat().st_size
                        if compressed_size < record.size_bytes:
                            stored_path = compressed_relative.as_posix()
                            stored_size = compressed_size
                            codec = "zstd"
                            compressed_relative_paths.add(relative)
                            compressed_count += 1
                            compressed_stored_bytes += stored_size
                            overlay_files.append(stored_path)
                            source_files_to_remove.append(relative)
                        else:
                            compressed_path.unlink()
                            if overlay_only:
                                stored_path = None
                                stored_size = record.size_bytes
                            else:
                                raw_path = stage.joinpath(*rel_path.parts)
                                raw_path.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copy2(source_file, raw_path)
                                stored_path = relative
                                stored_size = raw_path.stat().st_size
                            codec = "raw_not_smaller"
                            raw_fallback_count += 1

                        payload_stored_bytes += stored_size
                        referenced_payload_stored_bytes += stored_size
                        resource_rows.append(
                            {
                                "source_path": relative,
                                "stored_path": stored_path,
                                "included_in_overlay": codec == "zstd",
                                "format": record.extension,
                                "codec": codec,
                                "source_bytes": record.size_bytes,
                                "stored_bytes": stored_size,
                                "sha256": source_hash_before,
                                "restored_and_verified": True,
                            }
                        )
            else:
                if not overlay_only:
                    destination = stage.joinpath(*rel_path.parts)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source_file, destination)

            processed += 1
            if progress_callback:
                progress_callback(processed, total_progress, relative)

        # Rewrite only the INI entries that have a successfully compressed,
        # smaller payload. Paths, comments, line endings and encodings are kept.
        for relative, source_file in ini_sources:
            if progress_callback:
                progress_callback(processed + 1, total_progress, f"INI 변경 검사: {relative}")
            destination = stage.joinpath(*PurePosixPath(relative).parts)
            rewritten = rewrite_ini_file_for_zstd(
                source_file,
                destination,
                source,
                compressed_relative_paths,
            )
            if overlay_only and not rewritten:
                destination.unlink(missing_ok=True)
            else:
                ini_rows.append(
                    {
                        "source_path": relative,
                        "stored_path": relative,
                        "rewritten_references": rewritten,
                    }
                )
                if overlay_only:
                    overlay_files.append(relative)
            processed += 1
            if progress_callback:
                progress_callback(processed, total_progress, relative)

        notice = (
            "3DMigoto Mod Optimizer - custom runtime candidate\n"
            "This folder requires the matching custom XXMI/3DMigoto Zstandard runtime patch.\n"
            "It is NOT installable with stock GIMI/XXMI/3DMigoto libraries.\n"
            "Some INI filename references have a .zst suffix for compressed payloads.\n"
            "All compressed payloads were decompressed and SHA-256 verified during creation.\n"
            "The original source mod folder was not modified.\n"
        )
        notice_bytes = 0
        if not overlay_only:
            notice_path = stage / "REQUIRES_CUSTOM_XXMI_RUNTIME.txt"
            notice_path.write_text(notice, encoding="utf-8")
            notice_bytes = notice_path.stat().st_size

        # Keep a preflight inventory of every INI-referenced file that is not
        # supplied by this overlay. This includes PNGs, raw fallback buffers,
        # and any other support assets that must remain in the installed mod.
        required_existing_files = sorted(
            path
            for path, record in current_records.items()
            if record.reference_status == "referenced" and path not in compressed_relative_paths
        )

        manifest = {
            "schema_version": 1,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "format": "xxmi-zstandard-runtime-candidate",
            "package_mode": "delta_overlay" if overlay_only else "full_mod_copy",
            "overlay_only": overlay_only,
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
            "required_existing_files": required_existing_files if overlay_only else [],
            "original_bytes": total_original_bytes,
            "payload_input_bytes": payload_input_bytes,
            "payload_stored_bytes": payload_stored_bytes,
            "compressed_input_bytes": compressed_input_bytes,
            "compressed_stored_bytes": compressed_stored_bytes,
            "static_ini_referenced_payload_stored_bytes": referenced_payload_stored_bytes,
            "static_ini_referenced_payload_saved_bytes": compressed_input_bytes - referenced_payload_stored_bytes,
            "static_ini_referenced_payload_saved_percent": (
                round(((compressed_input_bytes - referenced_payload_stored_bytes) / compressed_input_bytes) * 100, 2)
                if compressed_input_bytes else 0.0
            ),
            "unreferenced_payload_bytes_left_raw": unreferenced_payload_bytes,
            "unreferenced_payload_stored_bytes": unreferenced_payload_stored_bytes,
            "compressed_files": compressed_count,
            "raw_fallback_files": raw_fallback_count,
            "unreferenced_payload_files_left_raw": unreferenced_payload_count,
            "runtime_limit_fallback_files": runtime_limit_fallback_count,
            "notice_bytes": notice_bytes,
            "payload_format_counts": {
                extension: sum(1 for item in resource_rows if item.get("format") == extension)
                for extension in sorted(PAYLOAD_EXTENSIONS)
            },
            "resources": resource_rows,
            "ini_files": ini_rows,
            "warning": (
                "Experimental candidate only. Do not install with an unmodified XXMI/3DMigoto runtime. "
                "The referenced runtime source must be patched to read .zst files."
            ),
        }
        if not overlay_only:
            (stage / "runtime-manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        # In overlay mode only changed INIs and new compressed resources are
        # written into the install tree. The manifest is stored beside reports.
        if overlay_only:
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

    if overlay_only:
        saved_bytes = compressed_input_bytes - referenced_payload_stored_bytes
        saved_percent = (
            round(saved_bytes / compressed_input_bytes * 100, 2)
            if compressed_input_bytes else 0.0
        )
    else:
        saved_bytes = total_original_bytes - output_bytes
        saved_percent = (
            round(saved_bytes / total_original_bytes * 100, 2)
            if total_original_bytes else 0.0
        )
    return {
        **manifest,
        "manifest": manifest,
        "output": str(output),
        "output_bytes": output_bytes,
        "saved_bytes": saved_bytes,
        "saved_percent": saved_percent,
    }
