"""Check anonymized safety observations. No network or third-party libraries."""
import argparse
import csv
from collections import Counter
from datetime import date
import json
from pathlib import Path
import re
import sys

FIELDS = ("id", "observed_on", "category", "status", "due_on", "closed_on")
CATEGORIES = {"fall", "electrical", "lifting", "fire", "traffic", "other"}
STATES = {"open", "closed"}
ID_PATTERN = re.compile(r"[A-Z][A-Z0-9-]{0,31}")

def iso(value):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError
    return date.fromisoformat(value)

def inspect(path, as_of):
    totals, by_category = Counter(), {}
    errors, seen = [], set()
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = csv.reader(handle, strict=True)
        header = next(rows, [])
        if len(header) != len(FIELDS) or set(header) != set(FIELDS):
            return {}, ["header: expected exactly " + ",".join(FIELDS)]
        for values in rows:
            if not values:
                continue
            line = rows.line_num
            if len(values) != len(header):
                errors.append(f"line {line}: unexpected column count")
                continue
            row = dict(zip(header, (x.strip() for x in values)))
            size = len(errors)
            def error(message):
                errors.append(f"line {line}: {message}")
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
            observed, due, closed = (dates.get(x) for x in ("observed_on", "due_on", "closed_on"))
            if observed and due and due < observed:
                error("due_on: earlier than observation")
            if status == "closed" and not row["closed_on"]:
                error("closed_on: required for closed observations")
            if status == "open" and row["closed_on"]:
                error("closed_on: leave blank for open observations")
            if observed and closed and closed < observed:
                error("closed_on: earlier than observation")
            if len(errors) != size or observed > as_of:
                continue
            state = "closed" if closed and closed <= as_of else "open"
            group = by_category.setdefault(category, Counter())
            for counts in (totals, group):
                counts[state] += 1
                if state == "open":
                    if due is None:
                        counts["no_due"] += 1
                    elif due < as_of:
                        counts["overdue"] += 1
    def count_row(counter):
        return {k: counter[k] for k in ("open", "closed", "overdue", "no_due")}
    return {"as_of": as_of.isoformat(), "totals": count_row(totals),
            "by_category": {k: count_row(v) for k, v in sorted(by_category.items())}}, errors

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_file", type=Path)
    parser.add_argument("--as-of", required=True, metavar="YYYY-MM-DD")
    args = parser.parse_args(argv)
    csv.field_size_limit(64 * 1024)
    try:
        cutoff = iso(args.as_of)
    except ValueError:
        parser.error("--as-of must be a valid YYYY-MM-DD date")
    try:
        report, errors = inspect(args.csv_file, cutoff)
    except (OSError, UnicodeError, csv.Error):
        print("Cannot read input. Check the file, UTF-8 encoding and CSV format.", file=sys.stderr)
        return 2
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0

if __name__ == "__main__":
    sys.exit(main())
