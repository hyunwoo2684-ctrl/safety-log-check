import contextlib
from datetime import date
import io
import json
import os
from pathlib import Path
import subprocess
import stat
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest import mock

import safety_log

ROOT = Path(__file__).resolve().parent
HEADER = "id,observed_on,category,status,due_on,closed_on\n"


def run(path, cutoff="2026-11-10", *extra):
    return subprocess.run([sys.executable, str(ROOT / "safety_log.py"),
                           str(path), "--as-of", cutoff, *extra],
                          capture_output=True, text=True, timeout=5)


class CommandTests(unittest.TestCase):
    def rows(self, data, cutoff="2026-11-10", *extra):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "input.csv"
            file.write_text(data, encoding="utf-8-sig")
            return run(file, cutoff, *extra)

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

    def test_compare_two_snapshots(self):
        data = (HEADER + "SYNTHETIC-A,2026-11-01,fall,closed,2026-11-02,2026-11-08\n"
                "SYNTHETIC-B,2026-11-07,fire,open,,\n"
                "SYNTHETIC-C,2026-11-11,lifting,open,,\n")
        result = self.rows(data, "2026-11-10", "--compare-to", "2026-11-05")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("SYNTHETIC-", result.stdout)
        self.assertNotIn("input.csv", result.stdout)
        report = json.loads(result.stdout)
        self.assertEqual(report["totals"], {"open": 1, "closed": 1, "overdue": 0, "no_due": 1})
        comp = report["comparison"]
        self.assertEqual(comp["previous"]["as_of"], "2026-11-05")
        self.assertEqual(comp["previous"]["totals"],
                         {"open": 1, "closed": 0, "overdue": 1, "no_due": 0})
        self.assertEqual(set(comp["previous"]["by_category"]), {"fall"})
        self.assertEqual(comp["delta"], {
            "totals": {"open": 0, "closed": 1, "overdue": -1, "no_due": 1},
            "by_category": {
                "fall": {"open": -1, "closed": 1, "overdue": -1, "no_due": 0},
                "fire": {"open": 1, "closed": 0, "overdue": 0, "no_due": 1},
            },
        })

    def test_compare_requires_valid_earlier_date(self):
        for previous in ("2026-11-10", "2026-11-11", "2026-02-30", ""):
            with self.subTest(previous=previous):
                result = self.rows(HEADER, "2026-11-10", "--compare-to", previous)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--compare-to", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_compare_is_opt_in(self):
        path = ROOT / "examples/sample.csv"
        plain = run(path)
        compared = run(path, "2026-11-10", "--compare-to", "2026-11-08")
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertEqual(compared.returncode, 0, compared.stderr)
        expected = {
            "as_of": "2026-11-10",
            "totals": {"open": 2, "closed": 1, "overdue": 1, "no_due": 0},
            "by_category": {
                "electrical": {"open": 0, "closed": 1, "overdue": 0, "no_due": 0},
                "fall": {"open": 1, "closed": 0, "overdue": 1, "no_due": 0},
                "traffic": {"open": 1, "closed": 0, "overdue": 0, "no_due": 0},
            },
        }
        plain_data = json.loads(plain.stdout)
        self.assertEqual(plain_data, expected)
        actual = json.loads(compared.stdout)
        self.assertIn("comparison", actual)
        del actual["comparison"]
        self.assertEqual(actual, expected)

    def test_invalid_cli_does_not_echo_arguments(self):
        marker = "--synthetic-private-argument"
        result = self.rows(HEADER, "2026-11-10", marker)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(marker, result.stderr)
        self.assertNotIn("input.csv", result.stderr)
        self.assertIn("--help", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_invalid_date_values_and_missing_paths_are_not_echoed(self):
        secret_date = "SECRET-PRIVATE-DATE"
        bad_as_of = self.rows(HEADER, secret_date)
        self.assertEqual(bad_as_of.returncode, 2)
        self.assertNotIn(secret_date, bad_as_of.stderr)
        self.assertEqual(bad_as_of.stdout, "")

        bad_compare = self.rows(HEADER, "2026-11-10", "--compare-to", secret_date)
        self.assertEqual(bad_compare.returncode, 2)
        self.assertNotIn(secret_date, bad_compare.stderr)
        self.assertEqual(bad_compare.stdout, "")

        secret_path = ROOT / "NONEXISTENT_PRIVATE_SITE_999.csv"
        missing = run(secret_path)
        self.assertEqual(missing.returncode, 2)
        self.assertNotIn("NONEXISTENT_PRIVATE_SITE_999", missing.stderr)
        self.assertEqual(missing.stdout, "")

    def test_duplicate_date_options_rejected(self):
        dup_as_of = self.rows(HEADER, "BADPRIVATE", "--as-of", "2026-11-10")
        self.assertEqual(dup_as_of.returncode, 2)
        self.assertNotIn("BADPRIVATE", dup_as_of.stderr)
        self.assertIn("--as-of", dup_as_of.stderr)
        self.assertEqual(dup_as_of.stdout, "")

        dup_compare = self.rows(HEADER, "2026-11-10",
                                "--compare-to", "2026-11-05",
                                "--compare-to", "2026-11-06")
        self.assertEqual(dup_compare.returncode, 2)
        self.assertIn("--compare-to", dup_compare.stderr)
        self.assertEqual(dup_compare.stdout, "")

    def test_empty_export_is_distinct_from_historical_zero(self):
        blank = self.rows(HEADER + "\n")
        future = self.rows(HEADER + "A,2026-11-12,fall,open,,\n")
        self.assertEqual(blank.returncode, 0)
        self.assertEqual(future.returncode, 0)
        self.assertEqual(blank.stdout, future.stdout)
        self.assertEqual(blank.stderr.strip(), "No observation rows supplied.")
        self.assertEqual(future.stderr, "")

        blank_cmp = self.rows(HEADER + "\n", "2026-11-10", "--compare-to", "2026-11-05")
        future_cmp = self.rows(HEADER + "A,2026-11-12,fall,open,,\n",
                               "2026-11-10", "--compare-to", "2026-11-05")
        self.assertEqual(blank_cmp.returncode, 0)
        self.assertEqual(future_cmp.returncode, 0)
        self.assertEqual(blank_cmp.stdout, future_cmp.stdout)
        self.assertEqual(blank_cmp.stderr.strip(), "No observation rows supplied.")
        self.assertEqual(future_cmp.stderr, "")

    def test_zero_byte_and_bom_only_csv_fail_header_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            zero = Path(tmp) / "zero.csv"
            zero.write_bytes(b"")
            self.assertEqual(zero.stat().st_size, 0)
            res_zero = run(zero)
            self.assertEqual(res_zero.returncode, 2)
            self.assertIn("header:", res_zero.stderr)
            self.assertEqual(res_zero.stdout, "")

            bom = Path(tmp) / "bom.csv"
            bom.write_bytes(b"\xef\xbb\xbf")
            self.assertEqual(bom.stat().st_size, 3)
            res_bom = run(bom)
            self.assertEqual(res_bom.returncode, 2)
            self.assertIn("header:", res_bom.stderr)
            self.assertEqual(res_bom.stdout, "")

    def test_remote_device_and_nul_paths_rejected_before_open(self):
        bad_paths = (
            r"\\private-server\share\obs.csv",
            "//private-server/share/obs.csv",
            r"\/private-server/share/obs.csv",
            r"\\?\UNC\private-server\share\obs.csv",
            r"\\.\pipe\private",
            r"\\?\C:\private\trailing_dot.",
            "private\x00path.csv",
            "CON.csv",
            "CONIN$",
            "CONOUT$",
            "NUL",
            "D:NUL.csv",
            "AUX.txt",
            "COM1",
            "sub/LPT1.csv",
        )
        # Instrument only the path guard, not argparse/gettext's locale lookups.
        ensure_local_path = safety_log._ensure_local_path

        def guard_without_stat(path):
            with mock.patch("os.stat",
                            side_effect=AssertionError("stat must not be called")), \
                    mock.patch("os.lstat",
                               side_effect=AssertionError("lstat must not be called")):
                return ensure_local_path(path)

        for bad_path in bad_paths:
            with self.subTest(bad_path=bad_path):
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.object(safety_log, "_read_validated_file",
                                       side_effect=AssertionError("read must not be called")), \
                        mock.patch.object(safety_log, "_ensure_local_path",
                                          side_effect=guard_without_stat), \
                        contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(err):
                    rc = safety_log.main([bad_path, "--as-of", "2026-11-10"])
                self.assertEqual(rc, 2)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("Cannot read input.", err.getvalue())
                self.assertNotIn("private", err.getvalue())
                self.assertNotIn("Traceback", err.getvalue())

    def test_multi_hop_symlink_loop_and_local_extended_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "local.csv"
            sample.write_text(HEADER + "A,2026-11-01,fall,open,,\n", encoding="utf-8")
            dir1, dir2 = Path(tmp) / "dir1", Path(tmp) / "dir2"
            loop_a, loop_b = Path(tmp) / "loop_a", Path(tmp) / "loop_b"

            def reject(path, link_map, message):
                mapping = {os.path.normcase(str(key)): value for key, value in link_map.items()}
                with mock.patch.object(safety_log, "_read_link_if_any",
                                       side_effect=lambda p: mapping.get(os.path.normcase(str(p)))), \
                        mock.patch("os.stat", side_effect=AssertionError("stat must not be called")):
                    with self.assertRaisesRegex(OSError, message):
                        safety_log._ensure_local_path(path)

            reject(dir1 / "obs.csv", {dir1: "dir2", dir2: r"\\remote-host\share"},
                   "remote or invalid path")
            reject(loop_a / "obs.csv", {loop_a: str(loop_b), loop_b: str(loop_a)},
                   "too many symlink levels")
            local_link = Path(tmp) / "local_link.csv"
            extended_target = "\\\\?\\" + str(sample.resolve()) if os.name == "nt" else str(sample.resolve())
            real_link = safety_log._read_link_if_any
            with mock.patch.object(safety_log, "_read_link_if_any",
                                   side_effect=lambda p: extended_target
                                   if os.path.normcase(str(p)) == os.path.normcase(str(local_link))
                                   else real_link(p)):
                report, errors, has_rows = safety_log.inspect(local_link, date(2026, 11, 10))
            self.assertEqual(errors, [])
            self.assertTrue(has_rows)
            self.assertEqual(report["totals"]["open"], 1)

    def test_windows_link_metadata_fails_closed(self):
        # The Windows metadata helper is isolated from pathlib's platform selection.
        fake = "synthetic-path"
        for tag in (0, 0x9000001A, 0xA000001D):
            with self.subTest(tag=tag), mock.patch("os.name", "nt"), \
                    mock.patch("os.lstat", return_value=SimpleNamespace(
                        st_file_attributes=safety_log.FILE_ATTRIBUTE_REPARSE_POINT,
                        st_reparse_tag=tag)), mock.patch("os.readlink") as read:
                with self.assertRaisesRegex(OSError, "unsupported reparse"):
                    safety_log._read_link_if_any(fake)
                read.assert_not_called()
        for tag in safety_log.WINDOWS_LINK_TAGS:
            fake_stat = SimpleNamespace(st_file_attributes=safety_log.FILE_ATTRIBUTE_REPARSE_POINT,
                                        st_reparse_tag=tag)
            with self.subTest(tag=tag), mock.patch("os.name", "nt"), \
                    mock.patch("os.lstat", return_value=fake_stat), \
                    mock.patch("os.readlink", return_value=r"\\synthetic-host\share"):
                self.assertEqual(safety_log._read_link_if_any(fake), r"\\synthetic-host\share")
            with mock.patch("os.name", "nt"), mock.patch("os.lstat", return_value=fake_stat), \
                    mock.patch("os.readlink", side_effect=OSError("cannot inspect")):
                with self.assertRaises(OSError):
                    safety_log._read_link_if_any(fake)
        with mock.patch("os.name", "nt"), mock.patch("os.lstat", side_effect=OSError("unreadable")):
            with self.assertRaises(OSError):
                safety_log._read_link_if_any(fake)

    def test_windows_root_relative_and_drive_relative_paths_rejected(self):
        for value in (r"\obs.csv", "/obs.csv", "C:obs.csv", "C:",
                      r"C:\obs.csv:hidden", r"C:\obs.csv. ", r"\folder\..\obs.csv"):
            with self.subTest(value=value), mock.patch("os.name", "nt"):
                with self.assertRaises(OSError):
                    safety_log._validate_raw_path(value)
        with mock.patch("os.name", "nt"):
            safety_log._validate_raw_path(r"C:\local\obs.csv")
            safety_log._validate_raw_path(r"relative\obs.csv")

    def test_relative_path_expanded_to_unc_rejected_before_metadata(self):
        with mock.patch("os.name", "nt"), mock.patch("os.path.isabs", return_value=False), \
                mock.patch("os.path.abspath", return_value=r"\\synthetic-host\share\obs.csv"), \
                mock.patch("os.lstat", side_effect=AssertionError("metadata must not be read")):
            with self.assertRaisesRegex(OSError, "remote or invalid path"):
                safety_log._ensure_local_path("obs.csv")

    def test_header_only_without_blank_row(self):
        result = self.rows(HEADER)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["totals"],
                         {"open": 0, "closed": 0, "overdue": 0, "no_due": 0})
        self.assertEqual(result.stderr.strip(), "No observation rows supplied.")

    def test_parent_traversal_and_extended_dot_paths_rejected(self):
        for value in ("link/../obs.csv", r"C:\link\..\obs.csv",
                      r"\\?\C:\link\.\obs.csv", r"\\?\C:\link\..\obs.csv"):
            with self.subTest(value=value):
                with self.assertRaises(OSError):
                    safety_log._validate_raw_path(value)

    def test_changed_file_and_input_size_rejected_before_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            original, other = Path(tmp) / "first.csv", Path(tmp) / "second.csv"
            original.write_text(HEADER, encoding="utf-8")
            other.write_text(HEADER + "A,2026-11-01,fall,open,,\n", encoding="utf-8")
            _, expected = safety_log._ensure_local_path(original)
            with self.assertRaisesRegex(OSError, "input changed"):
                safety_log._read_validated_file(other, expected)
            with mock.patch.object(safety_log, "MAX_INPUT_BYTES", 10), \
                    mock.patch("os.open", side_effect=AssertionError("open must not be called")):
                with self.assertRaisesRegex(OSError, "input too large"):
                    safety_log._read_validated_file(original, expected)

    def test_real_local_link_and_ambiguous_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / "real"
            real.mkdir()
            sample = real / "local.csv"
            sample.write_text(HEADER + "A,2026-11-01,fall,open,,\n", encoding="utf-8")
            link = root / "link"
            try:
                link.symlink_to(real, target_is_directory=True)
            except OSError as exc:
                if os.name == "nt" and getattr(exc, "winerror", None) in (5, 1314):
                    self.skipTest("local symlink creation not permitted")
                raise
            report, errors, _ = safety_log.inspect(link / "local.csv", date(2026, 11, 10))
            self.assertEqual(errors, [])
            self.assertEqual(report["totals"]["open"], 1)
            result = run(str(link) + "/../local.csv")
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")

    def test_output_stream_failures_handled_safely(self):
        class FailWriteStream:
            def write(self, _text):
                raise OSError("disk full")

            def flush(self):
                return None

        class FailFlushStream:
            def write(self, text):
                return len(text)

            def flush(self):
                raise OSError("flush failed")

        class ZeroWriteStream:
            def write(self, _text):
                return 0

            def flush(self):
                return None

        class NoneWriteStream:
            def write(self, _text):
                return None

            def flush(self):
                return None

        class UnicodeFailStream:
            def write(self, _text):
                raise UnicodeEncodeError("ascii", "x", 0, 1, "bad")

            def flush(self):
                return None

        closed = io.StringIO()
        closed.close()

        for label, bad_stdout in (
            ("write_oserror", FailWriteStream()),
            ("flush_oserror", FailFlushStream()),
            ("zero_write", ZeroWriteStream()),
            ("none_write", NoneWriteStream()),
            ("unicode_error", UnicodeFailStream()),
            ("closed_stream", closed),
            ("none_stream", None),
        ):
            with self.subTest(label=label):
                err = io.StringIO()
                with mock.patch.object(sys, "stdout", bad_stdout), \
                        contextlib.redirect_stderr(err):
                    rc = safety_log.main([str(ROOT / "examples/sample.csv"), "--as-of", "2026-11-10"])
                self.assertEqual(rc, 2)
                self.assertIn("Cannot write output.", err.getvalue())
                self.assertNotIn("Traceback", err.getvalue())
                self.assertNotIn(str(ROOT), err.getvalue())

        # Empty-CSV stderr notice failure must not return 0
        with tempfile.TemporaryDirectory() as tmp:
            header_only = Path(tmp) / "empty.csv"
            header_only.write_text(HEADER, encoding="utf-8")
            out = io.StringIO()
            with mock.patch.object(sys, "stderr", FailWriteStream()), \
                    contextlib.redirect_stdout(out):
                rc = safety_log.main([str(header_only), "--as-of", "2026-11-10"])
            self.assertEqual(rc, 2)
            self.assertEqual(out.getvalue(), "")

        # --help output failure (FailWriteStream and stdout=None) must exit 2
        for bad_help_out in (FailWriteStream(), None):
            err = io.StringIO()
            with mock.patch.object(sys, "stdout", bad_help_out), \
                    contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as ctx:
                    safety_log.main(["--help"])
            self.assertEqual(ctx.exception.code, 2)
            self.assertIn("Cannot write output.", err.getvalue())

    def test_real_subprocess_broken_pipe_exits_2_without_traceback(self):
        r_fd, w_fd = os.pipe()
        os.close(r_fd)
        try:
            proc = subprocess.Popen(
                [sys.executable, "-B", str(ROOT / "safety_log.py"),
                 str(ROOT / "examples/sample.csv"), "--as-of", "2026-11-10"],
                stdout=w_fd,
                stderr=subprocess.PIPE,
            )
        finally:
            os.close(w_fd)
        _, stderr_bytes = proc.communicate(timeout=5)
        stderr_data = stderr_bytes.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("Traceback", stderr_data)
        self.assertNotIn("Exception ignored", stderr_data)
        self.assertNotIn(str(ROOT), stderr_data)

    def test_error_limit_boundaries_and_trailing_parse_error_preservation(self):
        # Exactly 99 and 100 errors: no limit notice
        for count in (99, 100):
            with self.subTest(count=count):
                bad_rows = "".join(f"OBS-{i:03d},2026-11-01,unknown,open,,\n" for i in range(count))
                result = self.rows(HEADER + bad_rows)
                self.assertEqual(result.returncode, 2)
                lines = result.stderr.strip().splitlines()
                self.assertEqual(len(lines), count)
                self.assertNotIn("error limit", result.stderr)

        # 101 column-count errors: capped at 100 + 1 limit line
        bad_cols = "".join("A,2026-11-01\n" for _ in range(101))
        res_101 = self.rows(HEADER + bad_cols)
        self.assertEqual(res_101.returncode, 2)
        lines_101 = res_101.stderr.strip().splitlines()
        self.assertEqual(len(lines_101), safety_log.MAX_ERRORS + 1)
        self.assertIn("error limit", lines_101[-1])

        # Trailing CSV parse error after earlier errors must preserve earlier errors
        prior_and_broken = HEADER + "A,2026-11-01\n" * 5 + '"unclosed\n'
        res_preserve = self.rows(prior_and_broken)
        self.assertEqual(res_preserve.returncode, 2)
        self.assertIn("line 2: unexpected column count", res_preserve.stderr)
        self.assertIn("input unreadable after earlier errors", res_preserve.stderr)

        # Trailing CSV parse error right after 100 errors preserves all 100 errors
        hundred_and_broken = HEADER + "A,2026-11-01\n" * 100 + '"unclosed\n'
        res_hundred = self.rows(hundred_and_broken)
        self.assertEqual(res_hundred.returncode, 2)
        lines_h = res_hundred.stderr.strip().splitlines()
        self.assertEqual(len(lines_h), safety_log.MAX_ERRORS + 1)
        self.assertIn("input unreadable after earlier errors", lines_h[-1])

    def test_inspect_rejects_non_earlier_compare_to(self):
        with self.assertRaises(ValueError):
            safety_log.inspect(ROOT / "examples/sample.csv",
                               date(2026, 11, 5), date(2026, 11, 10))
        with self.assertRaises(ValueError):
            safety_log.inspect(ROOT / "examples/sample.csv",
                               date(2026, 11, 5), date(2026, 11, 5))


if __name__ == "__main__":
    unittest.main()
