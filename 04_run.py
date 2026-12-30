#!/usr/bin/env python3
"""STAGE 4: download each file in an inventory once, extract it, and add the results to two combined tables.

  python3 04_run.py --inventory data/staging/curative_2026-12.csv --codes config/target_codes.csv \
      --providers-filter config/npi_tx_xwalk.csv --out-dir data/staging/curative

location_url may also be a local path. Raw files are deleted after a successful extraction unless you pass --keep-raw.
<out-dir>/files.csv records every file: size, SHA-256, rows, and any error. Exit code 1 means at least one file failed.
Rerun with the same --out-dir to retry only the files that failed.
"""
from __future__ import annotations

import argparse
import csv
import os
import shutil
import subprocess
import sys

import tic_common as tc

EXTRACT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "02_extract.py")
LOG_COLS = ["key", "status", "bytes", "sha256", "rate_rows", "error"]


def rate_files(inventory):
    """{name of the file: link}. A signed link changes every time, so the part before the "?" identifies the file."""
    out = {}
    with open(inventory, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r.get("file_type") == "in_network" and r.get("location_url"):
                out.setdefault(r["location_url"].split("?")[0], r["location_url"])
    return out


def append(src, dst):
    """Add src's rows to dst, with the header only once. Returns the number of rows (not lines: names can hold line breaks)."""
    new = not os.path.exists(dst)
    with open(src, newline="", encoding="utf-8") as fin:
        rows = sum(1 for _ in csv.reader(fin)) - 1
        fin.seek(0)
        if not new:
            fin.readline()
        with open(dst, "a", newline="", encoding="utf-8") as fout:
            shutil.copyfileobj(fin, fout)
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--codes", default="", help="without it, every code is kept")
    ap.add_argument("--providers-filter", default="")
    ap.add_argument("--out-dir", default="data/staging/run")
    ap.add_argument("--limit", type=int, default=0, help="only the first N files, for a test")
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args(argv)
    os.makedirs(os.path.join(a.out_dir, "raw"), exist_ok=True)
    path = lambda name: os.path.join(a.out_dir, name)
    log = {}
    if os.path.exists(path("files.csv")):
        with open(path("files.csv"), newline="", encoding="utf-8") as fh:
            log = {r["key"]: r for r in csv.DictReader(fh)}
    files = rate_files(a.inventory)
    todo = [k for k in files if log.get(k, {}).get("status") != "ok"]
    tc.log(f"{len(files)} different rate files; {len(files) - len(todo)} already done")
    if a.limit and len(todo) > a.limit:
        tc.log(f"only the first {a.limit} (--limit): the result is a sample")
        todo = todo[:a.limit]
    sess, failed = tc.session(), 0
    for i, key in enumerate(todo, 1):
        url, name = files[key], tc.filename_from_url(key)
        tc.log(f"[{i}/{len(todo)}] {name}")
        web = url.startswith("http")
        local = os.path.join(a.out_dir, "raw", name) if web else url
        row = dict.fromkeys(LOG_COLS, "") | {"key": key, "status": "failed"}
        try:
            row["sha256"] = tc.download_to_disk(sess, url, local) if web else ""
            row["bytes"] = os.path.getsize(local)
            cmd = [sys.executable, EXTRACT, "--in", local, "--codes", a.codes, "--providers-filter", a.providers_filter,
                   "--out-rates", path("_rates.csv"), "--out-providers", path("_providers.csv")]
            r = subprocess.run(cmd, stderr=subprocess.PIPE, text=True)
            if r.returncode and "UTF-8" in r.stderr.upper().replace("UTF8", "UTF-8"):
                tc.log("  not valid UTF-8; reading it again with --repair-text")
                r = subprocess.run(cmd + ["--repair-text"], stderr=subprocess.PIPE, text=True)
            if r.returncode:
                raise RuntimeError((r.stderr.strip().splitlines() or ["no message"])[-1])
            sys.stderr.write(r.stderr)
            row["rate_rows"] = append(path("_rates.csv"), path("rates_long.csv"))
            append(path("_providers.csv"), path("providers.csv"))
            row["status"] = "ok"
            if web and not a.keep_raw:
                os.remove(local)
        except (OSError, RuntimeError) as e:
            row["error"], failed = str(e)[:300], failed + 1
            tc.log(f"  FAILED: {row['error']}")
        log[key] = row
        with open(path("files.csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, LOG_COLS)
            w.writeheader()
            w.writerows(log.values())
    for f in ("_rates.csv", "_providers.csv"):
        if os.path.exists(path(f)):
            os.remove(path(f))
    tc.log(f"done: {len(todo) - failed} files read, {failed} failed. Results in {a.out_dir}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
