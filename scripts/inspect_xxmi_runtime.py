from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path


class RuntimeInspectionError(RuntimeError):
    """Raised when a selected runtime DLL or its metadata cannot be inspected safely."""


MACHINE_ARCHITECTURES = {
    0x014C: "x86",
    0x8664: "x64",
    0xAA64: "arm64",
}
SHA256_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
    except OSError as exc:
        raise RuntimeInspectionError(f"DLL 파일을 읽을 수 없습니다: {path}: {exc}") from exc
    return digest.hexdigest()


def _read_json(path: Path, description: str) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeInspectionError(f"{description}을(를) 읽을 수 없습니다: {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise RuntimeInspectionError(f"{description} 형식이 올바르지 않습니다: JSON 객체가 필요합니다.")
    return value


def _pe_identity(path: Path) -> dict:
    """Read only the PE header needed to identify the DLL architecture."""
    try:
        with path.open("rb") as stream:
            dos_header = stream.read(64)
            if len(dos_header) < 64 or dos_header[:2] != b"MZ":
                return {"pe_header_valid": False, "pe_machine": None, "architecture": "unknown"}
            pe_offset = struct.unpack_from("<I", dos_header, 0x3C)[0]
            if pe_offset > 64 * 1024 * 1024:
                return {"pe_header_valid": False, "pe_machine": None, "architecture": "unknown"}
            stream.seek(pe_offset)
            header = stream.read(6)
    except OSError as exc:
        raise RuntimeInspectionError(f"PE 헤더를 읽을 수 없습니다: {path}: {exc}") from exc

    if len(header) != 6 or header[:4] != b"PE\0\0":
        return {"pe_header_valid": False, "pe_machine": None, "architecture": "unknown"}

    machine = struct.unpack("<H", header[4:6])[0]
    return {
        "pe_header_valid": True,
        "pe_machine": f"0x{machine:04x}",
        "architecture": MACHINE_ARCHITECTURES.get(machine, "unknown"),
    }


def inspect_runtime_dll(
    dll_path: Path | str,
    *,
    manifest_path: Path | str | None = None,
    baseline_path: Path | str | None = None,
    save_baseline_path: Path | str | None = None,
) -> dict:
    """Inspect a DLL explicitly selected by the caller.

    This function never installs, replaces, renames, patches, or activates a DLL.
    A baseline is written only when an explicit, non-existing destination is given.
    """
    try:
        dll = Path(dll_path).expanduser().resolve(strict=True)
    except OSError as exc:
        raise RuntimeInspectionError(f"선택한 DLL에 접근할 수 없습니다: {exc}") from exc
    if not dll.is_file():
        raise RuntimeInspectionError("선택한 경로는 파일이 아닙니다.")

    result = {
        "dll_filename": dll.name,
        "file_size": dll.stat().st_size,
        "dll_sha256": _sha256(dll),
        **_pe_identity(dll),
        "manifest_check": None,
        "baseline_status": "not_checked",
        "saved_baseline": None,
    }

    if manifest_path is not None:
        try:
            manifest_file = Path(manifest_path).expanduser().resolve(strict=True)
        except OSError as exc:
            raise RuntimeInspectionError(f"빌드 manifest에 접근할 수 없습니다: {exc}") from exc
        manifest = _read_json(manifest_file, "런타임 빌드 manifest")
        problems = []
        manifest_dll_name = manifest.get("dll_filename")
        if not isinstance(manifest_dll_name, str) or manifest_dll_name.casefold() != dll.name.casefold():
            problems.append(
                f"DLL 파일명 불일치: manifest={manifest_dll_name!r}, 선택 파일={dll.name!r}"
            )
        expected_hash = manifest.get("dll_sha256")
        if not isinstance(expected_hash, str) or not SHA256_PATTERN.fullmatch(expected_hash):
            problems.append("manifest의 dll_sha256 값이 올바르지 않습니다.")
        elif expected_hash.casefold() != result["dll_sha256"].casefold():
            problems.append(
                f"SHA-256 불일치: manifest={expected_hash}, 실제={result['dll_sha256']}"
            )
        result["manifest_check"] = {"matched": not problems, "problems": problems}

    if baseline_path is not None:
        try:
            baseline_file = Path(baseline_path).expanduser().resolve(strict=True)
        except OSError as exc:
            raise RuntimeInspectionError(f"기준 스냅샷에 접근할 수 없습니다: {exc}") from exc
        baseline = _read_json(baseline_file, "기준 스냅샷")
        baseline_hash = baseline.get("dll_sha256")
        if baseline.get("schema_version") != 1 or not isinstance(baseline_hash, str) or not SHA256_PATTERN.fullmatch(baseline_hash):
            raise RuntimeInspectionError("기준 스냅샷 형식 또는 SHA-256 값이 올바르지 않습니다.")
        result["baseline_status"] = (
            "unchanged"
            if baseline_hash.casefold() == result["dll_sha256"].casefold()
            else "changed"
        )
        result["baseline_filename"] = baseline.get("dll_filename")

    if save_baseline_path is not None:
        if result["manifest_check"] is not None and not result["manifest_check"]["matched"]:
            raise RuntimeInspectionError("manifest가 DLL과 일치하지 않아 기준 스냅샷을 저장하지 않았습니다.")
        try:
            destination = Path(save_baseline_path).expanduser().resolve(strict=False)
        except OSError as exc:
            raise RuntimeInspectionError(f"기준 스냅샷 저장 경로가 올바르지 않습니다: {exc}") from exc
        if destination == dll:
            raise RuntimeInspectionError("기준 스냅샷 경로가 DLL 파일과 같을 수 없습니다.")
        snapshot = {
            "schema_version": 1,
            "captured_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "dll_filename": dll.name,
            "file_size": result["file_size"],
            "dll_sha256": result["dll_sha256"],
            "pe_header_valid": result["pe_header_valid"],
            "pe_machine": result["pe_machine"],
            "architecture": result["architecture"],
        }
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            # Exclusive creation prevents silently overwriting a known-good baseline.
            with destination.open("x", encoding="utf-8", newline="\n") as stream:
                json.dump(snapshot, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
        except FileExistsError as exc:
            raise RuntimeInspectionError(f"기준 스냅샷 파일이 이미 있습니다. 덮어쓰지 않았습니다: {destination}") from exc
        except OSError as exc:
            raise RuntimeInspectionError(f"기준 스냅샷을 저장할 수 없습니다: {destination}: {exc}") from exc
        result["saved_baseline"] = str(destination)

    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="직접 지정한 XXMI DLL의 SHA-256/PE 아키텍처를 읽기 전용으로 확인합니다."
    )
    parser.add_argument("dll", type=Path, help="확인할 d3d11.dll 경로")
    parser.add_argument("--manifest", type=Path, help="비교할 runtime-build-manifest.json")
    parser.add_argument("--baseline", type=Path, help="이전 검사에서 저장한 기준 JSON")
    parser.add_argument("--save-baseline", type=Path, help="새 기준 JSON 저장 경로(기존 파일은 덮어쓰지 않음)")
    args = parser.parse_args(argv)

    try:
        result = inspect_runtime_dll(
            args.dll,
            manifest_path=args.manifest,
            baseline_path=args.baseline,
            save_baseline_path=args.save_baseline,
        )
    except RuntimeInspectionError as exc:
        print(f"런타임 검사 실패: {exc}", file=sys.stderr)
        return 2

    print(f"DLL: {result['dll_filename']}")
    print(f"크기: {result['file_size']:,} bytes")
    print(f"아키텍처: {result['architecture']} ({result['pe_machine'] or 'PE 헤더 확인 불가'})")
    print(f"SHA-256: {result['dll_sha256']}")
    if result["manifest_check"] is not None:
        if result["manifest_check"]["matched"]:
            print("빌드 manifest: 일치")
        else:
            print("빌드 manifest: 불일치")
            for problem in result["manifest_check"]["problems"]:
                print(f"- {problem}")
            return 1
    if result["baseline_status"] == "unchanged":
        print("기준 스냅샷: 변경 없음")
    elif result["baseline_status"] == "changed":
        print("기준 스냅샷: 파일 바이트가 변경됨 (변경 원인이나 호환성 문제를 뜻하지는 않음)")
    if result["saved_baseline"]:
        print(f"기준 스냅샷 저장: {result['saved_baseline']}")
    print("읽기 전용 검사이며 DLL 설치/교체/패치/활성화는 수행하지 않았습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
