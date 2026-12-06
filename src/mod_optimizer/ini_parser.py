from __future__ import annotations

import re
from pathlib import Path, PureWindowsPath

_COMMENT_RE = re.compile(r"\s[;#].*$")


def _decode_ini(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16", "cp932", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _clean_filename_value(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    if value[0] in ("'", '"'):
        quote = value[0]
        end = value.find(quote, 1)
        if end >= 0:
            return value[1:end].strip()
    value = _COMMENT_RE.sub("", value).strip()
    return value.strip("'\"")


def _inside_root(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _case_insensitive_join(base: Path, relative: str) -> Path | None:
    """Resolve a Windows-style relative path on both Windows and Linux."""
    current = base
    normalized = relative.replace("\\", "/")
    for part in normalized.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            current = current.parent
            continue

        exact = current / part
        if exact.exists():
            current = exact
            continue

        if not current.is_dir():
            return None
        try:
            match = next(
                (child for child in current.iterdir() if child.name.casefold() == part.casefold()),
                None,
            )
        except OSError:
            return None
        if match is None:
            return None
        current = match
    return current


def resolve_ini_filename(ini_path: Path, value: str, root: Path) -> Path | None:
    """Resolve a relative INI filename, rejecting absolute and out-of-root paths."""
    raw = _clean_filename_value(value)
    if not raw or "$" in raw or "%" in raw:
        return None

    windows_path = PureWindowsPath(raw)
    if windows_path.is_absolute() or windows_path.drive:
        return None
    if raw.startswith("/") or raw.startswith("\\"):
        return None

    candidate = _case_insensitive_join(ini_path.parent, raw)
    if candidate is None:
        return None

    try:
        resolved = candidate.resolve(strict=False)
        resolved_root = root.resolve(strict=True)
        if not _inside_root(resolved, resolved_root):
            return None
        if not resolved.is_file():
            return None
        return resolved
    except (OSError, RuntimeError):
        return None


def parse_ini_filenames(ini_path: Path, root: Path) -> tuple[set[str], list[str]]:
    """Return root-relative referenced filenames and non-fatal diagnostics."""
    references: set[str] = set()
    diagnostics: list[str] = []

    try:
        text = _decode_ini(ini_path)
    except OSError as exc:
        return references, [f"{ini_path.name}: INI 읽기 실패: {exc}"]

    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith((";", "#")) or "=" not in stripped:
            continue

        key, value = stripped.split("=", 1)
        if key.strip().casefold() != "filename":
            continue

        resolved = resolve_ini_filename(ini_path, value, root)
        if resolved is None:
            cleaned = _clean_filename_value(value)
            if cleaned:
                diagnostics.append(
                    f"{ini_path.name}:{line_number}: 경로를 모드 폴더 안의 파일로 해석하지 못함 ({cleaned})"
                )
            continue

        references.add(resolved.relative_to(root.resolve()).as_posix())

    return references, diagnostics
