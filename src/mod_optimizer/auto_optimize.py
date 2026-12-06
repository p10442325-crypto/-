from __future__ import annotations

from datetime import datetime
from pathlib import Path
from threading import Event
from typing import Callable

from .batch import discover_mod_roots, run_batch
from .overlay_install import install_runtime_overlay


class AutoOptimizeError(RuntimeError):
    """Raised when a Mods folder cannot be optimized automatically."""


def _new_output_root(mods_root: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = mods_root.parent / f"XXMI_Auto_Optimize_{stamp}"
    candidate = base
    suffix = 2
    while candidate.exists():
        candidate = mods_root.parent / f"XXMI_Auto_Optimize_{stamp}_{suffix}"
        suffix += 1
    return candidate


def optimize_mods_folder(
    mods_root: Path | str,
    *,
    level: int = 19,
    max_depth: int = 32,
    progress_callback: Callable[[int, int, str, str], None] | None = None,
    file_progress_callback: Callable[[int, int, str, int, int, str], None] | None = None,
    cancel_event: Event | None = None,
) -> dict:
    """Discover every mod under one Mods folder, build overlays, and safely install them.

    Results and backups are written beside the selected Mods folder. Installation
    targets that same folder, so users do not need to select a second destination.
    If any discovered mod fails or is cancelled, nothing is installed.
    """
    raw_root = Path(mods_root).expanduser()
    if raw_root.is_symlink():
        raise AutoOptimizeError("선택한 Mods 폴더가 심볼릭 링크입니다.")
    root = raw_root.resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(f"선택한 경로가 폴더가 아닙니다: {root}")

    roots = discover_mod_roots(root, max_depth=max_depth)
    if not roots:
        raise AutoOptimizeError(
            "선택한 폴더 안에서 INI가 있는 모드 폴더를 찾지 못했습니다. "
            "게임의 Mods 폴더 자체를 선택했는지 확인해주세요."
        )

    output_root = _new_output_root(root)
    batch = run_batch(
        roots,
        output_root,
        action="runtime",
        level=level,
        hash_duplicates=False,
        progress_callback=progress_callback,
        cancel_event=cancel_event,
        source_parent=root,
        file_progress_callback=file_progress_callback,
    )
    summary = batch["summary"]

    # Avoid deploying only part of a Mods tree. A single failed or cancelled
    # mod leaves the selected Mods folder completely untouched.
    if (
        summary["mods_failed"] > 0
        or summary["mods_cancelled"] > 0
        or summary["mods_succeeded"] != summary["mods_total"]
    ):
        return {
            "status": "incomplete",
            "mods_root": str(root),
            "output_root": str(output_root),
            "batch": batch,
            "deployment": None,
        }

    if summary["changed_files"] <= 0:
        return {
            "status": "no_changes",
            "mods_root": str(root),
            "output_root": str(output_root),
            "batch": batch,
            "deployment": None,
        }

    deployment = install_runtime_overlay(
        output_root,
        root,
        progress_callback=(
            (lambda current, total, relative: progress_callback(
                current, total, relative, "installing",
            ))
            if progress_callback else None
        ),
    )
    return {
        "status": "installed",
        "mods_root": str(root),
        "output_root": str(output_root),
        "batch": batch,
        "deployment": deployment,
    }
