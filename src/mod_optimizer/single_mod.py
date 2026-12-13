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
    """Create a standalone optimized copy of exactly one selected mod folder."""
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

    # Keep generated output outside the active Mods directory. A candidate
    # nested in Mods can be discovered as part of the live mod tree and does
    # not preserve the same folder layout as a separately installed mod.
    output_parent = root.parent
    for ancestor in (root, *root.parents):
        if ancestor.name.casefold() == "mods":
            output_parent = ancestor.parent
            break

    result = optimize_mods_folder(
        root,
        level=level,
        output_parent=output_parent,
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
        original_candidate = Path(result["candidate_mods"])
        candidate = output_root / root.name

        if candidate.exists() and candidate != original_candidate:
            base_name = f"{root.name}_optimized"
            candidate = output_root / base_name
            suffix = 2
            while candidate.exists():
                candidate = output_root / f"{base_name}_{suffix}"
                suffix += 1

        if original_candidate != candidate:
            original_candidate.rename(candidate)

        result["candidate_mods"] = str(candidate)
        batch["install_tree"] = str(candidate)

        for mod in batch.get("mods", []):
            if mod.get("status") == "success" and mod.get("output"):
                mod["output"] = str(candidate)

        deployment = result.get("deployment")
        if isinstance(deployment, dict):
            deployment["target_root"] = str(candidate)
            deployment_report = deployment.get("deployment_report")
            if deployment_report:
                report_path = Path(deployment_report)
                if report_path.is_file():
                    report_data = json.loads(report_path.read_text(encoding="utf-8"))
                    report_data["target_root"] = str(candidate)
                    _write_json(report_path, report_data)

        (output_root / "CANDIDATE_README.txt").write_text(
            "XXMI optimized single-mod candidate\n\n"
            f"Selected mod: {root.name}\n"
            "This folder is a complete copy of the selected mod.\n"
            "The original mod folder was not modified.\n"
            "Use only with the matching custom XXMI runtime that supports Zstandard.\n"
            "Test the candidate in an isolated setup before replacing the original mod.\n",
            encoding="utf-8",
        )

    _write_json(output_root / "batch-report.json", batch)
    return result
