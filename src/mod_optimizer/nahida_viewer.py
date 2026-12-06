from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

from .ini_parser import parse_ini_filenames


class NahidaViewerError(RuntimeError):
    """Raised when Nahida Desktop cannot open a selected mod folder."""


def find_nahida_desktop_executable() -> Path | None:
    """Find the standard per-user Nahida Desktop installation."""
    candidates: list[Path] = []

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(
            Path(local_app_data) / "Programs" / "Nahida Desktop" / "nahida-desktop.exe"
        )

    program_files = os.environ.get("ProgramFiles")
    if program_files:
        candidates.append(Path(program_files) / "Nahida Desktop" / "nahida-desktop.exe")

    path_executable = shutil.which("nahida-desktop.exe")
    if path_executable:
        candidates.insert(0, Path(path_executable))

    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def _has_zstd_ini_references(mod_root: Path) -> bool:
    """Return true when an active static INI reference resolves to a .zst file."""
    for path in mod_root.rglob("*"):
        try:
            if not path.is_file() or path.suffix.casefold() != ".ini":
                continue
            references, _diagnostics = parse_ini_filenames(path, mod_root)
        except OSError:
            continue
        if any(PurePosixPath(item).suffix.casefold() == ".zst" for item in references):
            return True
    return False


def launch_model_viewer(
    mod_path: Path | str,
    *,
    executable: Path | str | None = None,
) -> subprocess.Popen:
    """Forward a mod folder to Nahida Desktop's documented --model-viewer launch argument."""
    if sys.platform != "win32":
        raise NahidaViewerError("Nahida Desktop 모델 뷰어 연동은 Windows에서만 사용할 수 있습니다.")

    raw_root = Path(mod_path).expanduser()
    if raw_root.is_symlink():
        raise NahidaViewerError("심볼릭 링크 모드 폴더는 모델 뷰어로 열 수 없습니다.")
    try:
        mod_root = raw_root.resolve(strict=True)
    except OSError as exc:
        raise NahidaViewerError(f"선택한 모드 폴더를 찾을 수 없습니다: {raw_root}") from exc
    if not mod_root.is_dir():
        raise NahidaViewerError(f"모드 폴더가 아닙니다: {mod_root}")

    if _has_zstd_ini_references(mod_root):
        raise NahidaViewerError(
            "선택한 폴더의 INI가 .zst 리소스를 직접 가리킵니다.\n"
            "Nahida 모델 뷰어에서 이 최적화 리소스를 읽는 것은 확인되지 않았습니다.\n"
            "최적화 전의 원본 Mods 안에 있는 모드 폴더를 선택해주세요."
        )

    app_path = Path(executable).expanduser() if executable else find_nahida_desktop_executable()
    if app_path is None:
        raise NahidaViewerError(
            "Nahida Desktop 실행 파일을 찾지 못했습니다.\n"
            "공식 GitHub Release에서 Nahida Desktop을 설치한 뒤 다시 시도하거나, "
            "실행 파일(nahida-desktop.exe)을 직접 선택해주세요."
        )
    app_path = app_path.resolve(strict=False)
    if not app_path.is_file():
        raise NahidaViewerError(f"Nahida Desktop 실행 파일이 없습니다: {app_path}")

    try:
        return subprocess.Popen(
            [str(app_path), "--model-viewer", str(mod_root)],
            cwd=str(mod_root.parent),
            close_fds=True,
        )
    except OSError as exc:
        raise NahidaViewerError(f"Nahida Desktop 실행에 실패했습니다: {exc}") from exc
