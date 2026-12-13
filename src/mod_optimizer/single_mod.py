from __future__ import annotations

import json
from pathlib import Path
from threading import Event
from typing import Callable

from .auto_optimize import AutoOptimizeError, optimize_mods_folder


def _is_mod_root(path: Path) -> bool:
    ignored = {"desktop.ini", "thumbs.ini"}
    try:
        return any(
            child.is_file()
            and not child.is_symlink()
            and child.suffix.casefold() == ".ini"
            and child.name.casefold() not in ignored
            for child in path.iterdir()
        )
    except OSError:
        return False


def _write_json(path: Path, value: dict) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def optimize_single_mod_folder(
    mod_root: Path | str,
    *,
    level: int = 19,
    max_depth: int = 32,
    progress_callback: Callable[[int, int, str, str], None] | None = None,
    file_progress_callback: Callable[[int, int, str, int, int, str], None] | None = None,
    cancel_event: Event | None = None,
) -> dict:
    """Copy and optimize only the selected mod folder, without its parents or siblings."""
    raw_root = Path(mod_root).expanduser()
    if raw_root.is_symlink():
        raise AutoOptimizeError("선택한 모드 폴더가 심볼릭 링크입니다.")

    root = raw_root.resolve(strict=True)
    if not root.is_dir():
        raise AutoOptimizeError(f"선택한 경로가 폴더가 아닙니다: {root}")
    if not _is_mod_root(root):
        raise AutoOptimizeError(
            "선택한 폴더 바로 아래에서 모드 INI 파일을 찾지 못했습니다.\n"
            "Mod.ini 등 모드 INI 파일이 들어 있는 폴더를 선택해주세요."
        )

    enclosing_mods = next(
        (ancestor for ancestor in root.parents if ancestor.name.casefold() == "mods"),
        None,
    )
    output_parent = enclosing_mods.parent if enclosing_mods else root.parent

    result = optimize_mods_folder(
        root,
        level=level,
        output_parent=output_parent,
        selected_mods=[root],
        max_depth=max_depth,
        progress_callback=progress_callback,
        file_progress_callback=file_progress_callback,
        cancel_event=cancel_event,
    )

    output_root = Path(result["output_root"])
    batch = result["batch"]
    batch["selection_mode"] = "single_mod"
    batch["selected_mod"] = root.name

    if result["status"] == "candidate_ready":
        old_candidate = Path(result["candidate_mods"])
        candidate = output_root / root.name
        if old_candidate != candidate:
            if candidate.exists():
                raise AutoOptimizeError(f"단일 모드 결과 폴더가 이미 존재합니다: {candidate}")
            old_candidate.rename(candidate)

        result["candidate_mods"] = str(candidate)
        result["selected_mod_candidate"] = str(candidate)
        batch["install_tree"] = str(candidate)
        for mod in batch.get("mods", []):
            if mod.get("status") == "success" and mod.get("output"):
                mod["output"] = str(candidate)

        deployment = result.get("deployment")
        if deployment:
            deployment["target_root"] = str(candidate)
            deployment_path = Path(deployment["deployment_report"])
            deployment_path.write_text(
                json.dumps(deployment, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        (output_root / "CANDIDATE_README.txt").write_text(
            "XXMI single-mod optimized candidate\n\n"
            f"Selected mod: {root.name}\n"
            "Only the selected mod folder was copied. Parent folders, sibling mods, "
            "and resources outside this folder are not included.\n"
            "Replace only the selected mod folder at its original location. Keep its "
            "original parent and sibling folders in place so external relative paths "
            "can still resolve.\n"
            "The original source folder was not modified.\n"
            "Use only with the matching custom XXMI runtime that supports Zstandard.\n",
            encoding="utf-8",
        )

    _write_json(output_root / "batch-report.json", batch)
    return result
