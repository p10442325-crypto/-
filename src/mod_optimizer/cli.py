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
    parser.add_argument(
        "--zstd-preview",
        action="store_true",
        help="DDS/BUF/IB/VB를 Zstandard로 무손실 압축한 비설치용 미리보기 패키지 생성",
    )
    parser.add_argument("--output", type=Path, help="Zstandard 미리보기 폴더 경로")
    parser.add_argument("--zstd-level", type=int, default=19, help="Zstandard 압축 레벨 (1~22, 기본값 19)")
    args = parser.parse_args()

    if args.folder is None:
        if args.zstd_preview or args.output:
            parser.error("--zstd-preview 사용 시 모드 폴더 경로도 지정해야 합니다.")
        from .gui import run_gui
        run_gui()
        return

    if args.zstd_preview and args.output is None:
        parser.error("--zstd-preview에는 --output이 필요합니다.")
    if not args.zstd_preview and args.output is not None:
        parser.error("--output은 --zstd-preview와 함께 사용해야 합니다.")

    try:
        report = analyze_directory(
            args.folder,
            hash_duplicates=not args.no_hash and not args.zstd_preview,
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
        return

    if args.zstd_preview:
        from .zstd_preview import create_zstd_preview
        try:
            result = create_zstd_preview(
                report,
                args.output,
                level=args.zstd_level,
            )
        except Exception as exc:
            parser.error(f"Zstandard 미리보기 생성 실패: {exc}")
            return

        print("Zstandard 무손실 미리보기 생성 완료 (일반 3DMigoto 설치용 파일이 아닙니다)")
        print(f"출력 폴더: {result['output']}")
        print(f"원본 크기: {_format_size(result['original_bytes'])}")
        print(f"미리보기 크기: {_format_size(result['output_bytes'])}")
        print(f"절감 크기: {_format_size(result['saved_bytes'])} ({result['saved_percent']}%)")
        print(f"Zstandard 압축 파일: {result['compressed_asset_files']}개")
        print(f"원본 그대로 저장한 파일: {result['raw_asset_files']}개")
        print("모든 압축 파일의 SHA-256 복원 검증을 통과했습니다. 원본 파일은 변경하지 않았습니다.")
        return

    print(f"폴더: {report.root}")
    print(f"전체 크기: {_format_size(report.total_bytes)}")
    print(f"파일: {report.file_count}개 / INI: {report.ini_count}개")
    print(f"INI 참조 확인: {report.referenced_file_count}개")
    print(f"참조 없음 후보: {report.unreferenced_candidate_count}개 (자동 삭제하지 않음)")
    print(f"완전 중복 파일: {report.duplicate_file_count}개")

    print("\n확장자별 용량")
    for extension, size in report.extension_totals.items():
        print(f"  {extension:<12} {_format_size(size)}")

    print("\n확인 필요한 파일")
    candidates = [item for item in report.files if item.reference_status == "unreferenced"]
    if not candidates:
        print("  없음")
    for item in candidates:
        print(f"  {item.path} ({_format_size(item.size_bytes)})")

    if args.json_path:
        report.write_json(args.json_path)
        print(f"\nJSON 보고서 저장: {args.json_path}")
