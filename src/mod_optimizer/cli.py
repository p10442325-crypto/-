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
        description="3DMigoto/GIMI 모드 폴더를 안전하게 분석하고 압축 후보를 만듭니다.",
    )
    parser.add_argument("folder", nargs="?", type=Path, help="분석할 모드 폴더")
    parser.add_argument("--json", dest="json_path", type=Path, help="JSON 분석 보고서 저장 경로")
    parser.add_argument("--no-hash", action="store_true", help="중복 파일 해시 검사를 건너뜀")

    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--zstd-preview", action="store_true", help="리소스 압축률만 측정하는 비설치용 패키지 생성")
    modes.add_argument("--runtime-candidate", action="store_true", help="INI 경로까지 바꾼 커스텀 XXMI 런타임용 후보 폴더 생성")
    parser.add_argument("--output", type=Path, help="출력 폴더 경로 (압축 모드와 함께 사용)")
    parser.add_argument("--zstd-level", type=int, default=19, help="Zstandard 압축 레벨 (1~22, 기본값 19)")

    parser.add_argument("--batch-folder", action="append", type=Path, default=[], help="배치에 포함할 모드 폴더. 여러 번 지정 가능")
    parser.add_argument("--batch-parent", type=Path, help="하위 폴더에서 INI가 있는 모드 폴더를 검색")
    parser.add_argument("--batch-depth", type=int, default=2, help="배치 검색 최대 깊이 (기본값 2, 최대 8)")
    parser.add_argument(
        "--batch-action", choices=("analyze", "preview", "runtime"), default="analyze",
        help="배치 작업: 분석 / 미리보기 / 커스텀 런타임 후보",
    )
    parser.add_argument("--batch-output", type=Path, help="배치 결과를 저장할 새 폴더")
    args = parser.parse_args()

    batch_requested = bool(args.batch_folder or args.batch_parent)
    if batch_requested:
        if args.folder is not None or args.json_path or args.output or args.zstd_preview or args.runtime_candidate:
            parser.error("배치 옵션은 단일 폴더 옵션과 함께 사용할 수 없습니다.")
        if args.batch_output is None:
            parser.error("배치 모드에는 --batch-output이 필요합니다.")
        if not 1 <= args.batch_depth <= 8:
            parser.error("--batch-depth는 1~8 사이여야 합니다.")
        try:
            folders = list(args.batch_folder)
            if args.batch_parent is not None:
                from .batch import discover_mod_roots
                folders.extend(discover_mod_roots(args.batch_parent, max_depth=args.batch_depth))
            from .batch import run_batch
            result = run_batch(
                folders, args.batch_output, action=args.batch_action, level=args.zstd_level,
                hash_duplicates=not args.no_hash,
                source_parent=(args.batch_parent if args.batch_parent is not None and not args.batch_folder else None),
                progress_callback=lambda current, total, source, status: print(
                    f"[{current}/{total}] {status}: {source}"
                ),
                file_progress_callback=lambda mod_index, mod_total, source, current_file, total_files, relative: print(
                    f"  [모드 {mod_index}/{mod_total} · 파일 {current_file}/{total_files}] {relative}"
                ),
            )
        except Exception as exc:
            parser.error(f"배치 처리 시작 실패: {exc}")
            return

        summary = result["summary"]
        print(f"배치 완료: {summary['mods_succeeded']}/{summary['mods_total']}개 성공 · 실패 {summary['mods_failed']}개")
        print(f"파일 합계: {summary['file_count']}개 / INI {summary['ini_count']}개")
        print(f"원본 합계: {_format_size(summary['original_bytes'])}")
        if args.batch_action != "analyze":
            print(f"변경 파일 출력 크기: {_format_size(summary['output_bytes'])}")
            if args.batch_action == "runtime":
                print(
                    f"원본 리소스 교체 시 예상 절감: {_format_size(summary['saved_bytes'])} "
                    f"({summary['saved_percent']}%)"
                )
                print(f"변경 파일: {summary['changed_files']}개")
            else:
                print(f"미리보기 절감: {_format_size(summary['saved_bytes'])} ({summary['saved_percent']}%)")
            print(f"압축: {summary['compressed_files']}개 / 원본 유지: {summary['raw_fallback_files']}개")
        print(f"JSON 보고서: {result['json_report']}")
        print(f"CSV 보고서: {result['csv_report']}")
        if result.get("install_tree"):
            print(f"기존 게임 Mods에 병합할 변경 파일(폴더 대체 금지): {result['install_tree']}")
            print(f"원본 리소스 삭제 목록(인게임 확인 후 사용): {result['remove_originals_list']}")
        if result.get("preview_tree"):
            print(f"비설치용 압축 미리보기(게임에 복사 금지): {result['preview_tree']}")
        if summary["mods_failed"]:
            for row in result["mods"]:
                if row["status"] == "failed":
                    print(f"실패 - {row['source']}: {row['error']}")
            raise SystemExit(1)
        return

    if args.batch_output is not None or args.batch_action != "analyze":
        parser.error("배치 옵션을 사용하려면 --batch-folder 또는 --batch-parent를 지정해주세요.")

    compress_mode = args.zstd_preview or args.runtime_candidate
    if args.folder is None:
        if compress_mode or args.output:
            parser.error("압축 옵션을 사용할 때는 모드 폴더 경로도 지정해야 합니다.")
        from .gui import run_gui
        run_gui()
        return

    if compress_mode and args.output is None:
        parser.error("--zstd-preview 또는 --runtime-candidate에는 --output이 필요합니다.")
    if not compress_mode and args.output is not None:
        parser.error("--output은 압축 모드와 함께 사용해야 합니다.")

    try:
        report = analyze_directory(args.folder, hash_duplicates=not args.no_hash and not compress_mode)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
        return

    if args.zstd_preview:
        from .zstd_preview import create_zstd_preview
        try:
            result = create_zstd_preview(report, args.output, level=args.zstd_level)
        except Exception as exc:
            parser.error(f"Zstandard 미리보기 생성 실패: {exc}")
            return
        print("Zstandard 무손실 압축률 미리보기 생성 완료")
        print("이 출력은 기본 3DMigoto에서 사용할 수 없는 실험용 패키지입니다.")
        print(f"출력 폴더: {result['output']}")
        print(f"원본 크기: {_format_size(result['original_bytes'])}")
        print(f"미리보기 크기: {_format_size(result['output_bytes'])}")
        print(f"절감 크기: {_format_size(result['saved_bytes'])} ({result['saved_percent']}%)")
        print(f"압축 파일: {result['compressed_asset_files']}개 / 원본 보관: {result['raw_asset_files']}개")
        print("모든 압축 파일의 SHA-256 복원 검증을 통과했습니다. 원본 파일은 변경하지 않았습니다.")
        return

    if args.runtime_candidate:
        from .runtime_package import create_runtime_candidate
        try:
            result = create_runtime_candidate(report, args.output, level=args.zstd_level)
        except Exception as exc:
            parser.error(f"커스텀 런타임 후보 생성 실패: {exc}")
            return
        print("커스텀 XXMI 런타임 후보 폴더 생성 완료")
        print("주의: 전용 런타임 DLL 패치가 없으면 게임에서 작동하지 않습니다.")
        print(f"출력 폴더: {result['output']}")
        print(f"원본 크기: {_format_size(result['original_bytes'])}")
        print(f"후보 폴더 크기: {_format_size(result['output_bytes'])}")
        print(f"절감 크기: {_format_size(result['saved_bytes'])} ({result['saved_percent']}%)")
        print(f"압축 파일: {result['compressed_files']}개")
        print(f"압축 이득이 없어 원본으로 둔 파일: {result['raw_fallback_files']}개")
        print(f"미참조 상태라 원본으로 둔 파일: {result['unreferenced_payload_files_left_raw']}개")
        print("원본 모드와 INI는 변경하지 않았고, 압축 데이터 복원 SHA-256 검증을 통과했습니다.")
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
        print(f"\nJSON 분석 보고서: {args.json_path}")
