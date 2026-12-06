from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .analyzer import PAYLOAD_EXTENSIONS, ScanReport, analyze_directory


@dataclass
class CleanCopyResult:
    source: str
    output: str
    original_bytes: int
    copied_bytes: int
    removed_bytes: int
    copied_files: int
    removed_files: list[str]


def create_clean_copy(
    report: ScanReport,
    output_dir: Path | str,
    excluded_relative_paths: set[str] | list[str] | tuple[str, ...],
) -> CleanCopyResult:
    """Create a separate copy, omitting only explicitly selected INI-unreferenced assets.

    The source folder is never modified. The output must be a new directory outside
    the source. A fresh scan rejects stale analysis results before copying.
    """
    source = Path(report.root).resolve(strict=True)
    if not source.is_dir():
        raise NotADirectoryError(f"원본 모드 폴더가 아닙니다: {source}")

    output = Path(output_dir).expanduser().resolve(strict=False)
    if output.exists():
        raise FileExistsError(f"출력 폴더가 이미 존재합니다: {output}")
    if output == source or source in output.parents:
        raise ValueError("복사본은 원본 모드 폴더 바깥에 만들어야 합니다.")

    records = {record.path: record for record in report.files}
    excluded = set(excluded_relative_paths)
    if not excluded:
        raise ValueError("제외할 파일을 하나 이상 선택해야 합니다.")

    invalid = sorted(path for path in excluded if path not in records)
    if invalid:
        raise ValueError(f"분석 결과에 없는 파일 경로입니다: {', '.join(invalid)}")

    unsafe = sorted(
        path
        for path in excluded
        if records[path].reference_status != "unreferenced"
        or records[path].extension not in PAYLOAD_EXTENSIONS
    )
    if unsafe:
        raise ValueError(
            "INI 미참조 후보로 표시된 DDS/BUF/IB/VB 파일만 제외할 수 있습니다: "
            + ", ".join(unsafe)
        )

    # Re-scan without hashes so changed files or INI references invalidate the
    # user's selection instead of silently creating a copy from stale analysis.
    current_report = analyze_directory(source, hash_duplicates=False)
    current_records = {record.path: record for record in current_report.files}
    if set(current_records) != set(records):
        raise ValueError("분석 후 파일 목록이 바뀌었습니다. 다시 분석한 뒤 복사해주세요.")

    changed = sorted(
        path
        for path, current in current_records.items()
        if current.size_bytes != records[path].size_bytes
        or current.reference_status != records[path].reference_status
    )
    if changed:
        raise ValueError(
            "분석 후 파일 크기 또는 INI 참조가 바뀌었습니다. 다시 분석해주세요: "
            + ", ".join(changed[:10])
        )

    source_files: list[tuple[str, Path, int]] = []
    for relative, record in current_records.items():
        rel_path = PurePosixPath(relative)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise ValueError(f"잘못된 상대 경로가 분석 보고서에 있습니다: {relative}")

        candidate = source.joinpath(*rel_path.parts)
        resolved = candidate.resolve(strict=True)
        try:
            resolved.relative_to(source)
        except ValueError as exc:
            raise ValueError(f"원본 폴더 바깥 파일은 복사할 수 없습니다: {relative}") from exc
        if not resolved.is_file():
            continue
        source_files.append((relative, resolved, record.size_bytes))

    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.tmp-", dir=output.parent))
    copied_bytes = 0
    copied_files = 0
    removed_bytes = 0

    try:
        for relative, source_file, size in source_files:
            if relative in excluded:
                removed_bytes += size
                continue

            rel_path = PurePosixPath(relative)
            destination = stage.joinpath(*rel_path.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, destination)
            copied_bytes += destination.stat().st_size
            copied_files += 1

        # Atomic rename on the same filesystem. Never overwrite an existing folder.
        os.rename(stage, output)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise

    return CleanCopyResult(
        source=str(source),
        output=str(output),
        original_bytes=sum(size for _, _, size in source_files),
        copied_bytes=copied_bytes,
        removed_bytes=removed_bytes,
        copied_files=copied_files,
        removed_files=sorted(excluded),
    )
