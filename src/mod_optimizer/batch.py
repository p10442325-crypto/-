from __future__ import annotations

import json
import os
import re
import shutil
import traceback
from datetime import datetime
from pathlib import Path, PurePosixPath
from threading import Event
from typing import Callable, Iterable

from .analyzer import analyze_directory


class BatchError(RuntimeError):
    """Raised when the selected Mods tree cannot be processed safely."""


_NON_MOD_INI_NAMES = {"desktop.ini", "thumbs.ini"}


def _contains_ini(path: Path) -> bool:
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


def discover_mod_roots(parent: Path | str, *, max_depth: int = 32) -> list[Path]:
    """Find top-level mod folders under Mods without following symlink folders."""
    if max_depth < 1:
        raise ValueError("검색 깊이는 1 이상이어야 합니다.")

    raw_base = Path(parent).expanduser()
    if raw_base.is_symlink():
        raise BatchError("심볼릭 링크 경로에서는 모드 검색을 시작할 수 없습니다.")
    base = raw_base.resolve(strict=True)
    if not base.is_dir():
        raise NotADirectoryError(f"Mods 경로가 폴더가 아닙니다: {base}")
    if _contains_ini(base):
        return [base]

    candidates: list[Path] = []
    for current_text, dirnames, _filenames in os.walk(base, topdown=True, followlinks=False):
        current = Path(current_text)
        depth = len(current.relative_to(base).parts)
        dirnames[:] = sorted(
            name for name in dirnames
            if (
                depth < max_depth
                and not (current / name).is_symlink()
                and not re.search(r"_optimized(?:_\\d+)?$", name.casefold())
            )
        )
        if depth and _contains_ini(current):
            candidates.append(current.resolve(strict=True))
            # INIs in option subfolders belong to their parent mod.
            dirnames[:] = []

    candidates.sort(key=lambda item: item.as_posix().casefold())
    roots: list[Path] = []
    for candidate in candidates:
        if not any(root == candidate or root in candidate.parents for root in roots):
            roots.append(candidate)
    return roots


def _normalize_roots(paths: Iterable[Path | str]) -> list[Path]:
    roots: list[Path] = []
    seen: set[str] = set()
    for raw in paths:
        path = Path(raw).expanduser()
        if path.is_symlink():
            raise BatchError(f"심볼릭 링크 모드 폴더는 처리하지 않습니다: {path}")
        resolved = path.resolve(strict=True)
        key = os.path.normcase(str(resolved))
        if key not in seen:
            seen.add(key)
            roots.append(resolved)

    if not roots:
        raise BatchError("처리할 모드 폴더가 없습니다.")

    for index, path in enumerate(roots):
        for other in roots[index + 1:]:
            if path in other.parents or other in path.parents:
                raise BatchError(f"서로 겹치는 모드 폴더는 함께 처리할 수 없습니다: {path} / {other}")
    return roots


def _safe_output_name(path: Path, index: int) -> str:
    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", path.name).strip(" .") or "mod"
    return f"{index:03d}_{name}"


def _saved_percent(saved: int, original: int) -> float:
    return round(saved * 100 / original, 2) if original else 0.0


def run_batch(
    folders: Iterable[Path | str],
    output_dir: Path | str,
    *,
    level: int = 19,
    progress_callback: Callable[[int, int, str, str], None] | None = None,
    cancel_event: Event | None = None,
    source_parent: Path | str,
    file_progress_callback: Callable[[int, int, str, int, int, str], None] | None = None,
) -> dict:
    """Create per-mod delta overlays for the one-click full-tree workflow."""
    if not 1 <= level <= 22:
        raise ValueError("Zstandard 압축 레벨은 1~22 사이여야 합니다.")

    roots = _normalize_roots(folders)
    raw_output = Path(output_dir).expanduser()
    if raw_output.is_symlink():
        raise BatchError("배치 결과 폴더가 심볼릭 링크일 수 없습니다.")
    output_root = raw_output.resolve(strict=False)
    layout_raw = Path(source_parent).expanduser()
    if layout_raw.is_symlink():
        raise BatchError("원본 Mods 폴더가 심볼릭 링크일 수 없습니다.")
    layout_root = layout_raw.resolve(strict=True)
    if not layout_root.is_dir():
        raise NotADirectoryError(f"원본 Mods 경로가 폴더가 아닙니다: {layout_root}")
    if output_root.exists():
        raise FileExistsError(f"결과 폴더가 이미 있습니다: {output_root}")
    if output_root == layout_root or output_root in layout_root.parents or layout_root in output_root.parents:
        raise BatchError("결과 폴더와 원본 Mods 폴더는 서로 겹칠 수 없습니다.")

    for source in roots:
        try:
            source.relative_to(layout_root)
        except ValueError as exc:
            raise BatchError(f"모드 폴더가 원본 Mods 바깥에 있습니다: {source}") from exc

    output_root.parent.mkdir(parents=True, exist_ok=True)
    output_root.mkdir(parents=False, exist_ok=False)
    overlay_root = output_root / "Overlay"

    summary = {
        "mods_total": len(roots),
        "mods_succeeded": 0,
        "mods_failed": 0,
        "mods_cancelled": 0,
        "file_count": 0,
        "ini_count": 0,
        "original_bytes": 0,
        "output_bytes": 0,
        "saved_bytes": 0,
        "saved_percent": 0.0,
        "compressed_files": 0,
        "raw_fallback_files": 0,
        "compressed_input_bytes": 0,
        "compressed_stored_bytes": 0,
        "referenced_payload_stored_bytes": 0,
        "changed_files": 0,
    }
    rows: list[dict] = []
    remove_original_paths: list[str] = []

    for index, source in enumerate(roots, start=1):
        row = {
            "index": index,
            "name": source.name or f"mod-{index}",
            "source": str(source),
            "status": "pending",
            "file_count": 0,
            "ini_count": 0,
            "original_bytes": 0,
            "output_bytes": 0,
            "saved_bytes": 0,
            "saved_percent": 0.0,
            "compressed_files": 0,
            "raw_fallback_files": 0,
            "changed_files": 0,
            "manifest": None,
            "output": None,
            "error": None,
            "diagnostics": [],
        }
        rows.append(row)

        if cancel_event is not None and cancel_event.is_set():
            row["status"] = "cancelled"
            row["error"] = "사용자 취소"
            summary["mods_cancelled"] += 1
            if progress_callback:
                progress_callback(index, len(roots), str(source), "cancelled")
            continue

        try:
            if progress_callback:
                progress_callback(index, len(roots), str(source), "scanning")

            report = analyze_directory(
                source,
                path_progress_callback=(
                    (lambda relative: file_progress_callback(
                        index, len(roots), str(source), 0, 0, f"스캔: {relative}",
                    ))
                    if file_progress_callback else None
                ),
            )
            row.update({
                "file_count": report.file_count,
                "ini_count": report.ini_count,
                "original_bytes": report.total_bytes,
                "diagnostics": report.diagnostics,
            })

            def report_file_progress(current: int, total: int, relative: str) -> None:
                if file_progress_callback:
                    file_progress_callback(index, len(roots), str(source), current, total, relative)

            from .runtime_package import create_runtime_candidate

            relative_mod = source.relative_to(layout_root)
            output_mod = overlay_root.joinpath(*relative_mod.parts)
            result = create_runtime_candidate(
                report,
                output_mod,
                level=level,
                progress_callback=report_file_progress,
            )

            manifest = result["manifest"]
            manifest_dir = output_root / "manifests"
            manifest_dir.mkdir(exist_ok=True)
            manifest_path = manifest_dir / f"{_safe_output_name(source, index)}.manifest.json"
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2),
                encoding="utf-8"
            )

            relative_prefix = PurePosixPath(*relative_mod.parts)
            for original in manifest.get("source_files_to_remove", []):
                remove_original_paths.append((relative_prefix / PurePosixPath(original)).as_posix())

            output_value = result["output"]
            if result["output_bytes"] == 0:
                shutil.rmtree(output_value)
                output_value = None

            row.update({
                "status": "success",
                "output": output_value,
                "manifest": str(manifest_path),
                "output_bytes": result["output_bytes"],
                "saved_bytes": result["saved_bytes"],
                "saved_percent": result["saved_percent"],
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
                "source_files_to_remove": manifest.get("source_files_to_remove", []),
            })
            summary["mods_succeeded"] += 1
            summary["file_count"] += row["file_count"]
            summary["ini_count"] += row["ini_count"]
            summary["original_bytes"] += row["original_bytes"]
            summary["output_bytes"] += row["output_bytes"]
            summary["compressed_files"] += row["compressed_files"]
            summary["raw_fallback_files"] += row["raw_fallback_files"]
            summary["compressed_input_bytes"] += row["compressed_input_bytes"]
            summary["compressed_stored_bytes"] += row["compressed_stored_bytes"]
            summary["referenced_payload_stored_bytes"] += row["referenced_payload_stored_bytes"]
            summary["changed_files"] += row["changed_files"]

        except Exception as exc:
            row["status"] = "failed"
            row["error"] = f"{type(exc).__name__}: {exc}"
            row["traceback"] = traceback.format_exc()
            summary["mods_failed"] += 1

        if progress_callback:
            progress_callback(index, len(roots), str(source), row["status"])

    summary["saved_bytes"] = (
        summary["compressed_input_bytes"] - summary["referenced_payload_stored_bytes"]
    )
    summary["saved_percent"] = _saved_percent(
        summary["saved_bytes"],
        summary["compressed_input_bytes"],
    )

    (output_root / "remove-originals-after-testing.txt").write_text(
        "원본 Mods는 변경하지 않았습니다. 아래 파일은 압축 리소스를 게임에서 검증한 뒤에만 정리 후보로 고려하세요.\n"
        + "".join(f"{item}\n" for item in sorted(set(remove_original_paths))),
        encoding="utf-8",
    )

    batch = {
        "schema_version": 2,
        "action": "runtime",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "output_root": str(output_root),
        "install_tree": str(overlay_root),
        "remove_originals_list": str(output_root / "remove-originals-after-testing.txt"),
        "layout_root": str(layout_root),
        "summary": summary,
        "mods": rows,
    }
    (output_root / "batch-report.json").write_text(
        json.dumps(batch, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return batch
