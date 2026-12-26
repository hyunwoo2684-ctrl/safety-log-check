"""Check anonymized safety observations. No network or third-party libraries."""
import argparse
import csv
from collections import Counter
from datetime import date
import io
import json
import ntpath
import os
from pathlib import Path
import re
import stat
import sys

FIELDS = ("id", "observed_on", "category", "status", "due_on", "closed_on")
CATEGORIES = {"fall", "electrical", "lifting", "fire", "traffic", "other"}
STATES = {"open", "closed"}
ID_PATTERN = re.compile(r"[A-Z][A-Z0-9-]{0,31}")
FIELD_SIZE_LIMIT = 64 * 1024
MAX_INPUT_BYTES = 8 * 1024 * 1024
MAX_ERRORS = 100
MAX_SYMLINK_HOPS = 40
METRICS = ("open", "closed", "overdue", "no_due")
LOCAL_EXTENDED_PREFIX = re.compile(r"^\\\\\?\\([A-Za-z]:)(?:\\|$)")
FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
WINDOWS_LINK_TAGS = {0xA0000003, 0xA000000C}
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
    *{f"COM{i}" for i in range(10)},
    *{f"LPT{i}" for i in range(10)},
    "COM\u00b9", "COM\u00b2", "COM\u00b3",
    "LPT\u00b9", "LPT\u00b2", "LPT\u00b3",
}


def iso(value):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError
    return date.fromisoformat(value)


def _strip_local_extended(raw):
    if LOCAL_EXTENDED_PREFIX.match(raw):
        return raw[4:]
    return raw


def _has_remote_or_device_prefix(raw):
    return "\x00" in raw or raw.startswith(("\\\\", "//", "\\/", "/\\", "\\??\\"))


def _has_reserved_device_name(raw):
    check = _strip_local_extended(raw)
    for part in re.split(r"[\\/]+", check):
        if not part:
            continue
        if re.fullmatch(r"[A-Za-z]:", part):
            continue
        if re.match(r"^[A-Za-z]:", part):
            part = part[2:]
            if not part:
                continue
        base = part.split(":", 1)[0].split(".", 1)[0].rstrip(" .").upper()
        if base in WINDOWS_RESERVED_NAMES:
            return True
    return False


def _validate_windows_spelling(raw):
    drive, tail = ntpath.splitdrive(raw)
    if drive and (not re.fullmatch(r"[A-Za-z]:", drive)
                  or not tail.startswith(("\\", "/"))):
        raise OSError("drive-relative or unsupported path")
    if not drive and tail.startswith(("\\", "/")):
        raise OSError("root-relative path")
    for part in re.split(r"[\\/]+", tail):
        if part in ("", "."):
            continue
        if ":" in part or part.endswith((".", " ")):
            raise OSError("ambiguous Windows path")


def _validate_raw_path(raw):
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise OSError("invalid path")
    extended = bool(LOCAL_EXTENDED_PREFIX.match(raw))
    check = _strip_local_extended(raw)
    if _has_remote_or_device_prefix(check) or _has_reserved_device_name(check):
        raise OSError("remote or invalid path")
    parts = re.split(r"[\\/]+", check)
    if ".." in parts:
        raise OSError("parent traversal is not supported")
    if extended and any(p == "." or p.endswith((".", " ")) for p in parts if p):
        raise OSError("ambiguous extended path")
    if extended and os.name != "nt":
        raise OSError("Windows extended path on non-Windows host")
    if os.name == "nt":
        _validate_windows_spelling(check)


def _read_link_if_any(path_str):
    # Never suppress a failed link inspection. lstat exposes name-surrogate
    # reparse tags on Windows; unsupported tags are rejected conservatively.
    st = os.lstat(path_str)
    if os.name == "nt":
        attrs = getattr(st, "st_file_attributes", 0)
        tag = getattr(st, "st_reparse_tag", 0)
        if attrs & FILE_ATTRIBUTE_REPARSE_POINT or tag:
            if tag not in WINDOWS_LINK_TAGS:
                raise OSError("unsupported reparse point")
            return os.readlink(path_str)
    elif stat.S_ISLNK(st.st_mode):
        return os.readlink(path_str)
    return None


def _ensure_local_path(path):
    raw = os.fspath(path)
    _validate_raw_path(raw)
    is_extended = bool(LOCAL_EXTENDED_PREFIX.match(raw))
    current = _strip_local_extended(raw)
    if not os.path.isabs(current):
        current = os.path.abspath(current)
        _validate_raw_path(current)
        current = _strip_local_extended(current)
    elif os.name == "nt" and not is_extended:
        current = os.path.normpath(current)
    hops = 0
    while True:
        _validate_raw_path(current)
        parts = Path(current).parts
        if not parts:
            raise OSError("invalid path")
        prefix = Path(parts[0])
        expanded = False
        for idx in range(1, len(parts)):
            prefix = prefix / parts[idx]
            prefix_str = os.fspath(prefix)
            _validate_raw_path(prefix_str)
            target = _read_link_if_any(prefix_str)
            if target is not None:
                hops += 1
                if hops > MAX_SYMLINK_HOPS:
                    raise OSError("too many symlink levels")
                _validate_raw_path(target)
                target = _strip_local_extended(target)
                if not os.path.isabs(target):
                    target = os.path.join(os.path.dirname(prefix_str), target)
                remainder = parts[idx + 1:]
                current = os.path.join(target, *remainder) if remainder else target
                if os.name == "nt":
                    current = os.path.normpath(current)
                expanded = True
                break
        if not expanded:
            break
    normalized = os.path.normpath(current)
    _validate_raw_path(normalized)
    st = os.stat(normalized)
    if not stat.S_ISREG(st.st_mode):
        raise OSError("input is not a regular file")
    return Path(normalized), st


def _read_validated_file(path, expected):
    # O_NONBLOCK / O_NOFOLLOW, when available, reduce last-component
    # replacement risk; fstat detects a different opened object before read.
    # This is not an atomic traversal or a sandbox.
    if not expected.st_ino:
        raise OSError("input file identity unavailable")
    if expected.st_size > MAX_INPUT_BYTES:
        raise OSError("input too large")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        opened = os.fstat(fd)
        if (not stat.S_ISREG(opened.st_mode)
                or not opened.st_ino
                or not os.path.samestat(expected, opened)
                or opened.st_size > MAX_INPUT_BYTES):
            raise OSError("input changed or is not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            data = handle.read(MAX_INPUT_BYTES + 1)
        if len(data) > MAX_INPUT_BYTES:
            raise OSError("input too large")
        after = os.fstat(fd)
        if (not os.path.samestat(opened, after)
                or opened.st_size != after.st_size
                or opened.st_mtime_ns != after.st_mtime_ns):
            raise OSError("input changed while reading")
        return data
    finally:
        os.close(fd)


def _silence_stream(stream):
    if stream is not sys.stdout and stream is not sys.stderr:
        return
    try:
        fd = stream.fileno()
    except (OSError, ValueError, AttributeError):
        return
    if not isinstance(fd, int) or fd < 0:
        return
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, fd)
        finally:
            os.close(devnull)
    except OSError:
        pass


def _safe_write(stream, text):
    if stream is None:
        return False
    remaining = text
    try:
        while remaining:
            written = stream.write(remaining)
            if not isinstance(written, int) or written <= 0:
                return False
            remaining = remaining[written:]
        stream.flush()
    except OSError:
        _silence_stream(stream)
        return False
    except (ValueError, UnicodeError, AttributeError):
        return False
    return True


def snapshot(cutoff, totals, by_category):
    return {"as_of": cutoff.isoformat(), "totals": {k: totals[k] for k in METRICS},
            "by_category": {category: {k: counts[k] for k in METRICS}
                            for category, counts in sorted(by_category.items())}}


def difference(current, previous):
    def subtract(after, before):
        return {k: after.get(k, 0) - before.get(k, 0) for k in METRICS}

    after, before = current["by_category"], previous["by_category"]
    return {"totals": subtract(current["totals"], previous["totals"]),
            "by_category": {k: subtract(after.get(k, {}), before.get(k, {}))
                            for k in sorted(after.keys() | before.keys())}}


def inspect(path, as_of, compare_to=None):
    if compare_to is not None and compare_to >= as_of:
        raise ValueError("--compare-to must be earlier than --as-of")
    safe_path, expected = _ensure_local_path(path)
    data = _read_validated_file(safe_path, expected)
    cutoffs = (as_of,) if compare_to is None else (as_of, compare_to)
    summaries = [(cutoff, Counter(), {}) for cutoff in cutoffs]
    errors, seen = [], set()
    has_rows = False
    truncated = False
    previous_limit = csv.field_size_limit(FIELD_SIZE_LIMIT)
    try:
        with io.TextIOWrapper(io.BytesIO(data), encoding="utf-8-sig", newline="") as handle:
            rows = csv.reader(handle, strict=True)
            header = next(rows, [])
            if len(header) != len(FIELDS) or set(header) != set(FIELDS):
                return {}, ["header: expected exactly " + ",".join(FIELDS)], False
            try:
                for values in rows:
                    if not values:
                        continue
                    has_rows = True
                    line = rows.line_num
                    size = len(errors)

                    def error(message):
                        nonlocal truncated
                        if len(errors) >= MAX_ERRORS:
                            truncated = True
                            return
                        errors.append(f"line {line}: {message}")

                    if len(values) != len(header):
                        error("unexpected column count")
                        if truncated:
                            errors.append(
                                f"error limit ({MAX_ERRORS}) reached; remaining rows not checked"
                            )
                            break
                        continue
                    row = dict(zip(header, (x.strip() for x in values)))
                    key = row["id"]
                    if not ID_PATTERN.fullmatch(key):
                        error("id: use an anonymous uppercase ID (example OBS-001)")
                    elif key in seen:
                        error("id: duplicate")
                    else:
                        seen.add(key)
                    category = row["category"]
                    status = row["status"]
                    if category not in CATEGORIES:
                        error("category: unknown")
                    if status not in STATES:
                        error("status: must be open or closed")
                    dates = {}
                    for field in ("observed_on", "due_on", "closed_on"):
                        value = row[field]
                        if not value and field != "observed_on":
                            continue
                        try:
                            dates[field] = iso(value)
                        except ValueError:
                            error(f"{field}: use a valid YYYY-MM-DD date")
                    observed, due, closed = (
                        dates.get(x) for x in ("observed_on", "due_on", "closed_on")
                    )
                    if observed and due and due < observed:
                        error("due_on: earlier than observation")
                    if status == "closed" and not row["closed_on"]:
                        error("closed_on: required for closed observations")
                    if status == "open" and row["closed_on"]:
                        error("closed_on: leave blank for open observations")
                    if observed and closed and closed < observed:
                        error("closed_on: earlier than observation")
                    if truncated:
                        errors.append(
                            f"error limit ({MAX_ERRORS}) reached; remaining rows not checked"
                        )
                        break
                    if len(errors) != size:
                        continue
                    for cutoff, totals, by_category in summaries:
                        if observed > cutoff:
                            continue
                        state = "closed" if closed and closed <= cutoff else "open"
                        group = by_category.setdefault(category, Counter())
                        for counts in (totals, group):
                            counts[state] += 1
                            if state == "open":
                                if due is None:
                                    counts["no_due"] += 1
                                elif due < cutoff:
                                    counts["overdue"] += 1
            except (UnicodeError, csv.Error):
                if not errors:
                    raise
                errors.append("input unreadable after earlier errors")
    finally:
        csv.field_size_limit(previous_limit)
    report = snapshot(*summaries[0])
    if compare_to is not None:
        previous = snapshot(*summaries[1])
        report["comparison"] = {"previous": previous, "delta": difference(report, previous)}
    return report, errors, has_rows


class SingleValueAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.fail(f"{self.option_strings[0]} cannot be specified more than once")
        setattr(namespace, self.dest, values)


class SafeArgumentParser(argparse.ArgumentParser):
    def _write_or_exit(self, message, target):
        if not message:
            return
        if not _safe_write(target, message):
            if target is not sys.stderr:
                _safe_write(sys.stderr, "Cannot write output.\n")
            sys.exit(2)

    def print_help(self, file=None):
        target = sys.stdout if file is None else file
        self._write_or_exit(self.format_help(), target)

    def print_usage(self, file=None):
        target = sys.stderr if file is None else file
        self._write_or_exit(self.format_usage(), target)

    def _print_message(self, message, file=None):
        target = sys.stderr if file is None else file
        self._write_or_exit(message, target)

    def error(self, message):
        # argparse messages may quote user-supplied values or file paths.
        self.fail("invalid arguments; use --help for accepted options")

    def fail(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: {message}\n")


def main(argv=None):
    parser = SafeArgumentParser(prog="safety_log.py", description=__doc__,
                                allow_abbrev=False)
    parser.add_argument("csv_file")
    parser.add_argument("--as-of", required=True, metavar="YYYY-MM-DD",
                        action=SingleValueAction)
    parser.add_argument("--compare-to", metavar="YYYY-MM-DD",
                        action=SingleValueAction,
                        help="compare to an earlier reporting date")
    args = parser.parse_args(argv)
    try:
        cutoff = iso(args.as_of)
    except ValueError:
        parser.fail("--as-of must be a valid YYYY-MM-DD date")
    earlier = None
    if args.compare_to is not None:
        try:
            earlier = iso(args.compare_to)
        except ValueError:
            parser.fail("--compare-to must be a valid YYYY-MM-DD date")
        if earlier >= cutoff:
            parser.fail("--compare-to must be earlier than --as-of")
    try:
        report, errors, has_rows = inspect(args.csv_file, cutoff, earlier)
    except (OSError, UnicodeError, csv.Error, ValueError):
        _safe_write(
            sys.stderr,
            "Cannot read input. Check the file, UTF-8 encoding and CSV format.\n",
        )
        return 2
    if errors:
        _safe_write(sys.stderr, "\n".join(errors) + "\n")
        return 2
    if not has_rows:
        if not _safe_write(sys.stderr, "No observation rows supplied.\n"):
            return 2
    if not _safe_write(sys.stdout, json.dumps(report, indent=2) + "\n"):
        _safe_write(sys.stderr, "Cannot write output.\n")
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except KeyboardInterrupt:
        _safe_write(sys.stderr, "Interrupted.\n")
        sys.exit(130)
    except Exception:
        _safe_write(sys.stderr, "Unexpected error.\n")
        sys.exit(2)
