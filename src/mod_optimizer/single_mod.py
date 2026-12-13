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
    """Copy the containing Mods tree while optimizing exactly one selected mod."""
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

    # Use the nearest containing Mods tree as the package root and process
    # only the selected mod. This preserves sibling/shared files and the
    # original relative directory context for INI references such as ..\\Shared\\x.buf.
    mods_root = next(
        (
            ancestor
            for ancestor in (root, *root.parents)
            if ancestor.name.casefold() == "mods"
        ),
        root,
    )
    relative_mod = root.relative_to(mods_root)

    result = optimize_mods_folder(
        mods_root,
        level=level,
        output_parent=mods_root.parent,
        selected_mods=[root],
        max_depth=max_depth,
        progress_callback=progress_callback,
        file_progress_callback=file_progress_callback,
        cancel_event=cancel_event,
    )

    output_root = Path(result["output_root"])
    batch = result["batch"]
    selected_label = relative_mod.as_posix() if relative_mod.parts else root.name
    batch["selection_mode"] = "single_mod"
    batch["selected_mod"] = selected_label

    if result["status"] == "candidate_ready":
        candidate = Path(result["candidate_mods"])
        selected_candidate = candidate.joinpath(*relative_mod.parts)
        if not selected_candidate.is_dir():
            raise AutoOptimizeError(
                f"최적화 복사본에서 선택한 모드를 찾지 못했습니다: {selected_candidate}"
            )
        result["selected_mod_candidate"] = str(selected_candidate)

        preservation_note = (
            "Only the selected mod folder was copied. Resources outside it are not included.\n"
            if mods_root == root
            else (
                "The complete original Mods tree was copied. Only the selected mod was "
                "optimized; sibling mods and shared resources were left unchanged.\n"
            )
        )
        (output_root / "CANDIDATE_README.txt").write_text(
            "XXMI single-mod optimized candidate\n\n"
            f"Selected mod: {selected_label}\n"
            + preservation_note
            + "The original source folder was not modified.\n"
            + "Use this Mods folder as a replacement for the active Mods folder; do not nest it as Mods/Mods.\n"
            + "Keep the relative folder structure so parent-relative and shared resource paths continue to resolve.\n"
            + "Use only with the matching custom XXMI runtime that supports Zstandard.\n",
            encoding="utf-8",
        )

    _write_json(output_root / "batch-report.json", batch)
    return result
