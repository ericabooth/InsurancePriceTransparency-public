#!/usr/bin/env python3
"""STAGE 5 (optional): did an insurer post files that its index does not list?

  python3 05_find_missed.py --inventory data/staging/curative_2026-12.csv --month 2026-10

Takes the file names in an inventory from a nearby month, puts every date of --month in place of their date, and asks the
server whether each file exists. Nothing is downloaded. Names without a date, and signed links, cannot be searched.
Two controls run first: a file in the inventory must be found, and the same name dated 1999 must not. If either fails the
answers mean nothing, and the script stops. At most 5 requests a second.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import re
import sys
import time

import tic_common as tc

DATE = re.compile(r"(?<!\d)(20\d\d)(-?)([01]\d)\2([0-3]\d)(?!\d)")


def with_date(url, y, m, d):
    """The link with every full date in it replaced; None when it has no date or is signed."""
    return None if "?" in url or not DATE.search(url) else DATE.sub(lambda g: f"{y}{g[2]}{m:02d}{g[2]}{d:02d}", url)


def exists(s, url):
    time.sleep(0.2)
    r = s.head(url, timeout=30, allow_redirects=True)
    return r.status_code == 200 and "text/html" not in r.headers.get("Content-Type", "")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--month", required=True, help="YYYY-MM")
    a = ap.parse_args(argv)
    y, m = map(int, a.month.split("-"))
    s = tc.session()
    with open(a.inventory, newline="", encoding="utf-8") as fh:
        urls = [r["location_url"] for r in csv.DictReader(fh) if r["file_type"] == "in_network"]
    names = [u for u in dict.fromkeys(urls) if with_date(u, y, m, 1)]
    print(f"{len(names)} of {len(set(urls))} file names can be searched")
    if not names:
        return 2
    if not exists(s, names[0]) or exists(s, with_date(names[0], 1999, 1, 1)):
        print("CONTROL FAILED: this server does not answer reliably, so the search was not run")
        return 2
    days, found = range(1, calendar.monthrange(y, m)[1] + 1), []
    hits = [d for d in days if exists(s, with_date(names[0], y, m, d))]  # find the dates with one name, then try every name
    for d in hits:
        found += [u for u in (with_date(n, y, m, d) for n in names) if exists(s, u)]
    print(f"dates that answered: {', '.join(f'{a.month}-{d:02d}' for d in hits) or 'none'}")
    print("\n".join(found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
