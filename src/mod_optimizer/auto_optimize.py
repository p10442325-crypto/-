from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from threading import Event
from typing import Callable, Iterable

from .batch import discover_mod_roots, run_batch
from .overlay_install import install_runtime_overlay
from .ini_parser import parse_ini_filenames, repair_dangling_zstd_references


class AutoOptimizeError(RuntimeError):
    """Raised when a Mods folder cannot be optimized automatically."""


def _new_output_root(
    mods_root: Path,
    output_parent: Path | None = None,
) -> Path:
    parent = output_parent if output_parent is not None else mods_root.parent
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = parent / f"XXMI_Optimized_{stamp}"
    candidate = base
    suffix = 2
    while candidate.exists():
        candidate = parent / f"XXMI_Optimized_{stamp}_{suffix}"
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



def _safe_candidate_relative(value: str) -> PurePosixPath:
    if not isinstance(value, str) or not value.strip():
        raise AutoOptimizeError("압축 원본 목록에 빈 경로가 있습니다.")
    normalized = value.replace("\\", "/")
    posix = PurePosixPath(normalized)
    windows = PureWindowsPath(value)
    if (
        posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or ":" in normalized
        or any(part in {"", ".", ".."} for part in normalized.split("/"))
    ):
        raise AutoOptimizeError(f"압축 원본 목록에 안전하지 않은 경로가 있습니다: {value}")
    if posix.suffix.casefold() not in {".dds", ".buf", ".ib", ".vb"}:
        raise AutoOptimizeError(f"압축 대상 확장자가 아닙니다: {value}")
    return posix


def _remove_replaced_originals(
    batch: dict,
    mods_root: Path,
    candidate: Path,
    deployment: dict,
) -> list[str]:
    """Remove only raw payloads whose verified .zst replacement and INI rewrite were installed."""
    installed = {
        str(value).replace("\\", "/").casefold()
        for value in deployment.get("installed_files", [])
    }
    removed: list[str] = []
    candidate_root = candidate.resolve(strict=True)

    for mod in batch.get("mods", []):
        if mod.get("status") != "success" or not mod.get("manifest"):
            continue

        try:
            source_mod = Path(mod["source"]).resolve(strict=True)
            relative_mod = source_mod.relative_to(mods_root)
        except (KeyError, OSError, ValueError) as exc:
            raise AutoOptimizeError(
                f"원본 모드의 상대 경로를 확인하지 못했습니다: {mod.get('source')}"
            ) from exc

        candidate_mod = candidate.joinpath(*relative_mod.parts)
        if candidate_mod.is_symlink() or not candidate_mod.is_dir():
            raise AutoOptimizeError(f"최적화 복사본의 모드 폴더가 없습니다: {candidate_mod}")
        candidate_mod = candidate_mod.resolve(strict=True)
        try:
            candidate_mod.relative_to(candidate_root)
        except ValueError as exc:
            raise AutoOptimizeError(f"모드 경로가 최적화 복사본 밖으로 나갑니다: {candidate_mod}") from exc

        manifest_path = Path(mod["manifest"])
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AutoOptimizeError(f"모드 매니페스트를 읽지 못했습니다: {manifest_path}: {exc}") from exc

        source_values = manifest.get("source_files_to_remove", [])
        if not isinstance(source_values, list):
            raise AutoOptimizeError(f"압축 원본 목록 형식이 잘못되었습니다: {manifest_path.name}")

        rewritten_references: set[str] = set()
        for ini_entry in manifest.get("ini_files", []):
            for reference in ini_entry.get("rewritten_references", []):
                rewritten_references.add(str(reference).replace("\\", "/").casefold())

        overlay_files = {
            str(value).replace("\\", "/").casefold()
            for value in manifest.get("overlay_files", [])
        }

        for value in source_values:
            raw_relative = _safe_candidate_relative(value)
            raw_key = raw_relative.as_posix().casefold()
            compressed_relative = PurePosixPath(raw_relative.as_posix() + ".zst")
            compressed_key = compressed_relative.as_posix().casefold()
            prefix = PurePosixPath(*relative_mod.parts)
            full_label = (prefix / raw_relative).as_posix() if relative_mod.parts else raw_relative.as_posix()
            compressed_label = (
                (prefix / compressed_relative).as_posix()
                if relative_mod.parts else compressed_relative.as_posix()
            )

            if compressed_key not in overlay_files or compressed_label.casefold() not in installed:
                raise AutoOptimizeError(
                    f"압축 파일이 최적화 복사본에 설치되지 않아 원본을 유지합니다: {compressed_label}"
                )
            if raw_key not in rewritten_references:
                raise AutoOptimizeError(
                    f"INI 변경이 확인되지 않아 원본을 유지합니다: {full_label}"
                )

            raw_path = candidate_mod.joinpath(*raw_relative.parts)
            compressed_path = candidate_mod.joinpath(*compressed_relative.parts)
            if raw_path.is_symlink() or compressed_path.is_symlink():
                raise AutoOptimizeError(f"심볼릭 링크 리소스는 삭제하지 않습니다: {full_label}")
            try:
                resolved_raw = raw_path.resolve(strict=True)
                resolved_compressed = compressed_path.resolve(strict=True)
                resolved_raw.relative_to(candidate_mod)
                resolved_compressed.relative_to(candidate_mod)
            except (OSError, ValueError) as exc:
                raise AutoOptimizeError(f"압축 리소스 경로를 확인하지 못했습니다: {full_label}") from exc

            if not resolved_raw.is_file() or not resolved_compressed.is_file():
                raise AutoOptimizeError(f"압축 전후 파일을 확인하지 못했습니다: {full_label}")
            if resolved_compressed.stat().st_size >= resolved_raw.stat().st_size:
                raise AutoOptimizeError(f"압축 파일이 원본보다 작지 않아 삭제를 중단합니다: {full_label}")

            resolved_raw.unlink()
            removed.append(full_label)

    deployment["removed_original_files"] = sorted(removed)
    deployment["removed_original_count"] = len(removed)
    return sorted(removed)

def optimize_mods_folder(
    mods_root: Path | str,
    *,
    level: int = 19,
    max_depth: int = 32,
    progress_callback: Callable[[int, int, str, str], None] | None = None,
    file_progress_callback: Callable[[int, int, str, int, int, str], None] | None = None,
    cancel_event: Event | None = None,
    output_parent: Path | str | None = None,
    selected_mods: Iterable[Path | str] | None = None,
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

    discovered_roots = discover_mod_roots(root, max_depth=max_depth)
    if selected_mods is None:
        roots = discovered_roots
    else:
        discovered_keys = {path.resolve(strict=True) for path in discovered_roots}
        roots = []
        seen: set[Path] = set()
        for selected in selected_mods:
            raw_selected = Path(selected).expanduser()
            if raw_selected.is_symlink():
                raise AutoOptimizeError(
                    f"선택한 모드 폴더가 심볼릭 링크입니다: {raw_selected}"
                )
            selected_root = raw_selected.resolve(strict=True)
            try:
                selected_root.relative_to(root)
            except ValueError as exc:
                raise AutoOptimizeError(
                    f"선택한 모드가 Mods 폴더 바깥에 있습니다: {selected_root}"
                ) from exc
            nested_ini_found = (
                selected_root == root
                and any(
                    path.is_file()
                    and not path.is_symlink()
                    and path.suffix.casefold() == ".ini"
                    and path.name.casefold() not in {"desktop.ini", "thumbs.ini"}
                    for path in selected_root.rglob("*")
                )
            )
            if selected_root not in discovered_keys and not nested_ini_found:
                raise AutoOptimizeError(
                    f"선택한 경로를 독립된 모드 폴더로 확인하지 못했습니다: {selected_root}"
                )
            if selected_root not in seen:
                roots.append(selected_root)
                seen.add(selected_root)

    if not roots:
        raise AutoOptimizeError(
            "선택한 폴더 안에서 실제 모드 INI를 찾지 못했습니다. "
            "게임의 Mods 폴더를 선택했는지, 모드가 압축 파일 안에 있지 않은지 확인해주세요."
        )

    # A full run checks every INI in the tree. A single-mod run checks only
    # INIs belonging to the selected mod, but resolves their paths against the
    # complete Mods root so parent-relative shared resources are still seen.
    stale_scan_roots = [root] if selected_mods is None else roots
    for scan_root in stale_scan_roots:
        for ini_path in scan_root.rglob("*.ini"):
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

    resolved_output_parent = (
        Path(output_parent).expanduser().resolve(strict=True)
        if output_parent is not None
        else root.parent
    )
    if root == resolved_output_parent or root in resolved_output_parent.parents:
        raise AutoOptimizeError(
            "결과 폴더를 원본 모드 폴더 내부에 만들 수 없습니다."
        )

    output_root = _new_output_root(root, resolved_output_parent)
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

        # Keep the compressed replacement, not two copies of the same payload.
        # Remove only originals with an installed .zst and a confirmed INI rewrite.
        removed_originals = _remove_replaced_originals(batch, root, candidate, deployment)
        repaired = {}
        for ini_path in candidate.rglob("*.ini"):
            if ini_path.is_symlink() or not ini_path.is_file():
                continue
            count = repair_dangling_zstd_references(ini_path, candidate)
            if count:
                repaired[ini_path.relative_to(candidate).as_posix()] = count
        deployment["repaired_references"] = repaired
        batch["summary"]["original_files_removed"] = len(removed_originals)
        batch["remove_originals_list"] = None
        if removed_originals:
            removed_list = output_root / "removed-originals-from-candidate.txt"
            removed_list.write_text(
                "아래 파일은 최적화 복사본에서 압축 파일로 대체한 뒤 제거했습니다.\n"
                "원본 Mods 폴더의 파일은 삭제하거나 수정하지 않았습니다.\n\n"
                + "".join(f"{item}\n" for item in removed_originals),
                encoding="utf-8",
            )
            batch["removed_originals_list"] = str(removed_list)
        else:
            batch["removed_originals_list"] = None

        # Include raw-file removals in the deployment record.
        Path(deployment["deployment_report"]).write_text(
            json.dumps(deployment, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (output_root / "remove-originals-after-testing.txt").unlink(missing_ok=True)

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
            "Unchanged assets and relative folder paths are preserved. Successfully compressed\n"
            "payload originals are removed from this copy after the .zst files and INI edits\n"
            "are verified. The original Mods folder is never modified.\n\n"
            "Use only with the matching custom XXMI runtime that supports Zstandard.\n"
            "Some dynamic references may not be detected; test this candidate before use.\n"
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
