#!/usr/bin/env python3
"""STAGE 1b: list one Texas insurer's rate files for a month. Reads only the insurer's index; downloads no rate file.

  python3 01b_discover_texas.py --payer curative --month 2026-12 --out data/staging/curative_2026-12.csv
  python3 01b_discover_texas.py --payer all --month 2026-12 --out data/staging/all_2026-12.csv

Writes the same inventory columns as 01_discover.py, so 04_run.py can use it.
Most insurers show only their current files whatever month you ask for. Compare the "newest file date" printed here with
your month: if it is earlier, the insurer has not posted yet, and what you see is last month's file.
Exceptions: Sendero and Harbor reuse one old file all year, and Allstate's (integon) is dated a month or more back.
UMR is left out: its files are very large and most are copies of one another.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import os
import re
import sys
import zipfile

import tic_common as tc

S = tc.session()


def texas(plan):
    return bool(re.match(r"\d{5}TX", str(plan.get("plan_id", "")))) or "Texas" in f"{plan.get('plan_name')} {plan.get('issuer_name')}"


def from_index(url, keep_plan=lambda plan: True):
    """(link, kind, description) for each file in an index (table of contents) used by a plan that passes keep_plan."""
    out = {}
    for st in tc.get_json(S, url, 300).get("reporting_structure", []):
        if not any(map(keep_plan, st.get("reporting_plans") or [])):
            continue
        aa = st.get("allowed_amount_file") or []
        for kind, files in (("in_network", st.get("in_network_files") or []), ("allowed_amounts", aa if isinstance(aa, list) else [aa])):
            for f in files:
                out.setdefault(f["location"], (f["location"], kind, f.get("description", "")))
    return url, list(out.values())


def page(url):
    r = S.get(url, timeout=120)
    r.raise_for_status()
    return r.text


def bcbstx(y, m):
    """The issuer index (fully insured plans). For employers' own plans use 01_discover.py --route aso."""
    base = "https://app0004702110a5prdnc868.blob.core.windows.net/toc/"
    for d in range(31, 0, -1):  # the day changes every month, often around the 20th
        u = f"{base}{y}-{m:02d}-{d:02d}_Blue-Cross-and-Blue-Shield-of-Texas_index.json"
        if S.head(u, timeout=60).status_code == 200:
            other = re.compile(r"^(?!TX\b)[A-Z]{2} ")  # networks of other states' Blue plans start with that state
            url, files = from_index(u)
            return url, [f for f in files if not other.match(f[2])]
    raise RuntimeError("no index for this month yet")


def uhc(y, m):
    u = "https://transparency-in-coverage.uhc.com/api/v1/uhc/blobs/"
    return u, [(b["downloadUrl"], "in_network" if "in-network" in b["name"] else "allowed_amounts", b["name"])
               for b in tc.get_json(S, u, 300)["blobs"] if "UnitedHealthcare-of-Texas" in b["name"] and "_index" not in b["name"]]


def cigna(y, m):
    u = "https://www.cigna.com/static/mrf/latest.json"  # links are signed and expire: download soon after this step
    r = S.get(tc.get_json(S, u)["mrfs"][0]["files"][0]["url"], timeout=600)
    r.raise_for_status()
    z = zipfile.ZipFile(io.BytesIO(r.content))
    j = json.load(z.open(next(n for n in z.namelist() if "cigna-health-life" in n)))
    place = re.compile(r"texas|houston|dallas|austin|san-antonio|corpus-christi|golden-triangle|waco|kelseycare|el-paso", re.I)
    out = {}
    for st in j["reporting_structure"]:
        for f in st.get("in_network_files") or []:
            bare = f["location"].split("?")[0]
            if place.search(bare.split("/")[-1]):
                out.setdefault(bare, (f["location"], "in_network", f.get("description", "")))
    return u, list(out.values())  # national networks also hold Texas providers; they are not taken here


def aetna(y, m):
    base = "https://mrf.healthsparq.com/aetnacvs-egress.nophi.kyruushsq.com/prd/mrf/AETNACVS_I/ALICFI/"
    day = f"{y}-{m:02d}-05"  # posted on the 5th; months back to September 2025 were online in December 2026
    u, files = from_index(f"{base}{day}/tableOfContents/{day}_Aetna-Health-Inc----Texas_index.json.gz")
    return u, [(f"{base}{day}/inNetworkRates/{x.split('/')[-1]}", k, d) for x, k, d in files if k == "in_network"]  # some links have a broken host


def molina(y, m):
    base = "https://www.molinahealthcare.com/PricingTransparency/263574/TX/"
    last = dt.date(y, m, 1) + dt.timedelta(days=31)
    for back in range(75):  # the index name carries its own, irregular date
        u = f"{base}{last - dt.timedelta(days=back)}_Molina-Healthcare-of-Texas_index.json"
        r = S.get(u, timeout=60)
        if r.status_code == 200 and r.text.lstrip("\ufeff \r\n").startswith("{"):  # a missing page also answers 200
            url, files = from_index(u)
            return url, [(x.replace("www.molinamarketplace.com", "www.molinahealthcare.com"), k, d) for x, k, d in files]
    raise RuntimeError("no index in the last 75 days")


def ambetter(y, m):
    path = re.search(r'href="([^"]*_ambetter_index\.json)"', page("https://www.centene.com/price-transparency-files.html"))[1]
    return from_index("https://www.centene.com" + path.replace(" ", "%20"), texas)


def christus(y, m):
    u = "https://chppayment.christushealth.org/documents/ATEX/"
    names = re.findall(r'HREF="(/documents/ATEX/[^"]+\.json)"', page(u))
    return u, [("https://chppayment.christushealth.org" + n, "in_network", "") for n in names if "in-network" in n and "la-hix" not in n]


def bsw(y, m):
    u = "https://www.bswhealthplan.com/transparency"
    links = sorted(set(re.findall(r'href="(https://wadcdnstorageprod\.blob\.core\.windows\.net/bswhp/JSON/[^"]+)"', page(u))))
    return u, [(x, "in_network" if "/In-Network/" in x else "allowed_amounts", "") for x in links if "/In-Network/" in x or "/Out-of-Network/" in x]


def vendor(plan, keep=""):
    """Sendero and Harbor: every plan's index names the same files. Sendero's links are s3:// addresses that a browser cannot
    open; the same file names work on the vendor's host. The plan name can change each January."""
    host = "https://mrf.mmsanalytics.com/"

    def find(y, m):
        u, files = from_index(f"{host}{y}-{m:02d}-01_{plan}_index.json")
        return u, [(host + x.split("?")[0].split("/")[-1], k, d) for x, k, d in files if k == "in_network" and keep in x]
    return find


def integon(y, m):
    """Allstate's employer plans. The files carry the name of the Texas network, Healthcare Highways. In some months the
    posted file is empty."""
    u, files = from_index(f"https://alliedbenefit.sapphiremrfhub.com/tocs/{y}{m:02d}/{y}-{m:02d}-01_allstate-benefits-secure-choice_index.json")
    return u, [f for f in files if re.search(r"HCH_HWY_PS43\.|HCH_LTX_PS", f[0])]


PAYERS = {
    "aetna": aetna, "ambetter": ambetter, "bcbstx": bcbstx, "bsw": bsw, "christus": christus, "cigna": cigna,
    "curative": lambda y, m: from_index("https://static.curative.com/transparency_in_coverage/table-of-contents.json"),
    "harbor": vendor("harbor-health_harbor-health-texas-ifp--harbor-health-g1--ifp101", "harbor-health-direct"),
    "integon": integon,
    "moda": lambda y, m: from_index(f"https://mrf.modahealth.com/mrf/Moda/{y}-{m:02d}-01_moda_ModaSelect_index.json", texas),
    "molina": molina,
    "oscar": lambda y, m: from_index(f"https://hioscar-cms-tic-us-east-1.s3.amazonaws.com/oscar/{y}{m:02d}01_oscar_index.json", texas),
    "sendero": vendor("sendero-health-plans-inc_idealcare-by-sendero-sendero-health-plans-inc-idealcare--sendero-health-original-silver--plan10126"),
    "uhc": uhc,
    "wellpoint": lambda y, m: from_index(f"https://antm-pt-prod-dataz-nogbd-nophi-us-east1.s3.amazonaws.com/wellpoint/{y}-{m:02d}-01_wellpoint_index.json.gz", texas),
}


def newest_date(links):
    found = [f"{a}-{b}-{c}" for x in links for a, b, c in re.findall(r"(?<!\d)(20\d\d)-?([01]\d)-?([0-3]\d)(?!\d)", x.split("?")[0])]
    return max(found, default="none in the file names")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--payer", required=True, choices=["all", *PAYERS])
    ap.add_argument("--month", required=True, help="YYYY-MM")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    y, m = map(int, a.month.split("-"))
    rows, bad = [], []
    for p in PAYERS if a.payer == "all" else [a.payer]:
        try:
            index, files = PAYERS[p](y, m)
            rates = [f for f in files if f[1] == "in_network"]
            if not rates:
                raise RuntimeError("the index names no Texas rate file")
            tc.log(f"{p:10} {len(rates):4} rate files | newest file date {newest_date([f[0] for f in rates])}")
            rows += [[p, "", "", "", "", k, d, u, index] for u, k, d in files]
        except Exception as e:  # noqa: BLE001  one insurer's site must not stop the others
            bad.append(p)
            tc.log(f"{p:10} NOT FOUND: {str(e)[:150]}")
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(tc.INVENTORY_COLS)
        w.writerows(rows)
    tc.log(f"wrote {a.out}: {len(rows)} rows" + (f"; nothing for {', '.join(bad)}" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
