from __future__ import annotations

import hashlib
import json
import struct
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .ini_parser import parse_ini_filenames

PAYLOAD_EXTENSIONS = {".dds", ".buf", ".ib", ".vb"}

DXGI_FORMATS = {
    28: "R8G8B8A8_UNORM",
    29: "R8G8B8A8_UNORM_SRGB",
    71: "BC1_UNORM",
    72: "BC1_UNORM_SRGB",
    74: "BC2_UNORM",
    75: "BC2_UNORM_SRGB",
    77: "BC3_UNORM",
    78: "BC3_UNORM_SRGB",
    80: "BC4_UNORM",
    81: "BC4_SNORM",
    83: "BC5_UNORM",
    84: "BC5_SNORM",
    95: "BC6H_UF16",
    96: "BC6H_SF16",
    98: "BC7_UNORM",
    99: "BC7_UNORM_SRGB",
}

FOURCC_FORMATS = {
    b"DXT1": "BC1/DXT1",
    b"DXT3": "BC2/DXT3",
    b"DXT5": "BC3/DXT5",
    b"ATI1": "BC4/ATI1",
    b"BC4U": "BC4/BC4U",
    b"ATI2": "BC5/ATI2",
    b"BC5U": "BC5/BC5U",
}


@dataclass
class FileRecord:
    path: str
    extension: str
    size_bytes: int
    reference_status: str
    referenced_by: list[str]
    sha256: str | None = None
    duplicate_count: int = 1
    dds_info: dict[str, Any] | None = None


@dataclass
class ScanReport:
    root: str
    scanned_at: str
    total_bytes: int
    file_count: int
    ini_count: int
    referenced_file_count: int
    unreferenced_candidate_count: int
    duplicate_file_count: int
    extension_totals: dict[str, int]
    files: list[FileRecord]
    diagnostics: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def write_json(self, destination: Path) -> None:
        destination.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def read_dds_info(path: Path) -> dict[str, Any] | None:
    """Read basic DDS header metadata without decoding or modifying the texture."""
    try:
        with path.open("rb") as stream:
            header = stream.read(148)
    except OSError:
        return None

    if len(header) < 128 or header[:4] != b"DDS ":
        return None

    header_size = struct.unpack_from("<I", header, 4)[0]
    if header_size != 124:
        return {"valid_header": False, "format": "Unknown DDS header"}

    height, width = struct.unpack_from("<II", header, 12)
    mip_count = struct.unpack_from("<I", header, 28)[0] or 1
    fourcc = header[84:88]
    pixel_flags = struct.unpack_from("<I", header, 80)[0]
    format_name = FOURCC_FORMATS.get(fourcc, "Unknown")

    if fourcc == b"DX10" and len(header) >= 148:
        dxgi_format = struct.unpack_from("<I", header, 128)[0]
        format_name = DXGI_FORMATS.get(dxgi_format, f"DXGI_FORMAT_{dxgi_format}")
    elif not any(fourcc) and pixel_flags & 0x40:
        bits_per_pixel = struct.unpack_from("<I", header, 88)[0]
        format_name = f"Uncompressed RGB ({bits_per_pixel} bpp)"

    return {
        "valid_header": True,
        "width": width,
        "height": height,
        "mip_count": mip_count,
        "format": format_name,
    }


def analyze_directory(
    root: Path | str,
    hash_duplicates: bool = True,
    path_progress_callback: Callable[[str], None] | None = None,
) -> ScanReport:
    root_path = Path(root).expanduser().resolve(strict=True)
    if not root_path.is_dir():
        raise NotADirectoryError(f"모드 폴더가 아닙니다: {root_path}")

    paths: list[Path] = []
    diagnostics: list[str] = []
    for path in root_path.rglob("*"):
        try:
            if path.is_symlink():
                diagnostics.append(f"심볼릭 링크는 건너뜀: {path.relative_to(root_path).as_posix()}")
                continue
            if path.is_file():
                paths.append(path)
                if path_progress_callback and (len(paths) == 1 or len(paths) % 16 == 0):
                    path_progress_callback(path.relative_to(root_path).as_posix())
        except OSError as exc:
            diagnostics.append(f"파일 확인 실패: {path}: {exc}")
    if path_progress_callback and paths:
        path_progress_callback(paths[-1].relative_to(root_path).as_posix())

    paths.sort(key=lambda item: item.relative_to(root_path).as_posix().casefold())
    ini_paths = [path for path in paths if path.suffix.casefold() == ".ini"]

    references: dict[str, set[str]] = defaultdict(set)
    for ini_path in ini_paths:
        found, notes = parse_ini_filenames(ini_path, root_path)
        source = ini_path.relative_to(root_path).as_posix()
        for relative_path in found:
            references[relative_path].add(source)
        diagnostics.extend(notes)

    # Files of different sizes cannot be byte-for-byte duplicates, so only hash
    # groups that share a size. This avoids reading every large model/texture file.
    size_groups: dict[int, list[Path]] = defaultdict(list)
    if hash_duplicates:
        for path in paths:
            try:
                size_groups[path.stat().st_size].append(path)
            except OSError as exc:
                diagnostics.append(f"파일 크기 확인 실패: {path}: {exc}")

    hash_by_path: dict[str, str] = {}
    hash_to_paths: dict[str, list[str]] = defaultdict(list)
    for same_size_paths in size_groups.values():
        if len(same_size_paths) < 2:
            continue
        for path in same_size_paths:
            try:
                digest = sha256_file(path)
                relative = path.relative_to(root_path).as_posix()
                hash_by_path[relative] = digest
                hash_to_paths[digest].append(relative)
            except OSError as exc:
                diagnostics.append(f"해시 계산 실패: {path}: {exc}")

    duplicate_counts: dict[str, int] = {}
    for digest, duplicate_paths in hash_to_paths.items():
        if len(duplicate_paths) > 1:
            for relative in duplicate_paths:
                duplicate_counts[relative] = len(duplicate_paths)

    records: list[FileRecord] = []
    extension_totals: dict[str, int] = defaultdict(int)
    total_bytes = 0
    referenced_count = 0
    candidate_count = 0
    duplicate_file_count = 0

    for path in paths:
        relative = path.relative_to(root_path).as_posix()
        extension = path.suffix.casefold() or "[확장자 없음]"
        try:
            size = path.stat().st_size
        except OSError as exc:
            diagnostics.append(f"파일 크기 확인 실패: {relative}: {exc}")
            continue

        total_bytes += size
        extension_totals[extension] += size

        source_files = sorted(references.get(relative, set()))
        if source_files:
            status = "referenced"
            referenced_count += 1
        elif ini_paths and extension in PAYLOAD_EXTENSIONS:
            status = "unreferenced"
            candidate_count += 1
        else:
            status = "unknown"

        duplicate_count = duplicate_counts.get(relative, 1)
        if duplicate_count > 1:
            duplicate_file_count += 1

        dds_info = read_dds_info(path) if extension == ".dds" else None
        records.append(
            FileRecord(
                path=relative,
                extension=extension,
                size_bytes=size,
                reference_status=status,
                referenced_by=source_files,
                sha256=hash_by_path.get(relative),
                duplicate_count=duplicate_count,
                dds_info=dds_info,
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
        duplicate_file_count=duplicate_file_count,
        extension_totals=dict(sorted(extension_totals.items())),
        files=records,
        diagnostics=diagnostics,
    )
