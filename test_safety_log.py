import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
HEADER = "id,observed_on,category,status,due_on,closed_on\n"

def run(path, cutoff="2026-11-10"):
    return subprocess.run([sys.executable, str(ROOT / "safety_log.py"),
                           str(path), "--as-of", cutoff],
                          capture_output=True, text=True, timeout=5)

class CommandTests(unittest.TestCase):
    def rows(self, data, cutoff="2026-11-10"):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "input.csv"
            file.write_text(data, encoding="utf-8-sig")
            return run(file, cutoff)

    def test_sample_and_due_today(self):
        result = run(ROOT / "examples/sample.csv")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["totals"],
                         {"open": 2, "closed": 1, "overdue": 1, "no_due": 0})

    def test_historical_cutoff_and_future_close(self):
        result = self.rows(HEADER + "A,2026-11-01,fall,closed,2026-11-02,2026-11-11\n"
                           "B,2026-11-12,fire,open,,\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["totals"],
                         {"open": 1, "closed": 0, "overdue": 1, "no_due": 0})

    def test_duplicate_and_invalid_dates(self):
        result = self.rows(HEADER + "A,2026-11-01,fire,open,,\n"
                           "A,2026-11-31,fall,closed,,\n")
        self.assertEqual(result.returncode, 2)
        self.assertIn("id: duplicate", result.stderr)
        self.assertIn("observed_on:", result.stderr)
        self.assertIn("closed_on:", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_no_personal_data_header_allowed(self):
        result = self.rows(HEADER.replace("closed_on", "worker_name"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("header:", result.stderr)

    def test_malformed_csv(self):
        result = self.rows(HEADER + '"unclosed\n')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")

    def test_invalid_cutoff(self):
        result = self.rows(HEADER, "20261110")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--as-of", result.stderr)

    def test_conflicting_state_and_dates(self):
        result = self.rows(HEADER + "B,2026-11-05,lifting,open,2026-11-04,2026-11-02\n")
        self.assertEqual(result.returncode, 2)
        self.assertIn("due_on: earlier", result.stderr)
        self.assertIn("closed_on: earlier", result.stderr)
        self.assertIn("leave blank", result.stderr)

    def test_invalid_row_values_and_paths_are_not_echoed(self):
        marker = "not-for-output@example.invalid"
        result = self.rows(HEADER + f"{marker},2026-11-01,{marker},open,,\n")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(marker, result.stderr)
        self.assertNotIn("input.csv", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_success_omits_ids(self):
        result = self.rows(HEADER + "NEVER-SHARE-IDENTIFIER,2026-11-01,fall,open,,\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("NEVER-SHARE-IDENTIFIER", result.stdout)
        self.assertEqual(json.loads(result.stdout)["totals"]["open"], 1)

    def test_no_due_counts_only_open_rows_as_of_cutoff(self):
        result = self.rows(HEADER + "A,2026-11-01,fall,open,,\n"
                           "B,2026-11-01,fall,closed,,2026-11-08\n"
                           "C,2026-11-01,electrical,closed,,2026-11-12\n"
                           "D,2026-11-01,fire,open,2026-11-10,\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["totals"],
                         {"open": 3, "closed": 1, "overdue": 0, "no_due": 2})
        self.assertEqual(report["by_category"]["fall"]["no_due"], 1)
        self.assertEqual(report["by_category"]["electrical"]["no_due"], 1)
        self.assertEqual(report["by_category"]["fire"]["no_due"], 0)
