from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import Callable

from .batch import discover_mod_roots, run_batch
from .overlay_install import install_runtime_overlay
from .ini_parser import parse_ini_filenames


class AutoOptimizeError(RuntimeError):
    """Raised when a Mods folder cannot be optimized automatically."""


def _new_output_root(mods_root: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = mods_root.parent / f"XXMI_Optimized_{stamp}"
    candidate = base
    suffix = 2
    while candidate.exists():
        candidate = mods_root.parent / f"XXMI_Optimized_{stamp}_{suffix}"
        suffix += 1
    return candidate


def _tree_shape(root: Path) -> dict[str, tuple]:
    """Inventory every relative directory, file size and symlink target."""
    inventory: dict[str, tuple] = {}
    for path in root.rglob("*"):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            inventory[relative] = ("symlink", path.readlink().as_posix())
        elif path.is_dir():
            inventory[relative] = ("directory",)
        elif path.is_file():
            inventory[relative] = ("file", path.stat().st_size)
    return inventory


def _verify_full_copy(source: Path, candidate: Path) -> None:
    source_shape = _tree_shape(source)
    candidate_shape = _tree_shape(candidate)
    if source_shape != candidate_shape:
        missing = sorted(set(source_shape) - set(candidate_shape))
        extra = sorted(set(candidate_shape) - set(source_shape))
        changed = sorted(
            key for key in set(source_shape) & set(candidate_shape)
            if source_shape[key] != candidate_shape[key]
        )
        details = []
        if missing:
            details.append("누락: " + ", ".join(missing[:8]))
        if extra:
            details.append("추가: " + ", ".join(extra[:8]))
        if changed:
            details.append("형식/크기 불일치: " + ", ".join(changed[:8]))
        raise AutoOptimizeError(
            "원본 Mods 폴더를 동일한 구조로 복사하지 못해 최적화를 중단했습니다. "
            + " / ".join(details)
        )


def _write_batch_report(output_root: Path, batch: dict) -> None:
    output_root.mkdir(parents=True, exist_ok=True)
    (output_root / "batch-report.json").write_text(
        json.dumps(batch, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def optimize_mods_folder(
    mods_root: Path | str,
    *,
    level: int = 19,
    max_depth: int = 32,
    progress_callback: Callable[[int, int, str, str], None] | None = None,
    file_progress_callback: Callable[[int, int, str, int, int, str], None] | None = None,
    cancel_event: Event | None = None,
) -> dict:
    """Build a complete, original-shaped optimized Mods copy without touching the input.

    The processor creates a temporary delta, copies the complete original tree,
    and applies only successful INI/.zst changes to that copy. The input Mods
    folder is never modified.
    """
    raw_root = Path(mods_root).expanduser()
    if raw_root.is_symlink():
        raise AutoOptimizeError("선택한 Mods 폴더가 심볼릭 링크입니다.")
    root = raw_root.resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(f"선택한 경로가 폴더가 아닙니다: {root}")

    # Earlier builds could rewrite INIs in the active Mods folder. Detect only
    # compressed resources that an INI already points to and whose raw source
    # is still present; unrelated .zst files are not a reason to stop.
    for ini_path in root.rglob("*.ini"):
        if ini_path.is_symlink() or not ini_path.is_file():
            continue
        references, _ = parse_ini_filenames(ini_path, root)
        for relative in references:
            compressed = root.joinpath(*Path(relative).parts)
            original = compressed.with_suffix("")
            if compressed.suffix.casefold() == ".zst" and original.is_file():
                raise AutoOptimizeError(
                    "INI가 이미 압축 리소스를 가리키고 원본도 남아 있습니다: "
                    f"{relative}\n"
                    "이 Mods 폴더는 이전 실험 버전에서 변경되었을 수 있습니다. "
                    "먼저 깨끗한 원본 Mods 백업으로 복원한 뒤 실행해주세요."
                )

    roots = discover_mod_roots(root, max_depth=max_depth)
    if not roots:
        raise AutoOptimizeError(
            "선택한 폴더 안에서 실제 모드 INI를 찾지 못했습니다. "
            "게임의 Mods 폴더를 선택했는지, 모드가 압축 파일 안에 있지 않은지 확인해주세요."
        )

    output_root = _new_output_root(root)
    batch = run_batch(
        roots,
        output_root,
        level=level,
        progress_callback=progress_callback,
        cancel_event=cancel_event,
        source_parent=root,
        file_progress_callback=file_progress_callback,
    )
    summary = batch["summary"]

    if (
        summary["mods_failed"] > 0
        or summary["mods_cancelled"] > 0
        or summary["mods_succeeded"] != summary["mods_total"]
        or (cancel_event is not None and cancel_event.is_set())
    ):
        shutil.rmtree(output_root / "Overlay", ignore_errors=True)
        shutil.rmtree(output_root / "manifests", ignore_errors=True)
        (output_root / "remove-originals-after-testing.txt").unlink(missing_ok=True)
        batch["install_tree"] = None
        batch["remove_originals_list"] = None
        for mod in batch["mods"]:
            mod["output"] = None
            mod["manifest"] = None
        _write_batch_report(output_root, batch)
        return {
            "status": "incomplete",
            "mods_root": str(root),
            "output_root": str(output_root),
            "batch": batch,
            "candidate_mods": None,
            "deployment": None,
        }

    if summary["changed_files"] <= 0:
        shutil.rmtree(output_root / "Overlay", ignore_errors=True)
        shutil.rmtree(output_root / "manifests", ignore_errors=True)
        (output_root / "remove-originals-after-testing.txt").unlink(missing_ok=True)
        batch["install_tree"] = None
        batch["remove_originals_list"] = None
        for mod in batch["mods"]:
            mod["output"] = None
            mod["manifest"] = None
        _write_batch_report(output_root, batch)
        return {
            "status": "no_changes",
            "mods_root": str(root),
            "output_root": str(output_root),
            "batch": batch,
            "candidate_mods": None,
            "deployment": None,
        }

    candidate = output_root / "Mods"
    overlay = output_root / "Overlay"
    try:
        if progress_callback:
            progress_callback(0, 1, str(root), "copying_original_tree")
        # Keep all original folders, files, names, casing and metadata. Symlinks
        # are copied as links rather than followed into external locations.
        shutil.copytree(root, candidate, symlinks=True, copy_function=shutil.copy2)
        _verify_full_copy(root, candidate)

        if progress_callback:
            progress_callback(0, 1, str(candidate), "applying_changes_to_copy")
        deployment = install_runtime_overlay(
            output_root,
            candidate,
            progress_callback=(
                (lambda current, total, relative: progress_callback(
                    current, total, relative, "updating_candidate",
                ))
                if progress_callback else None
            ),
        )

        # The finished Mods folder is now a full tree, not a delta overlay.
        # Keep the compact manifests/reports, but remove the temporary overlay.
        shutil.rmtree(overlay, ignore_errors=False)
        batch["install_tree"] = str(candidate)
        for mod in batch["mods"]:
            if mod.get("status") != "success" or not mod.get("output"):
                continue
            source_mod = Path(mod["source"])
            relative = source_mod.relative_to(root)
            mod["output"] = str(candidate.joinpath(*relative.parts))
        _write_batch_report(output_root, batch)

        readme = (
            "XXMI optimized Mods candidate\n\n"
            "This is a complete copy of the selected original Mods folder.\n"
            "The original Mods folder was not modified.\n"
            "All original files and relative folder paths are preserved. New .zst files\n"
            "and rewritten INI files are added only inside this copy.\n\n"
            "Use only with the matching custom XXMI runtime that supports Zstandard.\n"
            "Test this candidate before replacing your original Mods folder.\n"
        )
        (output_root / "CANDIDATE_README.txt").write_text(readme, encoding="utf-8")

    except Exception:
        shutil.rmtree(candidate, ignore_errors=True)
        shutil.rmtree(overlay, ignore_errors=True)
        for backup in output_root.glob("deployment-backup_*"):
            shutil.rmtree(backup, ignore_errors=True)
        (output_root / "deployment-report.json").unlink(missing_ok=True)
        raise

    return {
        "status": "candidate_ready",
        "mods_root": str(root),
        "output_root": str(output_root),
        "candidate_mods": str(candidate),
        "batch": batch,
        "deployment": deployment,
    }
