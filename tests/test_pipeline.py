"""Tests on small made-up files; no network. Run: python -m pytest -q"""
import csv
import gzip
import importlib.util
import json
import os
import subprocess
import sys
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import tic_common as tc  # noqa: E402


def script(name):
    spec = importlib.util.spec_from_file_location("m" + name[:3].strip("_"), os.path.join(ROOT, name))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def group(npis, tin="741111111"):
    return {"npi": npis, "tin": {"type": "ein", "value": tin}}


def price(rate):
    return {"negotiated_type": "negotiated", "negotiated_rate": rate, "billing_class": "professional", "service_code": ["11"],
            "expiration_date": "9999-12-31"}


def item(ctype, code, rates):
    return {"billing_code_type": ctype, "billing_code": code, "name": f"Test, {code}", "negotiation_arrangement": "ffs", "negotiated_rates": rates}


# Every number here is invented. NPIs 1000000001 and 1000000002 are the "Texas" providers.
MRF = {
    "reporting_entity_name": "Made-up Health", "reporting_entity_type": "issuer", "last_updated_on": "2026-12-01", "version": "2.0.0",
    "provider_references": [{"provider_group_id": 1, "provider_groups": [group([1000000001, 1999999999])]},
                            {"provider_group_id": 2, "provider_groups": [group([1999999999], "990000000")]}],
    "in_network": [
        item("CPT", "99213", [{"provider_references": [1, 2], "negotiated_prices": [price(101.5), price(88)]}]),
        item("HCPCS", "99214", [{"provider_groups": [group([1000000002])], "negotiated_prices": [price(140.25)]}]),
        item("MS-DRG", "0470", [{"provider_references": [1], "negotiated_prices": [price(21000)]}]),
        item("RC", "99213", [{"provider_references": [1], "negotiated_prices": [price(1)]}]),   # same number, other code system
        item("CPT", "00100", [{"provider_references": [1], "negotiated_prices": [price(2)]}]),  # not on the list
    ],
}


def read(p):
    with open(p, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def run(tmp, src, *extra):
    (tmp / "codes.csv").write_text("billing_code_type,billing_code\nCPT,99213\nCPT,99214\nMS-DRG,470\n")
    (tmp / "npi.csv").write_text("npi,entity_type\n1000000001,2\n1000000002,1\n")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "02_extract.py"), "--in", str(src), "--codes", str(tmp / "codes.csv"),
                        "--providers-filter", str(tmp / "npi.csv"), "--out-rates", str(tmp / "r.csv"), "--out-providers", str(tmp / "p.csv"), *extra],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return read(tmp / "r.csv"), read(tmp / "p.csv")


EXPECTED = [("99213", "101.5", "1"), ("99213", "88", "1"), ("99214", "140.25", "inline-1"), ("0470", "21000", "1")]


def write_as(kind, path, obj=MRF):
    text = json.dumps(obj)
    if kind == "json":
        path.write_text(text)
    elif kind == "json with byte-order mark":
        path.write_bytes(b"\xef\xbb\xbf" + text.encode())
    elif kind == "gzip":  # the name says .json: the reader must look at the content
        path.write_bytes(gzip.compress(text.encode()))
    elif kind == "zip":
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("rates.json", text)
    elif kind == "utf-16 broken into lines, in a zip":
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("rates.txt", "\r\n".join(text[i:i + 53] for i in range(0, len(text), 53)).encode("utf-16"))


@pytest.mark.parametrize("kind", ["json", "json with byte-order mark", "gzip", "zip", "utf-16 broken into lines, in a zip"])
def test_same_result_from_every_kind_of_file(tmp_path, kind):
    write_as(kind, tmp_path / "f.json")
    rates, provs = run(tmp_path, tmp_path / "f.json")
    assert [(r["billing_code"], r["negotiated_rate"], r["provider_group_id"]) for r in rates] == EXPECTED
    assert sorted((p["provider_group_id"], p["npi"]) for p in provs) == [("1", "1000000001"), ("inline-1", "1000000002")]
    assert rates[0]["reporting_entity_name"] == "Made-up Health" and rates[0]["service_codes"] == "11"


def test_older_spellings_and_outside_provider_lists(tmp_path):
    (tmp_path / "groups.json").write_text(json.dumps({"provider_groups": [group([1000000001])]}))
    m = json.loads(json.dumps(MRF))
    m["provider_references"][0] = {"provider_group_id": 1, "location": str(tmp_path / "groups.json")}
    g = m["in_network"][1]["negotiated_rates"][0]["provider_groups"][0]
    g["NPI"], g["tin"] = g.pop("npi"), [g["tin"]]
    write_as("json", tmp_path / "f.json", m)
    rates, _ = run(tmp_path, tmp_path / "f.json")
    assert [(r["billing_code"], r["negotiated_rate"], r["provider_group_id"]) for r in rates] == EXPECTED


def test_run_reads_good_files_and_reports_bad_ones(tmp_path):
    write_as("gzip", tmp_path / "a.json.gz")
    (tmp_path / "b.json.gz").write_bytes((tmp_path / "a.json.gz").read_bytes()[:200])  # cut off
    (tmp_path / "c.json").write_bytes(json.dumps(MRF).replace("Test, 99213", "Test caf\u00e9").encode() .replace(b"caf\\u00e9", b"caf\xe9").replace("caf\u00e9".encode(), b"caf\xe9"))
    with open(tmp_path / "inv.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(tc.INVENTORY_COLS)
        w.writerows([["x", "", "", "", "", "in_network", "", str(tmp_path / n), ""] for n in ("a.json.gz", "b.json.gz", "c.json", "a.json.gz")])
    cmd = [sys.executable, os.path.join(ROOT, "04_run.py"), "--inventory", str(tmp_path / "inv.csv"), "--out-dir", str(tmp_path / "out")]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 1, r.stderr
    status = {os.path.basename(x["key"]): x["status"] for x in read(tmp_path / "out/files.csv")}
    assert status == {"a.json.gz": "ok", "b.json.gz": "failed", "c.json": "ok"}
    rows = read(tmp_path / "out/rates_long.csv")
    assert len(rows) == 16 and {x["source_file"] for x in rows} == {"a.json.gz", "c.json"}  # no filters: all 8 rows of each file
    assert "Test café" in {x["name"] for x in rows}
    (tmp_path / "b.json.gz").write_bytes((tmp_path / "a.json.gz").read_bytes())
    assert subprocess.run(cmd, capture_output=True).returncode == 0  # the rerun reads only the file that failed
    assert len(read(tmp_path / "out/rates_long.csv")) == 24


def test_texas_descriptions_are_not_mistaken_for_indiana():
    drop = script("01_discover.py").NON_TX_PREFIX
    assert not drop.match("In-Network Blue Choice PPO") and drop.match("IN Blue Access PPO")


def test_dates_in_links():
    f = script("05_find_missed.py").with_date
    assert f("https://x/2026-12-01_a_20261201.json", 2026, 10, 5) == "https://x/2026-10-05_a_20261005.json"
    assert f("https://x/rates.json", 2026, 10, 5) is None and f("https://x/2026-12-01.json?sig=1", 2026, 10, 5) is None


def test_empty_file_is_noted_and_other_documents_are_refused(tmp_path):
    (tmp_path / "empty.json").write_text(json.dumps(MRF | {"in_network": [], "provider_references": []}))
    (tmp_path / "other.json").write_text('{"message": "not found"}')
    run_one = lambda n: subprocess.run([sys.executable, os.path.join(ROOT, "02_extract.py"), "--in", str(tmp_path / n), "--out-rates",
                                        str(tmp_path / "r.csv"), "--out-providers", str(tmp_path / "p.csv")], capture_output=True, text=True)
    assert run_one("empty.json").returncode == 0 and "no in-network prices" in run_one("empty.json").stderr
    assert run_one("other.json").returncode == 1
