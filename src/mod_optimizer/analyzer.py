from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from .ini_parser import parse_ini_filenames

PAYLOAD_EXTENSIONS = {".dds", ".buf", ".ib", ".vb"}


@dataclass
class FileRecord:
    path: str
    extension: str
    size_bytes: int
    reference_status: str
    referenced_by: list[str]


@dataclass
class ScanReport:
    root: str
    scanned_at: str
    total_bytes: int
    file_count: int
    ini_count: int
    referenced_file_count: int
    unreferenced_candidate_count: int
    extension_totals: dict[str, int]
    files: list[FileRecord]
    diagnostics: list[str]


def analyze_directory(
    root: Path | str,
    *,
    path_progress_callback: Callable[[str], None] | None = None,
) -> ScanReport:
    """Collect only the file and static INI-reference data needed by compression."""
    root_path = Path(root).expanduser().resolve(strict=True)
    if not root_path.is_dir():
        raise NotADirectoryError(f"모드 폴더가 아닙니다: {root_path}")

    paths: list[Path] = []
    diagnostics: list[str] = []
    for path in root_path.rglob("*"):
        try:
            if path.is_symlink():
                diagnostics.append(
                    f"심볼릭 링크는 압축 분석에서 제외함: {path.relative_to(root_path).as_posix()}"
                )
                continue
            if path.is_file():
                paths.append(path)
                if path_progress_callback and (len(paths) == 1 or len(paths) % 16 == 0):
                    path_progress_callback(path.relative_to(root_path).as_posix())
        except OSError as exc:
            diagnostics.append(f"파일 확인 실패: {path}: {exc}")

    paths.sort(key=lambda item: item.relative_to(root_path).as_posix().casefold())
    if path_progress_callback and paths:
        path_progress_callback(paths[-1].relative_to(root_path).as_posix())

    ini_paths = [path for path in paths if path.suffix.casefold() == ".ini"]
    references: dict[str, set[str]] = defaultdict(set)

    for ini_path in ini_paths:
        found, notes = parse_ini_filenames(ini_path, root_path)
        ini_relative = ini_path.relative_to(root_path).as_posix()
        for relative in found:
            references[relative].add(ini_relative)
        diagnostics.extend(notes)

    records: list[FileRecord] = []
    extension_totals: dict[str, int] = defaultdict(int)
    total_bytes = 0
    referenced_count = 0
    candidate_count = 0

    for path in paths:
        relative = path.relative_to(root_path).as_posix()
        extension = path.suffix.casefold()
        try:
            size = path.stat().st_size
        except OSError as exc:
            diagnostics.append(f"파일 크기 확인 실패: {relative}: {exc}")
            continue

        total_bytes += size
        extension_totals[extension or "[확장자 없음]"] += size
        referenced_by = sorted(references.get(relative, set()))

        if referenced_by:
            status = "referenced"
            referenced_count += 1
        elif ini_paths and extension in PAYLOAD_EXTENSIONS:
            status = "unreferenced"
            candidate_count += 1
        else:
            status = "unknown"

        records.append(
            FileRecord(
                path=relative,
                extension=extension,
                size_bytes=size,
                reference_status=status,
                referenced_by=referenced_by,
            )
        )

    return ScanReport(
        root=str(root_path),
        scanned_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        total_bytes=total_bytes,
        file_count=len(records),
        ini_count=len(ini_paths),
        referenced_file_count=referenced_count,
        unreferenced_candidate_count=candidate_count,
        extension_totals=dict(sorted(extension_totals.items())),
        files=records,
        diagnostics=diagnostics,
    )
