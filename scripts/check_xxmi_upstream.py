from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

REPOSITORY = "SpectrumQT/XXMI-Libs-Package"
PINNED_COMMIT = "78849a075731366c6e302353adff16bfcf23cf74"
API_ROOT = "https://api.github.com"


class UpstreamCheckError(RuntimeError):
    """Raised when the upstream revision cannot be checked safely."""


def _get_json(url: str, token: str | None = None) -> object:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "XXMI-Mod-Optimizer-Upstream-Checker",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, headers=headers)
    try:
        with urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise UpstreamCheckError(f"GitHub API 요청 실패: {exc}") from exc


def check_upstream(fetch_json=_get_json, token: str | None = None) -> dict:
    """Compare the pinned upstream commit with the repository's latest default-branch commit."""
    repository = fetch_json(f"{API_ROOT}/repos/{REPOSITORY}", token)
    if not isinstance(repository, dict):
        raise UpstreamCheckError("GitHub 저장소 응답 형식이 올바르지 않습니다.")
    branch = repository.get("default_branch")
    if not isinstance(branch, str) or not branch:
        raise UpstreamCheckError("upstream 기본 브랜치를 확인할 수 없습니다.")

    commits_url = (
        f"{API_ROOT}/repos/{REPOSITORY}/commits"
        f"?sha={quote(branch, safe='')}&per_page=1"
    )
    commits = fetch_json(commits_url, token)
    if not isinstance(commits, list) or not commits or not isinstance(commits[0], dict):
        raise UpstreamCheckError("upstream 최신 커밋 응답을 확인할 수 없습니다.")
    latest = commits[0]
    latest_sha = latest.get("sha")
    if not isinstance(latest_sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", latest_sha):
        raise UpstreamCheckError("upstream 최신 커밋 SHA 형식이 올바르지 않습니다.")

    commit_meta = latest.get("commit") if isinstance(latest.get("commit"), dict) else {}
    author_meta = commit_meta.get("author") if isinstance(commit_meta.get("author"), dict) else {}
    message = commit_meta.get("message", "")
    latest_url = latest.get("html_url") or f"https://github.com/{REPOSITORY}/commit/{latest_sha}"

    if latest_sha.casefold() == PINNED_COMMIT.casefold():
        relationship = "identical"
        ahead_by = behind_by = 0
        comparison_error = None
    else:
        compare_url = (
            f"{API_ROOT}/repos/{REPOSITORY}/compare/"
            f"{PINNED_COMMIT}...{latest_sha}"
        )
        try:
            comparison = fetch_json(compare_url, token)
            if not isinstance(comparison, dict):
                raise UpstreamCheckError("커밋 비교 응답 형식이 올바르지 않습니다.")
            relationship = comparison.get("status", "unknown")
            ahead_by = comparison.get("ahead_by")
            behind_by = comparison.get("behind_by")
            comparison_error = None
        except UpstreamCheckError as exc:
            relationship = "unknown"
            ahead_by = behind_by = None
            comparison_error = str(exc)

    return {
        "repository": REPOSITORY,
        "default_branch": branch,
        "pinned_commit": PINNED_COMMIT,
        "latest_commit": latest_sha,
        "latest_commit_url": latest_url,
        "latest_commit_date": author_meta.get("date"),
        "latest_commit_message": message.splitlines()[0] if isinstance(message, str) and message else "",
        "relationship": relationship,
        "ahead_by": ahead_by,
        "behind_by": behind_by,
        "comparison_error": comparison_error,
        "review_required": relationship != "identical",
        "automatic_changes_made": False,
    }


def render_report(result: dict) -> str:
    relationship = result["relationship"]
    if relationship == "identical":
        status = "Pinned revision is current."
    elif relationship == "ahead":
        status = f"Upstream has moved ahead by {result['ahead_by']} commit(s). Manual review required."
    elif relationship == "diverged":
        status = "Pinned and upstream histories have diverged. Manual review required."
    elif relationship == "behind":
        status = "Pinned revision is ahead of the current upstream branch. Verify branch history manually."
    else:
        status = "The latest upstream commit differs, but ancestry could not be confirmed. Manual review required."

    lines = [
        "## XXMI upstream revision check",
        "",
        f"- Repository: [{REPOSITORY}](https://github.com/{REPOSITORY})",
        f"- Default branch: `{result['default_branch']}`",
        f"- Pinned commit: `{result['pinned_commit']}`",
        f"- Latest commit: [`{result['latest_commit'][:12]}`]({result['latest_commit_url']})",
        f"- Latest commit date: {result['latest_commit_date'] or 'unknown'}",
        f"- Relationship: `{relationship}`",
        f"- Status: {status}",
        "",
        "**No source checkout, patch, build, or installed DLL was modified.**",
    ]
    if result["comparison_error"]:
        lines.extend(["", f"- Compare API note: {result['comparison_error']}"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="XXMI upstream 커밋이 고정 버전과 달라졌는지 확인합니다. 소스/DLL은 수정하지 않습니다."
    )
    parser.add_argument("--json", dest="json_path", type=Path, help="JSON 상태 보고서 저장 경로")
    parser.add_argument("--token", default=os.environ.get("GITHUB_TOKEN"), help="선택 사항: GitHub API 토큰")
    args = parser.parse_args(argv)

    try:
        result = check_upstream(token=args.token)
    except UpstreamCheckError as exc:
        print(f"XXMI upstream 확인 실패: {exc}", file=sys.stderr)
        return 2

    report = render_report(result)
    print(report)
    if args.json_path:
        args.json_path.parent.mkdir(parents=True, exist_ok=True)
        args.json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nJSON report: {args.json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
