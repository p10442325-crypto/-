from __future__ import annotations

import argparse
from pathlib import Path

from .analyzer import analyze_directory


def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:,.2f} {unit}"
        value /= 1024
    return f"{value:,.2f} TB"


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="mod-optimizer",
        description="3DMigoto/GIMI 모드 폴더를 안전하게 분석합니다.",
    )
    parser.add_argument("folder", nargs="?", type=Path, help="분석할 모드 폴더")
    parser.add_argument("--json", dest="json_path", type=Path, help="JSON 보고서 저장 경로")
    parser.add_argument("--no-hash", action="store_true", help="중복 파일 해시 검사를 건너뜀")
    args = parser.parse_args()

    if args.folder is None:
        from .gui import run_gui
        run_gui()
        return

    try:
        report = analyze_directory(args.folder, hash_duplicates=not args.no_hash)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
        return

    print(f"폴더: {report.root}")
    print(f"전체 크기: {_format_size(report.total_bytes)}")
    print(f"파일: {report.file_count}개 / INI: {report.ini_count}개")
    print(f"INI 참조 확인: {report.referenced_file_count}개")
    print(f"참조 없음 후보: {report.unreferenced_candidate_count}개 (자동 삭제하지 않음)")
    print(f"완전 중복 파일: {report.duplicate_file_count}개")

    print("\\n확장자별 용량")
    for extension, size in report.extension_totals.items():
        print(f"  {extension:<12} {_format_size(size)}")

    print("\\n확인 필요한 파일")
    candidates = [item for item in report.files if item.reference_status == "unreferenced"]
    if not candidates:
        print("  없음")
    for item in candidates:
        print(f"  {item.path} ({_format_size(item.size_bytes)})")

    if args.json_path:
        report.write_json(args.json_path)
        print(f"\\nJSON 보고서 저장: {args.json_path}")
