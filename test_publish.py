import csv
import tempfile
import unittest
from pathlib import Path

import publish


class PublishTests(unittest.TestCase):
    def make_root(self, root):
        (root / "report.html").write_text("<!doctype html><p>Aggregate report</p>", encoding="utf-8")
        (root / "FINDINGS.md").write_text(
            "[Dashboard](report.html) · [Guide](README.md)\n"
            "\n<!-- end automatic summary -->\nPrivate note stays local.\n",
            encoding="utf-8",
        )
        (root / "history.csv").write_text(
            "timestamp,scope,thread_id,notes,rate_id,calls\n"
            "2026-12-23,workspace-secret,raw-thread,private note,public-rate,7\n",
            encoding="utf-8",
        )
        (root / "daily_history.csv").write_text(
            "day,calls\n2026-12-23,7\n", encoding="utf-8"
        )
        (root / "plan_history.csv").write_text(
            "window,used_pct\nWeekly,18.5\n", encoding="utf-8"
        )
        (root / "account_history.json").write_text("LOCAL ONLY", encoding="utf-8")

    def test_snapshot_publishes_only_aggregate_allowlist_and_strips_notes_and_scope(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_root(root)
            published = publish.publish_snapshot(root)

            self.assertEqual(
                set(published),
                {
                    "examples/report.html",
                    "examples/FINDINGS.md",
                    "examples/history.csv",
                    "examples/daily_history.csv",
                    "examples/plan_history.csv",
                },
            )
            findings = (root / "examples/FINDINGS.md").read_text(encoding="utf-8")
            self.assertIn("[Guide](../README.md)", findings)
            self.assertNotIn("Private note stays local", findings)
            with (root / "examples/history.csv").open(newline="", encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(
                rows,
                [{"timestamp": "2026-12-23", "rate_id": "public-rate", "calls": "7"}],
            )
            self.assertFalse((root / "examples/account_history.json").exists())

    def test_private_ids_and_credentials_are_rejected(self):
        for text in (
            "<p>turn_id=raw-thread</p>",
            "<p>support@example.com</p>",
            "<p>Bearer abcdefghijklmnopqrstuvwxyz123456</p>",
            "<p>Manual bill period 2026-12-01 to 2027-01-01: paid USD 20.00</p>",
            "<p>About 2.0× ₹20 at ₹85/USD</p>",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                publish.validate_public_text(text)

    def test_missing_summary_boundary_does_not_write_examples(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "report.html").write_text("<p>Aggregate report</p>", encoding="utf-8")
            (root / "FINDINGS.md").write_text("No boundary.", encoding="utf-8")
            with self.assertRaises(ValueError):
                publish.publish_snapshot(root)
            self.assertFalse((root / "examples").exists())

    def test_root_findings_only_publish_when_no_local_notes_follow_summary(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "FINDINGS.md"
            path.write_text("Summary\n\n<!-- end automatic summary -->\n", encoding="utf-8")
            self.assertTrue(publish.root_findings_publishable(root))
            path.write_text(
                "Summary\n\n<!-- end automatic summary -->\nPrivate note.\n",
                encoding="utf-8",
            )
            self.assertFalse(publish.root_findings_publishable(root))


if __name__ == "__main__":
    unittest.main()
