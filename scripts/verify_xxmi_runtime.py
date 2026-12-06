from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

MATCH_FIELDS = (
    "runtime_family",
    "runtime_source_repository",
    "runtime_source_commit",
    "runtime_patch_version",
    "runtime_architecture",
    "runtime_build_configuration",
)


class RuntimeCompatibilityError(RuntimeError):
    """Raised when a runtime DLL does not match a candidate package."""


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeCompatibilityError(f"메타데이터를 읽을 수 없습니다: {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise RuntimeCompatibilityError(f"메타데이터 형식이 올바르지 않습니다: {path}")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
    except OSError as exc:
        raise RuntimeCompatibilityError(f"DLL을 읽을 수 없습니다: {path}: {exc}") from exc
    return digest.hexdigest()


def verify_candidate_runtime(candidate_dir: Path | str, runtime_dir: Path | str) -> dict:
    """Fail closed unless a built DLL exactly matches the candidate runtime contract.

    This verifies files only. It does not install, replace, patch, or activate a DLL.
    """
    try:
        candidate_root = Path(candidate_dir).expanduser().resolve(strict=True)
        runtime_root = Path(runtime_dir).expanduser().resolve(strict=True)
    except OSError as exc:
        raise RuntimeCompatibilityError(f"후보 또는 런타임 폴더에 접근할 수 없습니다: {exc}") from exc
    if not candidate_root.is_dir() or not runtime_root.is_dir():
        raise RuntimeCompatibilityError("후보 및 런타임 경로는 폴더여야 합니다.")

    candidate = _read_json(candidate_root / "runtime-manifest.json")
    runtime = _read_json(runtime_root / "runtime-build-manifest.json")
    if not candidate.get("requires_custom_runtime"):
        raise RuntimeCompatibilityError("커스텀 런타임이 필요한 후보 패키지가 아닙니다.")

    mismatches = []
    for field in MATCH_FIELDS:
        expected = candidate.get(field)
        actual = runtime.get(field)
        if expected is None or actual is None or expected != actual:
            mismatches.append(f"{field}: 후보={expected!r}, 런타임={actual!r}")
    if mismatches:
        raise RuntimeCompatibilityError(
            "후보 패키지와 런타임 빌드가 일치하지 않습니다. 활성화하지 마세요.\n"
            + "\n".join(mismatches)
        )

    dll_name = runtime.get("dll_filename")
    if not isinstance(dll_name, str) or not dll_name or Path(dll_name).name != dll_name:
        raise RuntimeCompatibilityError("런타임 manifest의 DLL 파일명이 올바르지 않습니다.")
    dll_path = runtime_root / dll_name
    if not dll_path.is_file():
        raise RuntimeCompatibilityError(f"런타임 DLL을 찾을 수 없습니다: {dll_path}")

    expected_hash = runtime.get("dll_sha256")
    actual_hash = _sha256(dll_path)
    if not isinstance(expected_hash, str) or actual_hash.casefold() != expected_hash.casefold():
        raise RuntimeCompatibilityError(
            f"DLL SHA-256이 manifest와 다릅니다: expected={expected_hash!r}, actual={actual_hash}"
        )

    return {
        "compatible": True,
        "runtime_source_commit": runtime["runtime_source_commit"],
        "runtime_patch_version": runtime["runtime_patch_version"],
        "runtime_architecture": runtime["runtime_architecture"],
        "runtime_build_configuration": runtime["runtime_build_configuration"],
        "dll_filename": dll_name,
        "dll_sha256": actual_hash,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="커스텀 XXMI 런타임 DLL과 런타임 후보 manifest의 호환성을 확인합니다."
    )
    parser.add_argument("candidate", type=Path, help="runtime-manifest.json이 있는 후보 폴더")
    parser.add_argument("runtime", type=Path, help="DLL과 runtime-build-manifest.json이 있는 폴더")
    args = parser.parse_args()
    try:
        result = verify_candidate_runtime(args.candidate, args.runtime)
    except RuntimeCompatibilityError as exc:
        parser.exit(1, f"호환성 확인 실패: {exc}\n")
    print("호환성 확인 성공 (파일 검사만 수행했으며 DLL은 설치/교체하지 않았습니다)")
    print(f"Upstream commit: {result['runtime_source_commit']}")
    print(f"Patch: {result['runtime_patch_version']}")
    print(f"DLL SHA-256: {result['dll_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
