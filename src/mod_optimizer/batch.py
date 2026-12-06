from __future__ import annotations

import csv
import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path, PurePosixPath
from threading import Event
from typing import Callable, Iterable

from .analyzer import ScanReport, analyze_directory

BATCH_ACTIONS = {"analyze", "preview", "runtime"}
CSV_FIELDS = (
    "index", "name", "source", "status", "file_count", "ini_count",
    "original_bytes", "output_bytes", "saved_bytes", "saved_percent",
    "compressed_files", "raw_fallback_files", "compressed_input_bytes",
    "compressed_stored_bytes", "changed_files", "manifest", "diagnostics_count", "error",
)


class BatchError(RuntimeError):
    """Raised when a batch cannot be started safely."""


_NON_MOD_INI_NAMES = {"desktop.ini", "thumbs.ini"}


def _contains_ini(path: Path) -> bool:
    """Return whether a directory contains a real mod INI, ignoring Windows metadata."""
    try:
        return any(
            item.is_file()
            and not item.is_symlink()
            and item.suffix.casefold() == ".ini"
            and item.name.casefold() not in _NON_MOD_INI_NAMES
            for item in path.iterdir()
        )
    except OSError:
        return False


def discover_mod_roots(parent: Path | str, *, max_depth: int = 2) -> list[Path]:
    """Find mod roots with INI files directly; never follow symlink directories.

    A root containing nested option INIs is treated as one mod, not multiple
    independent jobs. Search depth is measured from the supplied parent.
    """
    if max_depth < 1:
        raise ValueError("검색 깊이는 1 이상이어야 합니다.")
    raw_base = Path(parent).expanduser()
    if raw_base.is_symlink():
        raise BatchError("심볼릭 링크 경로에서는 모드 검색을 시작할 수 없습니다.")
    base = raw_base.resolve(strict=True)
    if not base.is_dir():
        raise NotADirectoryError(f"배치 검색 경로가 폴더가 아닙니다: {base}")
    if _contains_ini(base):
        return [base]

    candidates: list[Path] = []
    for current_text, dirnames, _filenames in os.walk(base, topdown=True, followlinks=False):
        current = Path(current_text)
        depth = len(current.relative_to(base).parts)
        dirnames[:] = sorted(
            name for name in dirnames
            if depth < max_depth and not (current / name).is_symlink()
        )
        if depth and _contains_ini(current):
            candidates.append(current.resolve(strict=True))
            # A nested INI is part of this mod's options unless explicitly selected.
            dirnames[:] = []

    candidates.sort(key=lambda item: item.as_posix().casefold())
    roots: list[Path] = []
    for candidate in candidates:
        if any(root == candidate or root in candidate.parents for root in roots):
            continue
        roots.append(candidate)
    return roots


def _normalize_roots(paths: Iterable[Path | str]) -> list[Path]:
    roots: list[Path] = []
    seen: set[str] = set()
    for raw in paths:
        raw_path = Path(raw).expanduser()
        if raw_path.is_symlink():
            raise BatchError(f"심볼릭 링크 모드 폴더는 직접 처리하지 않습니다: {raw_path}")
        path = raw_path.resolve(strict=False)
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            roots.append(path)
    if not roots:
        raise BatchError("처리할 모드 폴더가 없습니다.")
    for index, path in enumerate(roots):
        for other in roots[index + 1:]:
            if path in other.parents or other in path.parents:
                raise BatchError(
                    "중복되거나 서로 겹치는 모드 폴더는 한 번에 처리할 수 없습니다: "
                    f"{path} / {other}"
                )
    return roots


def _safe_output_name(path: Path, index: int) -> str:
    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", path.name).strip(" .") or "mod"
    return f"{index:03d}_{name}"


def _percent(saved: int, original: int) -> float:
    return round(saved * 100 / original, 2) if original else 0.0


def _write_reports(output_root: Path, payload: dict) -> tuple[Path, Path]:
    json_path = output_root / "batch-report.json"
    csv_path = output_root / "batch-report.csv"
    if json_path.exists() or csv_path.exists():
        raise FileExistsError("배치 보고서 파일이 이미 있습니다. 새 출력 폴더를 사용하세요.")
    json_tmp = output_root / ".batch-report.json.tmp"
    csv_tmp = output_root / ".batch-report.csv.tmp"
    try:
        json_tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        with csv_tmp.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(payload["mods"])
        os.replace(json_tmp, json_path)
        os.replace(csv_tmp, csv_path)
    finally:
        json_tmp.unlink(missing_ok=True)
        csv_tmp.unlink(missing_ok=True)
    return json_path, csv_path


def run_batch(
    folders: Iterable[Path | str],
    output_dir: Path | str,
    *,
    action: str = "analyze",
    level: int = 19,
    hash_duplicates: bool = True,
    progress_callback: Callable[[int, int, str, str], None] | None = None,
    cancel_event: Event | None = None,
    source_parent: Path | str | None = None,
    file_progress_callback: Callable[[int, int, str, int, int, str], None] | None = None,
    install_tree_name: str = "Mods",
) -> dict:
    """Process each mod independently and write aggregate JSON/CSV reports.

    Runtime batch output is a delta overlay: it contains only rewritten INI
    files and successfully compressed .zst payloads, not a replacement Mods
    tree. Preview output is separate and is never marked installable.
    """
    if action not in BATCH_ACTIONS:
        raise ValueError(f"지원하지 않는 배치 작업입니다: {action}")
    if not 1 <= level <= 22:
        raise ValueError("Zstandard 압축 레벨은 1~22 사이여야 합니다.")
    if (
        not isinstance(install_tree_name, str)
        or not install_tree_name
        or Path(install_tree_name).name != install_tree_name
        or install_tree_name in {".", ".."}
    ):
        raise ValueError("설치 트리 이름은 단일 폴더 이름이어야 합니다.")

    roots = _normalize_roots(folders)
    raw_output = Path(output_dir).expanduser()
    if raw_output.is_symlink():
        raise BatchError("심볼릭 링크 경로에는 배치 결과를 저장하지 않습니다.")
    output_root = raw_output.resolve(strict=False)
    if output_root.exists():
        raise FileExistsError(f"배치 출력 폴더가 이미 존재합니다: {output_root}")
    for source in roots:
        if output_root == source or output_root in source.parents or source in output_root.parents:
            raise BatchError(
                "배치 출력 폴더와 원본 모드 폴더는 서로 겹칠 수 없습니다: "
                f"{source} / {output_root}"
            )

    layout_root = None
    if source_parent is None and action != "analyze":
        # Explicit --batch-folder lists still need a mergeable output tree.
        # Infer their common parent so relative mod paths match the source tree.
        try:
            common_parent = Path(os.path.commonpath([str(item) for item in roots])).resolve(strict=True)
            if common_parent in roots:
                common_parent = common_parent.parent
            if common_parent.is_dir() and all(
                source == common_parent or common_parent in source.parents
                for source in roots
            ):
                layout_root = common_parent
        except (OSError, ValueError):
            layout_root = None

    if source_parent is not None:
        raw_layout_root = Path(source_parent).expanduser()
        if raw_layout_root.is_symlink():
            raise BatchError("원본 구조 기준 폴더가 심볼릭 링크일 수 없습니다.")
        layout_root = raw_layout_root.resolve(strict=True)
        if not layout_root.is_dir():
            raise NotADirectoryError(f"원본 구조 기준 경로가 폴더가 아닙니다: {layout_root}")
        for source in roots:
            try:
                relative = source.relative_to(layout_root)
            except ValueError as exc:
                raise BatchError(f"모드 폴더가 원본 구조 기준 폴더 바깥에 있습니다: {source}") from exc
            if any(part in {".", ".."} for part in relative.parts):
                raise BatchError(f"안전하지 않은 모드 상대 경로입니다: {source}")

    output_root.parent.mkdir(parents=True, exist_ok=True)
    output_root.mkdir(parents=False, exist_ok=False)
    install_tree = output_root / install_tree_name if action == "runtime" else None
    preview_tree = output_root / "Preview" if action == "preview" else None
    # Do not pre-create the tree: when the selected parent is itself a mod,
    # its overlay target is the tree root and must not already exist.
    batch_tree = install_tree or preview_tree

    totals = {
        "mods_total": len(roots), "mods_succeeded": 0, "mods_failed": 0, "mods_cancelled": 0,
        "file_count": 0, "ini_count": 0, "original_bytes": 0,
        "output_bytes": None if action == "analyze" else 0,
        "saved_bytes": None if action == "analyze" else 0,
        "saved_percent": None, "compressed_files": 0, "raw_fallback_files": 0,
        "compressed_input_bytes": 0, "compressed_stored_bytes": 0,
        "referenced_payload_stored_bytes": 0, "changed_files": 0,
    }
    remove_original_paths: list[str] = []
    mods: list[dict] = []

    def mod_output_path(source: Path, index: int) -> Path:
        assert batch_tree is not None
        if layout_root is not None:
            relative = source.relative_to(layout_root)
            # When the selected parent is itself one mod/Mods root, place its
            # contents directly in the output root instead of creating Mods/Mods.
            return batch_tree / relative if relative.parts else batch_tree
        return batch_tree / _safe_output_name(source, index)

    for index, source in enumerate(roots, start=1):
        row = {
            "index": index, "name": source.name or f"mod-{index}", "source": str(source),
            "action": action, "status": "pending", "file_count": 0, "ini_count": 0,
            "original_bytes": 0, "output_bytes": None, "saved_bytes": None,
            "saved_percent": None, "compressed_files": 0, "raw_fallback_files": 0,
            "diagnostics_count": 0, "diagnostics": [], "output": None, "error": None,
        }
        mods.append(row)
        if cancel_event is not None and cancel_event.is_set():
            row["status"] = "cancelled"
            row["error"] = "취소 요청으로 시작하지 않음"
            totals["mods_cancelled"] += 1
            if progress_callback:
                progress_callback(index, len(roots), str(source), "cancelled")
            continue

        try:
            if progress_callback:
                progress_callback(index, len(roots), str(source), "scanning")
            report: ScanReport = analyze_directory(
                source,
                hash_duplicates=hash_duplicates if action == "analyze" else False,
                path_progress_callback=(
                    (lambda relative: file_progress_callback(
                        index, len(roots), str(source), 0, 0, f"스캔: {relative}",
                    ))
                    if file_progress_callback else None
                ),
            )
            row.update({
                "file_count": report.file_count, "ini_count": report.ini_count,
                "original_bytes": report.total_bytes,
                "diagnostics_count": len(report.diagnostics),
                "diagnostics": report.diagnostics,
            })

            def report_file_progress(current_file: int, total_files: int, relative_path: str) -> None:
                if file_progress_callback:
                    file_progress_callback(
                        index, len(roots), str(source), current_file, total_files, relative_path,
                    )

            if action == "preview":
                from .zstd_preview import create_zstd_preview
                result = create_zstd_preview(
                    report, mod_output_path(source, index), level=level,
                    progress_callback=report_file_progress,
                )
                row.update({
                    "output": result["output"], "output_bytes": result["output_bytes"],
                    "saved_bytes": result["saved_bytes"], "saved_percent": result["saved_percent"],
                    "compressed_files": result["compressed_asset_files"],
                    "raw_fallback_files": result["raw_asset_files"],
                })
            elif action == "runtime":
                from .runtime_package import create_runtime_candidate
                result = create_runtime_candidate(
                    report, mod_output_path(source, index), level=level,
                    progress_callback=report_file_progress, overlay_only=True,
                )
                manifest = result["manifest"]
                manifest_dir = output_root / "manifests"
                manifest_dir.mkdir(exist_ok=True)
                manifest_path = manifest_dir / f"{_safe_output_name(source, index)}.runtime-manifest.json"
                manifest_path.write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8",
                )

                source_prefix = (
                    source.relative_to(layout_root)
                    if layout_root is not None
                    else Path(_safe_output_name(source, index))
                )
                for original_relative in manifest.get("source_files_to_remove", []):
                    prefixed = PurePosixPath(*source_prefix.parts) / PurePosixPath(original_relative)
                    remove_original_paths.append(prefixed.as_posix())

                mod_output = Path(result["output"])
                if result["output_bytes"] == 0:
                    shutil.rmtree(mod_output, ignore_errors=True)
                    output_value = None
                else:
                    output_value = result["output"]

                row.update({
                    "output": output_value, "output_bytes": result["output_bytes"],
                    "saved_bytes": result["saved_bytes"], "saved_percent": result["saved_percent"],
                    "compressed_files": result["compressed_files"],
                    "raw_fallback_files": (
                        result["raw_fallback_files"]
                        + result["unreferenced_payload_files_left_raw"]
                        + result["runtime_limit_fallback_files"]
                    ),
                    "compressed_input_bytes": result["compressed_input_bytes"],
                    "compressed_stored_bytes": result["compressed_stored_bytes"],
                    "referenced_payload_stored_bytes": result["static_ini_referenced_payload_stored_bytes"],
                    "changed_files": len(manifest.get("overlay_files", [])),
                    "manifest": str(manifest_path),
                    "source_files_to_remove": manifest.get("source_files_to_remove", []),
                })
            row["status"] = "success"
        except Exception as exc:
            # Keep going: one broken mod must not abort the remaining batch.
            row["status"] = "failed"
            row["error"] = f"{type(exc).__name__}: {exc}"

        if row["status"] == "success":
            totals["mods_succeeded"] += 1
            totals["file_count"] += row["file_count"]
            totals["ini_count"] += row["ini_count"]
            totals["original_bytes"] += row["original_bytes"]
            totals["compressed_files"] += row["compressed_files"]
            totals["raw_fallback_files"] += row["raw_fallback_files"]
            totals["compressed_input_bytes"] += row.get("compressed_input_bytes", 0)
            totals["compressed_stored_bytes"] += row.get("compressed_stored_bytes", 0)
            totals["referenced_payload_stored_bytes"] += row.get("referenced_payload_stored_bytes", 0)
            totals["changed_files"] += row.get("changed_files", 0)
            if row["output_bytes"] is not None:
                totals["output_bytes"] += row["output_bytes"]
                totals["saved_bytes"] += row["saved_bytes"] or 0
        else:
            totals["mods_failed"] += 1

        if progress_callback:
            progress_callback(index, len(roots), str(source), row["status"])

    if action == "runtime":
        assert install_tree is not None
        install_tree.mkdir(parents=True, exist_ok=True)
        totals["saved_percent"] = _percent(totals["saved_bytes"], totals["compressed_input_bytes"])
        remove_list = output_root / "remove-originals-after-testing.txt"
        remove_list.write_text(
            "원본 모드를 수정하지 않았습니다. 아래 파일은 해당 .zst 파일의 인게임 확인을 마친 뒤에만 삭제하세요.\n"
            + "".join(f"{item}\n" for item in sorted(set(remove_original_paths))),
            encoding="utf-8",
        )
    elif action == "preview":
        totals["saved_percent"] = _percent(totals["saved_bytes"], totals["original_bytes"])
    payload = {
        "schema_version": 1, "action": action,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "output_root": str(output_root),
        "install_tree": str(install_tree) if install_tree is not None else None,
        "preview_tree": str(preview_tree) if preview_tree is not None else None,
        "remove_originals_list": (
            str(output_root / "remove-originals-after-testing.txt") if action == "runtime" else None
        ),
        "layout_root": str(layout_root) if layout_root is not None else None,
        "summary": totals, "mods": mods,
    }
    json_path, csv_path = _write_reports(output_root, payload)
    payload["json_report"] = str(json_path)
    payload["csv_report"] = str(csv_path)
    return payload
