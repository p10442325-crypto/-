from __future__ import annotations

import re
from pathlib import Path, PureWindowsPath

_COMMENT_RE = re.compile(r"\s[;#].*$")


def _decode_ini_with_encoding(data: bytes) -> tuple[str, str]:
    """Decode common Windows/3DMigoto INI encodings and remember how to write them back."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16"

    for encoding in ("utf-8", "cp932", "cp1252", "latin-1"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace"), "utf-8"


def _decode_ini(path: Path) -> str:
    return _decode_ini_with_encoding(path.read_bytes())[0]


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

    resolved_root = root.resolve(strict=True)
    # Most nested mod INIs use paths relative to the mod root; some option INIs
    # instead use paths relative to their own directory. Try the INI directory
    # first, then the selected mod root, while enforcing the same root boundary.
    for base in (ini_path.parent, resolved_root):
        candidate = _case_insensitive_join(base, raw)
        if candidate is None:
            continue
        try:
            resolved = candidate.resolve(strict=False)
            if _inside_root(resolved, resolved_root) and resolved.is_file():
                return resolved
        except (OSError, RuntimeError):
            continue
    return None


def rewrite_ini_file_for_zstd(
    source_ini: Path,
    destination_ini: Path,
    root: Path,
    compressed_relative_paths: set[str],
) -> list[str]:
    """Rewrite only static filename references whose assets were actually compressed.

    The original INI encoding, BOM, line endings, path spelling, quotes and comments
    are preserved. Compressed paths receive a trailing '.zst' extension.
    """
    try:
        raw = source_ini.read_bytes()
        text, encoding = _decode_ini_with_encoding(raw)
    except OSError as exc:
        raise OSError(f"INI 읽기 실패: {source_ini}: {exc}") from exc

    compressed = {item.casefold() for item in compressed_relative_paths}
    changed: list[str] = []
    output_lines: list[str] = []

    for line in text.splitlines(keepends=True):
        line_ending = ""
        body = line
        if body.endswith("\r\n"):
            body, line_ending = body[:-2], "\r\n"
        elif body.endswith("\n") or body.endswith("\r"):
            body, line_ending = body[:-1], body[-1:]

        stripped = body.strip()
        if not stripped or stripped.startswith((";", "#")) or "=" not in body:
            output_lines.append(line)
            continue

        key, value = body.split("=", 1)
        if key.strip().casefold() != "filename":
            output_lines.append(line)
            continue

        filename_value = _clean_filename_value(value)
        resolved = resolve_ini_filename(source_ini, value, root)
        if not filename_value or resolved is None:
            output_lines.append(line)
            continue

        relative = resolved.relative_to(root.resolve()).as_posix()
        if relative.casefold() not in compressed:
            output_lines.append(line)
            continue

        position = value.find(filename_value)
        if position < 0:
            output_lines.append(line)
            continue

        rewritten_value = (
            value[:position]
            + filename_value
            + ".zst"
            + value[position + len(filename_value):]
        )
        output_lines.append(key + "=" + rewritten_value + line_ending)
        changed.append(relative)

    destination_ini.parent.mkdir(parents=True, exist_ok=True)
    destination_ini.write_bytes("".join(output_lines).encode(encoding))
    return changed



def rewrite_ini_file_for_raw(
    source_ini: Path,
    destination_ini: Path,
    root: Path,
    restored_relative_paths: set[str],
) -> list[str]:
    """Remove the trailing '.zst' only from manifest-listed resource references."""
    try:
        raw = source_ini.read_bytes()
        text, encoding = _decode_ini_with_encoding(raw)
    except OSError as exc:
        raise OSError(f"INI 읽기 실패: {source_ini}: {exc}") from exc

    compressed = {
        (item.replace("\\", "/") + ".zst").casefold()
        for item in restored_relative_paths
    }
    changed: list[str] = []
    output_lines: list[str] = []

    for line in text.splitlines(keepends=True):
        line_ending = ""
        body = line
        if body.endswith("\r\n"):
            body, line_ending = body[:-2], "\r\n"
        elif body.endswith("\n") or body.endswith("\r"):
            body, line_ending = body[:-1], body[-1:]

        stripped = body.strip()
        if not stripped or stripped.startswith((";", "#")) or "=" not in body:
            output_lines.append(line)
            continue

        key, value = body.split("=", 1)
        if key.strip().casefold() != "filename":
            output_lines.append(line)
            continue

        filename_value = _clean_filename_value(value)
        if not filename_value.casefold().endswith(".zst"):
            output_lines.append(line)
            continue

        resolved = resolve_ini_filename(source_ini, value, root)
        if resolved is None:
            output_lines.append(line)
            continue

        relative = resolved.relative_to(root.resolve()).as_posix()
        if relative.casefold() not in compressed:
            output_lines.append(line)
            continue

        position = value.find(filename_value)
        if position < 0:
            output_lines.append(line)
            continue

        raw_filename_value = filename_value[:-4]
        rewritten_value = (
            value[:position]
            + raw_filename_value
            + value[position + len(filename_value):]
        )
        output_lines.append(key + "=" + rewritten_value + line_ending)
        changed.append(relative[:-4])

    destination_ini.parent.mkdir(parents=True, exist_ok=True)
    destination_ini.write_bytes("".join(output_lines).encode(encoding))
    return changed

def repair_dangling_zstd_references(ini_path: Path, root: Path) -> int:
    """Append '.zst' where the raw file is gone and only the compressed one exists."""
    text, encoding = _decode_ini_with_encoding(ini_path.read_bytes())
    output_lines: list[str] = []
    repaired = 0

    for line in text.splitlines(keepends=True):
        key, separator, value = line.partition("=")
        name = _clean_filename_value(value.rstrip("\r\n"))
        if (
            separator
            and key.strip().casefold() == "filename"
            and name
            and resolve_ini_filename(ini_path, name, root) is None
            and resolve_ini_filename(ini_path, name + ".zst", root) is not None
        ):
            line = key + separator + value.replace(name, name + ".zst", 1)
            repaired += 1
        output_lines.append(line)

    if repaired:
        ini_path.write_bytes("".join(output_lines).encode(encoding))
    return repaired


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
