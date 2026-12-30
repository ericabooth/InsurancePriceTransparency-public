#!/usr/bin/env python3
"""STAGE 2: read one in-network rate file and keep the codes and Texas providers you asked for.

  python3 02_extract.py --in file.json.gz --codes config/target_codes.csv --providers-filter config/npi_tx_xwalk.csv \
      --out-rates data/staging/rates_long.csv --out-providers data/staging/providers.csv

rates_long.csv  one row per code x provider group x price
providers.csv   one row per provider group x NPI (npi is blank when a group was kept for its tax ID alone)

Join the two on source_file AND provider_group_id: insurers reuse the same group numbers in different files.
The file is read as a stream, so memory use stays low at any file size. Without --codes, every code is kept.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys

import ijson

import tic_common as tc

RATE_COLS = ["source_file", "reporting_entity_name", "reporting_entity_type", "schema_version", "last_updated_on",
             "billing_code_type", "billing_code_type_version", "billing_code", "name", "negotiation_arrangement",
             "negotiated_type", "negotiated_rate", "billing_class", "setting", "service_codes", "billing_code_modifiers",
             "expiration_date", "provider_group_id"]
PROV_COLS = ["source_file", "provider_group_id", "npi", "tin_type", "tin_value", "business_name", "network_names"]


def code_key(ctype, code):
    """CPT and HCPCS count as one type (Oscar and Molina swap the labels); DRGs match with or without a leading zero."""
    ctype, code = str(ctype or "").strip().upper(), str(code or "").strip().upper()
    if ctype in ("CPT", "HCPCS"):
        ctype = "CPT/HCPCS"
    return ctype, code.lstrip("0") if "DRG" in ctype else code


def load_codes(path):
    """Set of (type, code), or None to keep every code. A blank type matches any type."""
    if not path:
        return None
    with open(path, newline="", encoding="utf-8-sig") as fh:
        keys = {code_key(r.get("billing_code_type"), r["billing_code"]) for r in csv.DictReader(fh) if r["billing_code"].strip()}
    if not keys:
        raise SystemExit(f"{path} lists no codes")
    return keys


def load_providers(path):
    """(NPIs, tax IDs) to keep, or None to keep every provider."""
    if not path:
        return None
    npis, tins = set(), set()
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(x for x in fh if not x.lstrip().startswith("#")):
            npis.add(str(r.get("npi") or "").strip())
            tins.add(str(r.get("tin_value") or "").replace("-", "").strip())
    npis.discard("")
    tins.discard("")
    if not npis and not tins:
        raise SystemExit(f"{path} lists no providers")  # keeping everyone by accident would be worse than stopping
    return npis, tins


class Providers:
    """Decides which provider groups to keep and writes each kept group once."""

    def __init__(self, writer, source, keep):
        self.w, self.source, self.keep, self.inline = writer, source, keep, {}

    def add(self, gid, groups, network=""):
        kept = False
        for g in groups or []:
            tin = g.get("tin") or {}
            tin = (tin[0] if tin else {}) if isinstance(tin, list) else tin  # early 2023 files: a list of one
            npis = [str(n) for n in g.get("npi") or g.get("NPI") or []]
            by_tin = False
            if self.keep:
                by_tin = str(tin.get("value", "")).replace("-", "") in self.keep[1]
                npis = [n for n in npis if n != "0"] if by_tin else [n for n in npis if n in self.keep[0]]
            for n in npis or ([""] if by_tin or not self.keep else []):
                self.w.writerow([self.source, gid, n, tin.get("type", ""), tin.get("value", ""), tin.get("business_name", ""), network])
                kept = True
        return kept

    def add_inline(self, groups):
        """Groups written next to the price have no number: give each distinct one its own."""
        key = json.dumps(groups, sort_keys=True, default=str)
        if key not in self.inline:
            gid = f"inline-{len(self.inline) + 1}"
            self.inline[key] = gid if self.add(gid, groups) else None
        return self.inline[key]


def joined(v):
    return ";".join(str(x) for x in v) if isinstance(v, (list, tuple)) else str(v or "")


def outside_groups(location):
    """Some files keep their provider lists in separate small files."""
    if location.startswith("http"):
        j = tc.get_json(tc.session(), location)
    else:
        with open(location, encoding="utf-8-sig") as fh:
            j = json.load(fh)
    return j.get("provider_groups") or []


def header(path, repair):
    want, got = {"reporting_entity_name", "reporting_entity_type", "version", "last_updated_on"}, {}
    f = tc.open_rates(path, repair)
    for prefix, event, value in ijson.parse(f):
        if prefix in want and event in ("string", "number"):
            got[prefix] = value
        if event == "start_array" and prefix in ("in_network", "provider_references"):
            break
    f.close()
    return got


def extract(path, codes, keep, rates, provs, source, repair=False):
    """Two passes: provider groups first, because some insurers write them after the prices. Returns counts."""
    P, kept, n = Providers(provs, source, keep), set(), dict(items=0, items_kept=0, rows=0, groups=0)
    f = tc.open_rates(path, repair)
    for ref in ijson.items(f, "provider_references.item"):
        n["groups"] += 1
        groups = ref.get("provider_groups")
        if not groups and ref.get("location"):
            groups = outside_groups(ref["location"])
        if P.add(str(ref["provider_group_id"]), groups, joined(ref.get("network_name"))):
            kept.add(str(ref["provider_group_id"]))
    f.close()
    h = header(path, repair)
    if not h:
        raise SystemExit("this is not a rate file: it does not name the insurer, a date or a version")
    top = [source, h.get("reporting_entity_name", ""), h.get("reporting_entity_type", ""), h.get("version", ""), h.get("last_updated_on", "")]
    f = tc.open_rates(path, repair)
    for it in ijson.items(f, "in_network.item"):
        n["items"] += 1
        ctype, code = it.get("billing_code_type", ""), str(it.get("billing_code", ""))
        k = code_key(ctype, code)
        if codes is not None and k not in codes and ("", k[1]) not in codes:
            continue
        n["items_kept"] += 1
        base = top + [ctype, it.get("billing_code_type_version", ""), code, it.get("name", ""), it.get("negotiation_arrangement", "")]
        for nr in it.get("negotiated_rates") or []:
            gids = [g for g in map(str, nr.get("provider_references") or []) if g in kept]
            if nr.get("provider_groups"):
                g = P.add_inline(nr["provider_groups"])
                gids += [g] if g else []
            for p in nr.get("negotiated_prices") or []:
                tail = [p.get("negotiated_type", ""), p.get("negotiated_rate", ""), p.get("billing_class", ""), p.get("setting", ""),
                        joined(p.get("service_code")), joined(p.get("billing_code_modifier")), p.get("expiration_date", "")]
                for g in gids:
                    rates.writerow(base + tail + [g])
                n["rows"] += len(gids)
    f.close()
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--codes", default="")
    ap.add_argument("--providers-filter", default="")
    ap.add_argument("--out-rates", default="data/staging/rates_long.csv")
    ap.add_argument("--out-providers", default="data/staging/providers.csv")
    ap.add_argument("--repair-text", action="store_true", help="read bytes that are not valid UTF-8 as Windows-1252")
    a = ap.parse_args(argv)
    codes, keep = load_codes(a.codes), load_providers(a.providers_filter)
    for p in (a.out_rates, a.out_providers):
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(a.out_providers, "w", newline="", encoding="utf-8") as pf, open(a.out_rates, "w", newline="", encoding="utf-8") as rf:
        pw, rw = csv.writer(pf), csv.writer(rf)
        pw.writerow(PROV_COLS)
        rw.writerow(RATE_COLS)
        n = extract(a.inp, codes, keep, rw, pw, tc.filename_from_url(a.inp), a.repair_text)
    tc.log(f"  {n['items']:,} codes in the file, {n['items_kept']:,} kept; {n['rows']:,} price rows")
    if not n["items"]:
        tc.log("  NOTE: no in-network prices in this file (some insurers list out-of-network files as in-network)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
