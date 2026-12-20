from __future__ import annotations

import os
import shutil
from pathlib import Path
from threading import Event
from typing import Callable

from .auto_optimize import AutoOptimizeError, optimize_mods_folder


_NON_MOD_INI_NAMES = {"desktop.ini", "thumbs.ini"}


def _contains_mod_ini(root: Path) -> bool:
    """Find a real mod INI anywhere inside the selected folder, without following symlinks."""
    for current_text, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(current_text)
        dirnames[:] = sorted(
            name for name in dirnames
            if not (current / name).is_symlink()
        )
        for filename in filenames:
            ini_path = current / filename
            if (
                ini_path.suffix.casefold() == ".ini"
                and ini_path.name.casefold() not in _NON_MOD_INI_NAMES
                and not ini_path.is_symlink()
                and ini_path.is_file()
            ):
                return True
    return False


def _new_candidate_path(root: Path) -> Path:
    """Choose a clean sibling directory without overwriting an existing result."""
    base = root.parent / f"{root.name}_Optimized"
    candidate = base
    suffix = 2
    while candidate.exists() or candidate.is_symlink():
        candidate = root.parent / f"{root.name}_Optimized_{suffix}"
        suffix += 1
    return candidate


def optimize_single_mod_folder(
    mod_root: Path | str,
    *,
    level: int = 19,
    max_depth: int = 32,
    progress_callback: Callable[[int, int, str, str], None] | None = None,
    file_progress_callback: Callable[[int, int, str, int, int, str], None] | None = None,
    cancel_event: Event | None = None,
) -> dict:
    """Optimize the selected folder and write only its finished contents beside it."""
    raw_root = Path(mod_root).expanduser()
    if raw_root.is_symlink():
        raise AutoOptimizeError("선택한 모드 폴더가 심볼릭 링크입니다.")

    root = raw_root.resolve(strict=True)
    if not root.is_dir():
        raise AutoOptimizeError(f"선택한 경로가 폴더가 아닙니다: {root}")
    if not _contains_mod_ini(root):
        raise AutoOptimizeError(
            "선택한 폴더와 하위 폴더에서 모드 INI 파일을 찾지 못했습니다.\n"
            "Mod.ini 등 실제 모드 설정 파일이 들어 있는 폴더를 선택해주세요."
        )

    # Keep the temporary work directory beside the selected folder. The final
    # optimized folder is moved out of it after all validation is complete.
    output_parent = root.parent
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

    batch = result["batch"]
    batch["selection_mode"] = "single_mod"
    batch["selected_mod"] = root.name

    temporary_output = Path(result["output_root"])
    if result["status"] != "candidate_ready":
        # Single-folder mode intentionally leaves no reports or wrapper folders
        # in the user's selected location when there is no usable output.
        shutil.rmtree(temporary_output, ignore_errors=True)
        batch["output_root"] = None
        batch["install_tree"] = None
        batch["remove_originals_list"] = None
        batch["removed_originals_list"] = None
        for mod in batch.get("mods", []):
            mod["output"] = None
            mod["manifest"] = None
        result["output_root"] = None
        result["candidate_mods"] = None
        return result

    candidate = _new_candidate_path(root)
    old_candidate = Path(result["candidate_mods"])
    if candidate.exists() or candidate.is_symlink():
        raise AutoOptimizeError(f"최적화 결과 폴더가 이미 있습니다: {candidate}")

    # The full candidate is already verified. Move only that directory out;
    # discard temporary overlays, manifests, reports and deployment backups.
    old_candidate.rename(candidate)
    shutil.rmtree(temporary_output, ignore_errors=False)

    result["output_root"] = str(candidate)
    result["candidate_mods"] = str(candidate)
    result["selected_mod_candidate"] = str(candidate)

    batch["output_root"] = str(candidate)
    batch["install_tree"] = str(candidate)
    batch["remove_originals_list"] = None
    batch["removed_originals_list"] = None
    for mod in batch.get("mods", []):
        if mod.get("status") == "success":
            mod["output"] = str(candidate)
        mod["manifest"] = None

    deployment = result.get("deployment")
    if deployment:
        deployment["target_root"] = str(candidate)
        deployment["batch_root"] = None
        deployment["backup_directory"] = None
        deployment["deployment_report"] = None

    return result
