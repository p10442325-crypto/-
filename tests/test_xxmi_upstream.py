from __future__ import annotations

import unittest

from scripts.check_xxmi_upstream import (
    PINNED_COMMIT,
    UpstreamCheckError,
    check_upstream,
    render_report,
)

LATEST = "a" * 40


class UpstreamCheckerTests(unittest.TestCase):
    def test_identical_default_branch_reports_current(self):
        def fake_get(url, token):
            if url.endswith("/repos/SpectrumQT/XXMI-Libs-Package"):
                return {"default_branch": "main"}
            if "/commits?" in url:
                return [{
                    "sha": PINNED_COMMIT,
                    "html_url": "https://github.com/SpectrumQT/XXMI-Libs-Package/commit/" + PINNED_COMMIT,
                    "commit": {"author": {"date": "2026-12-01T00:00:00Z"}, "message": "Pinned"},
                }]
            raise AssertionError(url)

        result = check_upstream(fake_get)
        self.assertEqual(result["relationship"], "identical")
        self.assertFalse(result["review_required"])
        self.assertIn("Pinned revision is current", render_report(result))

    def test_ahead_revision_requires_review_but_is_never_applied(self):
        def fake_get(url, token):
            if url.endswith("/repos/SpectrumQT/XXMI-Libs-Package"):
                return {"default_branch": "main"}
            if "/commits?" in url:
                return [{
                    "sha": LATEST,
                    "html_url": "https://github.com/SpectrumQT/XXMI-Libs-Package/commit/" + LATEST,
                    "commit": {"author": {"date": "2026-12-05T00:00:00Z"}, "message": "New upstream change"},
                }]
            if "/compare/" in url:
                return {"status": "ahead", "ahead_by": 4, "behind_by": 0}
            raise AssertionError(url)

        result = check_upstream(fake_get)
        self.assertEqual(result["relationship"], "ahead")
        self.assertEqual(result["ahead_by"], 4)
        self.assertTrue(result["review_required"])
        self.assertFalse(result["automatic_changes_made"])

    def test_bad_latest_sha_fails_closed(self):
        def fake_get(url, token):
            if url.endswith("/repos/SpectrumQT/XXMI-Libs-Package"):
                return {"default_branch": "main"}
            return [{"sha": "bad-sha"}]

        with self.assertRaises(UpstreamCheckError):
            check_upstream(fake_get)


if __name__ == "__main__":
    unittest.main()
