from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable


class OverlayInstallError(RuntimeError):
    """Raised when a runtime overlay cannot be installed safely."""


def _safe_relative_path(value: str, description: str) -> PurePosixPath:
    if not isinstance(value, str) or not value.strip():
        raise OverlayInstallError(f"{description}: 빈 경로입니다.")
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
        raise OverlayInstallError(f"{description}: 안전하지 않은 상대 경로입니다: {value}")
    return posix


def _case_insensitive_existing_path(base: Path, relative: PurePosixPath) -> Path | None:
    current = base
    for part in relative.parts:
        if not current.is_dir():
            return None

        candidate = current / part
        if not candidate.exists():
            try:
                candidate = next(
                    (item for item in current.iterdir() if item.name.casefold() == part.casefold()),
                    candidate,
                )
            except OSError as exc:
                raise OverlayInstallError(f"대상 폴더를 읽을 수 없습니다: {current}: {exc}") from exc

        if not candidate.exists():
            return None
        if candidate.is_symlink():
            raise OverlayInstallError(f"심볼릭 링크 경로는 설치할 수 없습니다: {candidate}")
        current = candidate

    return current


def _target_for_write(base: Path, relative: PurePosixPath) -> Path:
    parent_relative = PurePosixPath(*relative.parts[:-1]) if len(relative.parts) > 1 else PurePosixPath(".")
    parent = base if str(parent_relative) == "." else _case_insensitive_existing_path(base, parent_relative)
    if parent is None or not parent.is_dir():
        raise OverlayInstallError(
            f"대상 모드에 필요한 폴더가 없습니다: {parent_relative.as_posix()}"
        )

    existing = _case_insensitive_existing_path(base, relative)
    if existing is not None:
        if not existing.is_file():
            raise OverlayInstallError(f"파일 대상이 아닙니다: {existing}")
        return existing
    return parent / relative.parts[-1]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def install_runtime_overlay(
    batch_root: Path | str,
    target_root: Path | str,
    *,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> dict:
    """Preflight and merge a delta overlay without replacing existing mod folders.

    Every statically referenced file not present in the overlay must already
    exist in the destination. Changed INIs are backed up before replacement.
    Any copy/verification failure rolls back the files written by this call.
    """
    raw_batch = Path(batch_root).expanduser()
    if raw_batch.is_symlink():
        raise OverlayInstallError("배치 결과 폴더가 심볼릭 링크일 수 없습니다.")
    batch = raw_batch.resolve(strict=True)
    if not batch.is_dir():
        raise NotADirectoryError(f"배치 결과 경로가 폴더가 아닙니다: {batch}")

    raw_target = Path(target_root).expanduser()
    if raw_target.is_symlink():
        raise OverlayInstallError("설치 대상 폴더가 심볼릭 링크일 수 없습니다.")
    target = raw_target.resolve(strict=True)
    if not target.is_dir():
        raise NotADirectoryError(f"설치 대상 경로가 폴더가 아닙니다: {target}")

    report_path = batch / "batch-report.json"
    if not report_path.is_file():
        raise OverlayInstallError("batch-report.json을 찾지 못했습니다. 런타임 배치 결과 폴더를 선택해주세요.")

    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise OverlayInstallError(f"배치 보고서를 읽지 못했습니다: {exc}") from exc

    if report.get("action") != "runtime":
        raise OverlayInstallError("선택한 배치 결과는 runtime 작업이 아닙니다.")

    layout_value = report.get("layout_root")
    if not layout_value:
        raise OverlayInstallError(
            "원본 폴더 구조 기준(layout_root)이 보고서에 없습니다. "
            "새 버전에서 상위 폴더를 선택해 런타임 배치를 다시 만들어주세요."
        )
    layout_root = Path(layout_value)

    install_tree_value = report.get("install_tree")
    install_tree = Path(install_tree_value) if install_tree_value else batch / "Mods"
    if install_tree.is_symlink():
        raise OverlayInstallError("배치 변경분 폴더가 심볼릭 링크일 수 없습니다.")
    try:
        install_tree = install_tree.resolve(strict=True)
        install_tree.relative_to(batch)
    except (OSError, ValueError) as exc:
        raise OverlayInstallError("배치 변경분 폴더가 결과 폴더 바깥에 있거나 존재하지 않습니다.") from exc
    if not install_tree.is_dir():
        raise OverlayInstallError("배치 결과의 변경분 폴더를 찾지 못했습니다.")

    operations: list[tuple[Path, Path, str]] = []
    required_checked = 0
    missing: list[str] = []
    seen_destinations: set[str] = set()

    for mod in report.get("mods", []):
        if mod.get("status") != "success" or not mod.get("output"):
            continue

        try:
            source_mod = Path(mod["source"])
            relative_mod = source_mod.relative_to(layout_root)
        except (KeyError, ValueError) as exc:
            raise OverlayInstallError(
                f"원본 모드 경로가 배치 기준 폴더 밖에 있어 안전하게 연결할 수 없습니다: {mod.get('source')}"
            ) from exc

        relative_mod_posix = PurePosixPath(*relative_mod.parts)
        if any(part in {"", ".", ".."} for part in relative_mod.parts):
            raise OverlayInstallError(f"안전하지 않은 모드 상대 경로입니다: {relative_mod}")

        overlay_mod_raw = Path(mod["output"])
        if overlay_mod_raw.is_symlink():
            raise OverlayInstallError(f"배치 출력 모드 폴더가 심볼릭 링크입니다: {overlay_mod_raw}")
        overlay_mod = overlay_mod_raw.resolve(strict=True)
        try:
            overlay_relative = overlay_mod.relative_to(install_tree.resolve(strict=True))
        except ValueError as exc:
            raise OverlayInstallError(f"모드 출력이 배치 Mods 폴더 밖에 있습니다: {overlay_mod}") from exc
        if tuple(overlay_relative.parts) != tuple(relative_mod.parts):
            raise OverlayInstallError(
                "배치 출력의 폴더 구조가 원본 모드 구조와 일치하지 않습니다: "
                f"{overlay_relative} / {relative_mod}"
            )

        manifest_value = mod.get("manifest")
        if not manifest_value:
            raise OverlayInstallError(f"런타임 매니페스트 경로가 없습니다: {mod.get('name', '모드')}")
        manifest_path = Path(manifest_value)
        if manifest_path.is_symlink():
            raise OverlayInstallError(f"매니페스트가 심볼릭 링크입니다: {manifest_path}")
        try:
            manifest_path.resolve(strict=True).relative_to((batch / "manifests").resolve(strict=True))
        except (OSError, ValueError) as exc:
            raise OverlayInstallError(f"매니페스트가 배치 결과의 manifests 폴더 밖에 있습니다: {manifest_path}") from exc
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise OverlayInstallError(f"매니페스트를 읽지 못했습니다: {manifest_path}: {exc}") from exc

        if manifest.get("package_mode") != "delta_overlay" or not manifest.get("overlay_only"):
            raise OverlayInstallError(f"델타 오버레이가 아닌 매니페스트입니다: {manifest_path.name}")
        if not isinstance(manifest.get("required_existing_files"), list):
            raise OverlayInstallError(
                f"{manifest_path.name}에 기존 파일 사전 검사 정보가 없습니다. "
                "새 버전으로 런타임 배치를 다시 만들어주세요."
            )

        target_mod_raw = target.joinpath(*relative_mod.parts)
        if target_mod_raw.is_symlink():
            raise OverlayInstallError(f"대상 모드 폴더가 심볼릭 링크입니다: {target_mod_raw}")
        target_mod = target_mod_raw.resolve(strict=False)
        try:
            target_mod.relative_to(target)
        except ValueError as exc:
            raise OverlayInstallError(f"설치 대상 모드 경로가 대상 폴더 밖으로 나갑니다: {target_mod}") from exc
        if not target_mod.is_dir():
            missing.append(f"{relative_mod.as_posix() or '.'}/ (모드 폴더 없음)")
            continue

        # These are referenced non-compressed resources (PNG, raw fallbacks,
        # etc.) that must stay in the existing mod folder after the overlay.
        for required_value in manifest["required_existing_files"]:
            required = _safe_relative_path(required_value, "기존 리소스")
            required_checked += 1
            existing = _case_insensitive_existing_path(target_mod, required)
            if existing is None or not existing.is_file():
                missing.append(f"{(relative_mod_posix / required).as_posix()}")

        overlay_files = manifest.get("overlay_files")
        if not isinstance(overlay_files, list):
            raise OverlayInstallError(f"{manifest_path.name}의 overlay_files 형식이 잘못되었습니다.")

        for overlay_value in overlay_files:
            relative_file = _safe_relative_path(overlay_value, "변경 파일")
            source_file = overlay_mod.joinpath(*relative_file.parts)
            if source_file.is_symlink() or not source_file.is_file():
                raise OverlayInstallError(f"배치 변경 파일을 찾지 못했습니다: {source_file}")

            # Replacing an INI requires the corresponding original INI to be
            # present. This also prevents installing into the wrong mod root.
            if relative_file.suffix.casefold() == ".ini":
                original_ini = _case_insensitive_existing_path(target_mod, relative_file)
                if original_ini is None or not original_ini.is_file():
                    missing.append(f"{(relative_mod_posix / relative_file).as_posix()} (원본 INI 없음)")

            destination = _target_for_write(target_mod, relative_file)
            try:
                destination.resolve(strict=False).relative_to(target)
            except ValueError as exc:
                raise OverlayInstallError(f"설치 파일 경로가 대상 폴더 밖으로 나갑니다: {destination}") from exc

            key = str(destination).casefold()
            if key in seen_destinations:
                raise OverlayInstallError(f"여러 오버레이가 같은 대상 파일을 덮어씁니다: {destination}")
            seen_destinations.add(key)
            operations.append((source_file, destination, (relative_mod_posix / relative_file).as_posix()))

    if missing:
        sample = "\n".join(f"  • {item}" for item in missing[:20])
        extra = f"\n  외 {len(missing) - 20}개" if len(missing) > 20 else ""
        raise OverlayInstallError(
            "설치를 중단했습니다. 기존 모드에서 참조하는 원본 파일을 대상 폴더에서 찾지 못했습니다.\n"
            f"누락 {len(missing)}개:\n{sample}{extra}\n\n"
            "아무 파일도 변경하지 않았습니다. 배치 때 선택했던 폴더와 같은 모드 폴더 구조가 "
            "들어 있는 실제 게임 Mods 위치를 선택해주세요."
        )

    if not operations:
        raise OverlayInstallError("설치할 변경 파일이 없습니다. 배치 결과와 성공한 모드를 확인해주세요.")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_root = batch / f"deployment-backup_{stamp}"
    suffix = 2
    while backup_root.exists():
        backup_root = batch / f"deployment-backup_{stamp}_{suffix}"
        suffix += 1

    # Preflight is complete. Back up every file that will be overwritten
    # before copying any new files to the active Mods tree.
    backup_root.mkdir(parents=True)
    attempted: list[tuple[Path, Path | None]] = []
    try:
        for index, (source_file, destination, relative_label) in enumerate(operations, start=1):
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.is_symlink():
                raise OverlayInstallError(f"대상 파일이 심볼릭 링크입니다: {destination}")

            backup_path: Path | None = None
            if destination.exists():
                backup_path = backup_root.joinpath(*PurePosixPath(relative_label).parts)
                backup_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(destination, backup_path)

            attempted.append((destination, backup_path))
            shutil.copy2(source_file, destination)
            if _sha256(source_file) != _sha256(destination):
                raise OverlayInstallError(f"복사 후 SHA-256 검증에 실패했습니다: {relative_label}")

            if progress_callback:
                progress_callback(index, len(operations), relative_label)

        deployment = {
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "target_root": str(target),
            "batch_root": str(batch),
            "installed_files": [label for _, _, label in operations],
            "required_existing_files_checked": required_checked,
            "backup_directory": str(backup_root),
            "rollback_on_failure": True,
        }
        deployment_path = batch / "deployment-report.json"
        deployment_path.write_text(
            json.dumps(deployment, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        rollback_errors: list[str] = []
        for destination, backup_path in reversed(attempted):
            try:
                if backup_path is not None and backup_path.is_file():
                    shutil.copy2(backup_path, destination)
                else:
                    destination.unlink(missing_ok=True)
            except OSError as rollback_exc:
                rollback_errors.append(f"{destination}: {rollback_exc}")
        shutil.rmtree(backup_root, ignore_errors=True)
        if rollback_errors:
            raise OverlayInstallError(
                f"설치 중 오류가 발생했고 일부 롤백도 실패했습니다: {exc}\n"
                + "\n".join(rollback_errors)
            ) from exc
        if isinstance(exc, OverlayInstallError):
            raise
        raise OverlayInstallError(f"설치 중 오류가 발생해 변경 사항을 롤백했습니다: {exc}") from exc

    return {
        **deployment,
        "deployment_report": str(batch / "deployment-report.json"),
        "installed_count": len(operations),
        "backup_directory": str(backup_root),
    }
