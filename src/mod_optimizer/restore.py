from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable


CHUNK_SIZE = 1024 * 1024
MAX_RESTORE_RESOURCE_BYTES = 512 * 1024 * 1024


class RestoreError(RuntimeError):
    """Raised when an optimized candidate cannot be safely restored."""


def _safe_relative(value: object, description: str) -> PurePosixPath:
    if not isinstance(value, str) or not value.strip():
        raise RestoreError(f"{description}: 상대 경로가 비어 있습니다.")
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
        raise RestoreError(f"{description}: 안전하지 않은 경로입니다: {value}")
    return posix


def _safe_join(root: Path, relative: PurePosixPath, description: str) -> Path:
    root = root.resolve(strict=True)
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise RestoreError(f"{description}: 심볼릭 링크 경로는 복원할 수 없습니다: {current}")
        try:
            current.resolve(strict=False).relative_to(root)
        except (OSError, ValueError) as exc:
            raise RestoreError(f"{description}: 복원 경로가 대상 폴더 밖으로 나갑니다: {current}") from exc
    return current


def _load_json(path: Path, description: str) -> dict:
    if path.is_symlink() or not path.is_file():
        raise RestoreError(f"{description} 파일을 찾지 못했습니다: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RestoreError(f"{description} 파일을 읽지 못했습니다: {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise RestoreError(f"{description} 파일 형식이 올바르지 않습니다: {path}")
    return value


def _locate_output_root(selected: Path) -> tuple[Path, Path]:
    if selected.is_symlink() or not selected.is_dir():
        raise RestoreError(f"선택한 경로가 폴더가 아닙니다: {selected}")

    selected = selected.resolve(strict=True)
    if (selected / "batch-report.json").is_file():
        output_root = selected
    elif (selected.parent / "batch-report.json").is_file():
        output_root = selected.parent
    else:
        raise RestoreError(
            "압축 최적화 결과 폴더를 찾지 못했습니다.\n"
            "batch-report.json이 들어 있는 XXMI_Optimized 폴더 또는 그 안의 Mods/모드 폴더를 선택해주세요."
        )

    batch = _load_json(output_root / "batch-report.json", "배치 보고서")
    if batch.get("action") != "runtime":
        raise RestoreError("선택한 결과는 복원 가능한 런타임 압축 작업이 아닙니다.")

    install_tree_value = batch.get("install_tree")
    if not isinstance(install_tree_value, str) or not install_tree_value:
        raise RestoreError("배치 보고서에 압축 결과 폴더 정보가 없습니다.")

    candidate_name = Path(install_tree_value).name
    if not candidate_name or candidate_name in {".", ".."}:
        raise RestoreError("배치 보고서의 압축 결과 경로가 올바르지 않습니다.")
    candidate_root = output_root / candidate_name
    if candidate_root.is_symlink() or not candidate_root.is_dir():
        raise RestoreError(f"압축된 결과 폴더를 찾지 못했습니다: {candidate_root}")

    if selected != output_root and selected != candidate_root.resolve(strict=True):
        raise RestoreError(
            "선택한 모드 폴더가 이 최적화 작업의 결과 폴더와 일치하지 않습니다."
        )
    return output_root, candidate_root.resolve(strict=True)


def _new_output_root(parent: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = parent / f"XXMI_Restored_{stamp}"
    candidate = base
    suffix = 2
    while candidate.exists():
        candidate = parent / f"XXMI_Restored_{stamp}_{suffix}"
        suffix += 1
    return candidate


def _restore_resource(
    compressed_path: Path,
    destination_path: Path,
    *,
    expected_size: int,
    expected_sha256: str,
    zstandard_module,
) -> None:
    if compressed_path.is_symlink() or not compressed_path.is_file():
        raise RestoreError(f"압축 리소스를 찾지 못했습니다: {compressed_path}")
    if destination_path.is_symlink() or destination_path.exists():
        raise RestoreError(
            f"복원할 원본 파일 경로가 이미 존재합니다. 덮어쓰지 않고 중단합니다: {destination_path}"
        )
    if not destination_path.parent.is_dir():
        raise RestoreError(f"복원할 원본 폴더가 없습니다: {destination_path.parent}")

    temporary = destination_path.with_name(destination_path.name + ".restore-tmp")
    if temporary.exists() or temporary.is_symlink():
        raise RestoreError(f"임시 복원 파일이 이미 존재합니다: {temporary}")

    digest = hashlib.sha256()
    total = 0
    try:
        with compressed_path.open("rb") as compressed_stream:
            with zstandard_module.ZstdDecompressor().stream_reader(
                compressed_stream,
                closefd=False,
            ) as reader:
                with temporary.open("xb") as restored_stream:
                    while chunk := reader.read(CHUNK_SIZE):
                        total += len(chunk)
                        if total > expected_size:
                            raise RestoreError(
                                f"압축 해제 크기가 매니페스트의 원본 크기를 초과했습니다: {compressed_path}"
                            )
                        digest.update(chunk)
                        restored_stream.write(chunk)

        if total != expected_size:
            raise RestoreError(
                f"복원 파일 크기가 원본 정보와 다릅니다: {destination_path} "
                f"({total} != {expected_size})"
            )
        if digest.hexdigest().casefold() != expected_sha256.casefold():
            raise RestoreError(f"SHA-256 검증에 실패했습니다: {destination_path}")

        os.replace(temporary, destination_path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def restore_optimized_output(
    optimized_path: Path | str,
    *,
    progress_callback: Callable[[int, int, str], None] | None = None,
    zstandard_module=None,
) -> dict:
    """Create a separate original-format copy from an optimizer-generated candidate."""
    selected = Path(optimized_path).expanduser()
    if (
        selected.is_dir()
        and not (selected / "batch-report.json").is_file()
        and not (selected.parent / "batch-report.json").is_file()
    ):
        # Single-mod output is intentionally a clean folder with no wrapper
        # metadata. Fall back to the safe content-only restore path.
        return restore_mod_folder_contents(
            selected,
            progress_callback=progress_callback,
            zstandard_module=zstandard_module,
        )

    output_root, candidate_root = _locate_output_root(selected)
    batch = _load_json(output_root / "batch-report.json", "배치 보고서")

    if zstandard_module is None:
        try:
            import zstandard as zstandard_module
        except ImportError as exc:
            raise RestoreError(
                "Zstandard Python 패키지가 없습니다. 'py -m pip install zstandard'을 실행해주세요."
            ) from exc

    mods = batch.get("mods")
    if not isinstance(mods, list) or not mods:
        raise RestoreError("복원할 모드 정보가 배치 보고서에 없습니다.")

    manifests_dir = output_root / "manifests"
    if manifests_dir.is_symlink() or not manifests_dir.is_dir():
        raise RestoreError("압축 매니페스트 폴더를 찾지 못했습니다.")

    layout_value = batch.get("layout_root")
    if not isinstance(layout_value, str) or not layout_value:
        raise RestoreError("배치 보고서에 원본 폴더 구조 정보가 없습니다.")
    layout_root = Path(layout_value)

    mod_jobs: list[tuple[Path, dict, Path]] = []
    total_resources = 0
    total_ini_files = 0
    seen_manifests: set[str] = set()

    for mod in mods:
        if not isinstance(mod, dict) or mod.get("status") != "success":
            continue
        manifest_value = mod.get("manifest")
        source_value = mod.get("source")
        if not isinstance(manifest_value, str) or not isinstance(source_value, str):
            raise RestoreError("모드 매니페스트 또는 원본 경로 정보가 없습니다.")

        manifest_name = Path(manifest_value).name
        if not manifest_name or manifest_name in seen_manifests:
            raise RestoreError(f"매니페스트 파일 이름이 중복되었거나 올바르지 않습니다: {manifest_name}")
        seen_manifests.add(manifest_name)
        manifest_path = manifests_dir / manifest_name
        if manifest_path.is_symlink():
            raise RestoreError(f"매니페스트가 심볼릭 링크입니다: {manifest_path}")
        manifest = _load_json(manifest_path, "모드 매니페스트")

        try:
            relative_mod = Path(source_value).relative_to(layout_root)
        except ValueError as exc:
            raise RestoreError(
                f"모드 경로가 배치 기준 폴더 밖에 있습니다: {source_value}"
            ) from exc
        if any(part in {"", ".", ".."} for part in relative_mod.parts):
            if relative_mod.parts:
                raise RestoreError(f"모드 상대 경로가 안전하지 않습니다: {relative_mod}")

        restored_mod = candidate_root.joinpath(*relative_mod.parts)
        try:
            restored_mod.resolve(strict=True).relative_to(candidate_root)
        except (OSError, ValueError) as exc:
            raise RestoreError(f"복원할 모드 폴더가 결과 범위 밖에 있습니다: {restored_mod}") from exc
        if restored_mod.is_symlink() or not restored_mod.is_dir():
            raise RestoreError(f"복원할 모드 폴더가 없습니다: {restored_mod}")

        resources = manifest.get("resources")
        ini_files = manifest.get("ini_files")
        if not isinstance(resources, list) or not isinstance(ini_files, list):
            raise RestoreError(f"매니페스트 리소스/INI 목록 형식이 잘못되었습니다: {manifest_name}")

        compressed_rows = [row for row in resources if isinstance(row, dict) and row.get("codec") == "zstd"]
        if any(not isinstance(row, dict) for row in resources):
            raise RestoreError(f"매니페스트 리소스 항목이 올바르지 않습니다: {manifest_name}")
        total_resources += len(compressed_rows)
        total_ini_files += len(ini_files)
        mod_jobs.append((restored_mod, manifest, manifest_path))

    if total_resources == 0:
        raise RestoreError(
            "복원할 Zstandard 압축 파일이 없습니다. "
            "압축 결과 폴더와 batch-report.json이 같은 작업에서 생성되었는지 확인해주세요."
        )

    output_parent = output_root.parent.resolve(strict=True)
    final_root = _new_output_root(output_parent)
    stage_root = Path(tempfile.mkdtemp(prefix=f".{final_root.name}.tmp-", dir=output_parent))
    restored_candidate = stage_root / candidate_root.name
    restored_files: list[str] = []
    removed_compressed_files: list[str] = []
    restored_ini_files: list[str] = []
    progress_total = total_resources + total_ini_files
    progress_current = 0

    try:
        shutil.copytree(candidate_root, restored_candidate, symlinks=True)

        for mod_root, manifest, manifest_path in mod_jobs:
            # Rebase every path against the restored copy; never write into the source candidate.
            relative_mod = mod_root.relative_to(candidate_root)
            target_mod = restored_candidate.joinpath(*relative_mod.parts)
            resources = manifest["resources"]
            compressed_rows = [
                row for row in resources
                if isinstance(row, dict) and row.get("codec") == "zstd"
            ]

            for row in compressed_rows:
                source_value = row.get("source_path")
                stored_value = row.get("stored_path")
                if not isinstance(source_value, str) or not isinstance(stored_value, str):
                    raise RestoreError(f"복원 리소스 경로 정보가 없습니다: {manifest_path.name}")

                source_relative = _safe_relative(source_value, "원본 리소스")
                stored_relative = _safe_relative(stored_value, "압축 리소스")
                if source_relative.suffix.casefold() not in {".dds", ".buf", ".ib", ".vb"}:
                    raise RestoreError(f"복원 대상 확장자가 올바르지 않습니다: {source_value}")
                if stored_relative.as_posix() != source_relative.as_posix() + ".zst":
                    raise RestoreError(
                        f"압축 경로가 원본 경로와 일치하지 않습니다: {stored_value}"
                    )

                expected_size = row.get("source_bytes")
                expected_hash = row.get("sha256")
                if (
                    not isinstance(expected_size, int)
                    or isinstance(expected_size, bool)
                    or expected_size < 0
                    or expected_size > MAX_RESTORE_RESOURCE_BYTES
                    or not isinstance(expected_hash, str)
                    or len(expected_hash) != 64
                    or any(character not in "0123456789abcdefABCDEF" for character in expected_hash)
                ):
                    raise RestoreError(f"복원 검증 정보가 올바르지 않습니다: {source_value}")

                compressed_path = _safe_join(target_mod, stored_relative, "압축 리소스")
                destination_path = _safe_join(target_mod, source_relative, "원본 리소스")
                _restore_resource(
                    compressed_path,
                    destination_path,
                    expected_size=expected_size,
                    expected_sha256=expected_hash,
                    zstandard_module=zstandard_module,
                )

                restored_files.append(
                    (relative_mod / source_relative).as_posix()
                    if relative_mod.parts else source_relative.as_posix()
                )
                progress_current += 1
                if progress_callback:
                    progress_callback(
                        progress_current,
                        progress_total,
                        f"복원: {(relative_mod / source_relative).as_posix()}",
                    )

            for ini_row in manifest["ini_files"]:
                if not isinstance(ini_row, dict):
                    raise RestoreError(f"INI 매니페스트 항목이 올바르지 않습니다: {manifest_path.name}")
                ini_value = ini_row.get("source_path")
                rewritten = ini_row.get("rewritten_references")
                if (
                    not isinstance(ini_value, str)
                    or not isinstance(rewritten, list)
                    or not all(isinstance(item, str) for item in rewritten)
                ):
                    raise RestoreError(f"INI 복원 정보가 올바르지 않습니다: {manifest_path.name}")
                ini_relative = _safe_relative(ini_value, "INI 파일")
                if ini_relative.suffix.casefold() != ".ini":
                    raise RestoreError(f"INI 파일 확장자가 올바르지 않습니다: {ini_value}")
                ini_path = _safe_join(target_mod, ini_relative, "INI 파일")
                if ini_path.is_symlink() or not ini_path.is_file():
                    raise RestoreError(f"복원할 INI 파일을 찾지 못했습니다: {ini_path}")
                expected_references = set(rewritten)
                changed = _rewrite_ini_for_restore(
                    ini_path,
                    target_mod,
                    expected_references,
                )
                if {item.casefold() for item in changed} != {
                    item.casefold() for item in expected_references
                }:
                    raise RestoreError(
                        f"INI 참조를 매니페스트와 일치하게 복원하지 못했습니다: {ini_value}"
                    )
                restored_ini_files.append(
                    (relative_mod / ini_relative).as_posix()
                    if relative_mod.parts else ini_relative.as_posix()
                )
                progress_current += 1
                if progress_callback:
                    progress_callback(
                        progress_current,
                        progress_total,
                        f"INI 복원: {(relative_mod / ini_relative).as_posix()}",
                    )

            # Remove only the exact .zst files produced by this optimizer, after INIs are restored.
            for row in compressed_rows:
                stored_relative = _safe_relative(row["stored_path"], "압축 리소스")
                compressed_path = _safe_join(target_mod, stored_relative, "압축 리소스")
                if compressed_path.is_symlink() or not compressed_path.is_file():
                    raise RestoreError(f"압축 리소스가 복원 중 사라졌습니다: {compressed_path}")
                compressed_path.unlink()
                removed_compressed_files.append(
                    (relative_mod / stored_relative).as_posix()
                    if relative_mod.parts else stored_relative.as_posix()
                )

        report = {
            "schema_version": 1,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "source_optimized_output": str(output_root),
            "source_candidate": str(candidate_root),
            "restored_candidate": str(final_root / candidate_root.name),
            "restored_file_count": len(restored_files),
            "restored_ini_count": len(restored_ini_files),
            "removed_compressed_file_count": len(removed_compressed_files),
            "restored_files": restored_files,
            "restored_ini_files": restored_ini_files,
            "removed_compressed_files": removed_compressed_files,
            "sha256_verified": True,
        }
        (stage_root / "restore-report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (stage_root / "RESTORED_README.txt").write_text(
            "XXMI original-format restored candidate\n\n"
            "All Zstandard resources listed in the optimizer manifests were decompressed.\n"
            "Their SHA-256 hashes were checked against the original resource hashes.\n"
            "The corresponding INI filename references were restored and the generated .zst files removed.\n"
            "The optimized source folder was not modified.\n"
            "Only files recorded as compressed by the optimizer were restored; unrelated .zst files were kept.\n",
            encoding="utf-8",
        )

        stage_root.rename(final_root)
    except Exception:
        shutil.rmtree(stage_root, ignore_errors=True)
        raise

    return {
        "status": "restored",
        "output_root": str(final_root),
        "restored_candidate": str(final_root / candidate_root.name),
        "restored_file_count": len(restored_files),
        "restored_ini_count": len(restored_ini_files),
        "removed_compressed_file_count": len(removed_compressed_files),
        "report": str(final_root / "restore-report.json"),
    }


def _rewrite_ini_for_restore(
    ini_path: Path,
    root: Path,
    expected_references: set[str],
) -> list[str]:
    from .ini_parser import rewrite_ini_file_for_raw

    return rewrite_ini_file_for_raw(
        ini_path,
        ini_path,
        root,
        expected_references,
    )


def _decompress_without_manifest(
    compressed_path: Path,
    destination_path: Path,
    *,
    zstandard_module,
) -> int:
    """Decompress one file when the optimizer manifest is no longer available."""
    if compressed_path.is_symlink() or not compressed_path.is_file():
        raise RestoreError(f"압축 파일을 찾지 못했습니다: {compressed_path}")
    if destination_path.is_symlink() or destination_path.exists():
        raise RestoreError(
            f"복원할 원본 파일이 이미 존재합니다. 덮어쓰지 않고 중단합니다: {destination_path}"
        )
    if not destination_path.parent.is_dir():
        raise RestoreError(f"복원 대상 하위 폴더가 없습니다: {destination_path.parent}")

    temporary = destination_path.with_name(destination_path.name + ".restore-tmp")
    if temporary.exists() or temporary.is_symlink():
        raise RestoreError(f"임시 복원 파일이 이미 존재합니다: {temporary}")

    total = 0
    try:
        with compressed_path.open("rb") as compressed_stream:
            with zstandard_module.ZstdDecompressor().stream_reader(
                compressed_stream,
                closefd=False,
            ) as reader:
                with temporary.open("xb") as restored_stream:
                    while chunk := reader.read(CHUNK_SIZE):
                        total += len(chunk)
                        if total > MAX_RESTORE_RESOURCE_BYTES:
                            raise RestoreError(
                                f"복원 파일이 허용 크기 {MAX_RESTORE_RESOURCE_BYTES}바이트를 초과합니다: "
                                f"{compressed_path}"
                            )
                        restored_stream.write(chunk)

        os.replace(temporary, destination_path)
        return total
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        if isinstance(exc, RestoreError):
            raise
        raise RestoreError(f"Zstandard 압축 해제에 실패했습니다: {compressed_path}: {exc}") from exc


def restore_mod_folder_contents(
    mod_folder: Path | str,
    *,
    progress_callback: Callable[[int, int, str], None] | None = None,
    zstandard_module=None,
) -> dict:
    """Restore a standalone optimized mod/Mods folder without any wrapper reports."""
    raw_source = Path(mod_folder).expanduser()
    if raw_source.is_symlink() or not raw_source.is_dir():
        raise RestoreError(f"복원할 모드 폴더가 아닙니다: {raw_source}")

    source = raw_source.resolve(strict=True)
    if zstandard_module is None:
        try:
            import zstandard as zstandard_module
        except ImportError as exc:
            raise RestoreError(
                "Zstandard Python 패키지가 없습니다. 'py -m pip install zstandard'을 실행해주세요."
            ) from exc

    supported_extensions = {".dds", ".buf", ".ib", ".vb"}
    from .ini_parser import parse_ini_filenames

    referenced_compressed: set[str] = set()
    ini_paths = sorted(
        (
            path for path in source.rglob("*.ini")
            if path.is_file() and not path.is_symlink()
        ),
        key=lambda item: item.relative_to(source).as_posix().casefold(),
    )
    for ini_path in ini_paths:
        references, _diagnostics = parse_ini_filenames(ini_path, source)
        for reference in references:
            relative = PurePosixPath(reference)
            if relative.suffix.casefold() != ".zst":
                continue
            original_relative = PurePosixPath(relative.as_posix()[:-4])
            if original_relative.suffix.casefold() in supported_extensions:
                referenced_compressed.add(relative.as_posix())

    compressed_entries: list[tuple[PurePosixPath, PurePosixPath]] = []
    for value in sorted(referenced_compressed, key=str.casefold):
        relative = PurePosixPath(value)
        original_relative = PurePosixPath(relative.as_posix()[:-4])
        compressed_entries.append((relative, original_relative))
    if not compressed_entries:
        raise RestoreError(
            "선택한 폴더에서 복원할 .dds.zst / .buf.zst / .ib.zst / .vb.zst 파일을 찾지 못했습니다."
        )

    # Refuse collisions before creating a result so the operation never mixes old and new assets.
    for compressed_relative, original_relative in compressed_entries:
        compressed_path = _safe_join(source, compressed_relative, "압축 리소스")
        original_path = _safe_join(source, original_relative, "원본 리소스")
        if not compressed_path.is_file():
            raise RestoreError(f"압축 파일이 없습니다: {compressed_path}")
        if original_path.exists() or original_path.is_symlink():
            raise RestoreError(
                f"원본 파일이 이미 존재합니다. 덮어쓰지 않고 복원을 중단합니다: {original_path}"
            )

    output_parent = source.parent
    final_root = _new_output_root(output_parent)
    stage_root = Path(tempfile.mkdtemp(prefix=f".{final_root.name}.tmp-", dir=output_parent))
    restored_candidate = stage_root / source.name
    restored_files: list[str] = []
    removed_compressed_files: list[str] = []
    restored_size_bytes = 0

    try:
        shutil.copytree(source, restored_candidate, symlinks=True)

        restored_relative_paths: set[str] = set()
        for index, (compressed_relative, original_relative) in enumerate(
            compressed_entries,
            start=1,
        ):
            compressed_path = _safe_join(
                restored_candidate,
                compressed_relative,
                "압축 리소스",
            )
            original_path = _safe_join(
                restored_candidate,
                original_relative,
                "원본 리소스",
            )
            restored_size_bytes += _decompress_without_manifest(
                compressed_path,
                original_path,
                zstandard_module=zstandard_module,
            )
            restored_relative_paths.add(original_relative.as_posix())
            restored_files.append(original_relative.as_posix())
            if progress_callback:
                progress_callback(
                    index,
                    len(compressed_entries) + 1,
                    f"압축 해제: {original_relative.as_posix()}",
                )

        # Rewrite only INI references that resolve to files restored from this folder.
        from .ini_parser import rewrite_ini_file_for_raw

        ini_paths = sorted(
            (
                path for path in restored_candidate.rglob("*.ini")
                if path.is_file() and not path.is_symlink()
            ),
            key=lambda item: item.relative_to(restored_candidate).as_posix().casefold(),
        )
        restored_ini_files: list[str] = []
        for ini_path in ini_paths:
            changed = rewrite_ini_file_for_raw(
                ini_path,
                ini_path,
                restored_candidate,
                restored_relative_paths,
            )
            if changed:
                restored_ini_files.append(
                    ini_path.relative_to(restored_candidate).as_posix()
                )

        # Remove compressed counterparts only after every decompression and INI rewrite succeeded.
        for compressed_relative, _original_relative in compressed_entries:
            compressed_path = _safe_join(
                restored_candidate,
                compressed_relative,
                "압축 리소스",
            )
            if compressed_path.is_symlink() or not compressed_path.is_file():
                raise RestoreError(f"압축 파일이 복원 중 사라졌습니다: {compressed_path}")
            compressed_path.unlink()
            removed_compressed_files.append(compressed_relative.as_posix())

        report = {
            "schema_version": 1,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "source_folder": str(source),
            "restored_candidate": str(final_root / source.name),
            "restored_file_count": len(restored_files),
            "restored_ini_count": len(restored_ini_files),
            "removed_compressed_file_count": len(removed_compressed_files),
            "restored_files": restored_files,
            "restored_ini_files": restored_ini_files,
            "removed_compressed_files": removed_compressed_files,
            "restored_size_bytes": restored_size_bytes,
            "sha256_verified": False,
            "verification_note": (
                "No optimizer manifest was available. Zstandard decompression succeeded, "
                "but the original SHA-256 values could not be compared."
            ),
        }
        (stage_root / "restore-report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (stage_root / "RESTORED_README.txt").write_text(
            "Original-format mod candidate restored from folder contents only.\n\n"
            "Files ending in .dds.zst, .buf.zst, .ib.zst and .vb.zst were decompressed.\n"
            "Matching INI filename references were changed back to the original extensions.\n"
            "The source folder was not modified. Unrelated .zst files were kept.\n"
            "No optimizer manifest was available, so original SHA-256 verification was not possible.\n",
            encoding="utf-8",
        )
        stage_root.rename(final_root)
    except Exception:
        shutil.rmtree(stage_root, ignore_errors=True)
        raise

    return {
        "status": "restored",
        "output_root": str(final_root),
        "restored_candidate": str(final_root / source.name),
        "restored_file_count": len(restored_files),
        "restored_ini_count": len(restored_ini_files),
        "removed_compressed_file_count": len(removed_compressed_files),
        "restored_size_bytes": restored_size_bytes,
        "sha256_verified": False,
        "report": str(final_root / "restore-report.json"),
    }
