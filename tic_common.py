"""Shared helpers: web requests, checked downloads, and opening a rate file whatever its packaging."""
from __future__ import annotations

import codecs
import gzip
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.parse
import zipfile

import requests

DEFAULT_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
INVENTORY_COLS = ["payer", "ein", "employer_name", "plan_market_type", "schema_version", "file_type", "description",
                  "location_url", "toc_url"]


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def load_payer_config(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def session(user_agent: str = DEFAULT_UA) -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": user_agent, "Accept": "*/*"})
    return s


def get_json(sess: requests.Session, url: str, timeout: int = 120):
    """A small JSON document (an index), also when it is a .gz file. Never use this on a rate file."""
    r = sess.get(url, timeout=timeout)
    r.raise_for_status()
    body = gzip.decompress(r.content) if r.content[:2] == b"\x1f\x8b" else r.content
    return json.loads(body.decode("utf-8-sig"))


def filename_from_url(url: str) -> str:
    return os.path.basename(urllib.parse.urlparse(url).path) or "download.bin"


def download_to_disk(sess: requests.Session, url: str, dest: str, tries: int = 4) -> str:
    """Save a file and check it: full length, not a web page. Writes <dest>.part first, so a file named <dest> is whole.
    Returns its SHA-256."""
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    part, err = dest + ".part", None
    for attempt in range(tries):
        try:
            with sess.get(url, stream=True, timeout=(30, 300), headers={"Accept-Encoding": "identity"}) as r:
                r.raise_for_status()
                want, n, sha = int(r.headers.get("Content-Length") or 0), 0, hashlib.sha256()
                with open(part, "wb") as fh:
                    for blk in r.iter_content(1 << 20):
                        if n == 0 and blk.lstrip()[:1] == b"<":
                            raise ValueError("the server sent a web page, not a data file")
                        fh.write(blk)
                        sha.update(blk)
                        n += len(blk)
            if n == 0 or (want and n != want):
                raise OSError(f"incomplete: {n:,} of {want:,} bytes")
            os.replace(part, dest)
            log(f"  downloaded {n / 1e6:.1f} MB -> {dest}")
            return sha.hexdigest()
        except (requests.RequestException, OSError, ValueError) as e:
            err = e
            if os.path.exists(part):
                os.remove(part)
            if isinstance(e, ValueError) or getattr(getattr(e, "response", None), "status_code", 500) in (401, 403, 404):
                break  # trying again will not help
            if attempt < tries - 1:
                time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"download failed: {err}")


class _Program:
    """Output of an unpacking program. Raises at the end if the program reported an error (a cut or damaged file)."""

    def __init__(self, cmd):
        self.p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=1 << 20)

    def read(self, size=-1):
        b = self.p.stdout.read(size)
        if not b and size != 0 and self.p.wait() != 0:
            raise OSError(f"{self.p.args[0]} exited with code {self.p.returncode}")
        return b

    def close(self):
        self.p.stdout.close()
        self.p.wait()


class _Recode:
    """Re-encodes a text stream as UTF-8 while it is read."""

    def __init__(self, src, encoding, errors="strict", drop_breaks=False):
        self.src, self.drop, self.done = src, drop_breaks, False
        self.dec = codecs.getincrementaldecoder(encoding)(errors)

    def read(self, size=-1):
        if size == 0:
            return b""
        while not self.done:
            b = self.src.read(size if size and size > 0 else 1 << 16)
            self.done = not b
            t = self.dec.decode(b, final=self.done)
            if self.drop:
                t = t.replace("\r", "").replace("\n", "")
            if t:
                return t.encode("utf-8")
        return b""

    def close(self):
        self.src.close()


codecs.register_error("cp1252", lambda e: (e.object[e.start:e.end].decode("cp1252", "replace"), e.end))


def _unpack(path):
    """The unpacked bytes. The kind of file is read from its first bytes, because names are often wrong."""
    with open(path, "rb") as fh:
        lead = fh.read(6)
    if lead[:2] == b"\x1f\x8b":
        return gzip.open(path, "rb")
    if lead[:2] == b"PK":
        z = zipfile.ZipFile(path)
        names = [i for i in z.infolist() if not i.is_dir()]
        if len(names) != 1:
            raise ValueError(f"{path}: a zip with {len(names)} files; unpack it and read them one at a time")
        # Python cannot read Deflate64 (method 9); the system unzip can
        return _Program(["unzip", "-p", path]) if names[0].compress_type == 9 else z.open(names[0])
    if lead[:2] == b"7z":  # needs bsdtar: built into macOS and Windows (as tar); on Linux install libarchive-tools
        names = subprocess.run(["bsdtar", "-tf", path], capture_output=True, text=True, check=True).stdout.splitlines()
        js = [n for n in names if n.lower().endswith(".json")] or names
        if len(js) != 1:
            raise ValueError(f"{path}: a 7z with {len(js)} JSON files is not supported")
        return _Program(["bsdtar", "-xOf", path, js[0]])
    return open(path, "rb")


def open_rates(path, repair_text=False):
    """Open a rate file as a UTF-8 stream: plain JSON, gzip, zip, 7z, UTF-8 or UTF-16.
    repair_text: read bytes that are not valid UTF-8 as Windows-1252 (needed for Moda)."""
    s = _unpack(path)
    lead = s.read(3)
    s.close()
    s = _unpack(path)
    if lead[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        # Healthcare Highways' files from early 2023 are database exports with a line break every 2,033 characters, even
        # inside a number. JSON allows no raw line break inside a value, so removing them all loses nothing.
        return _Recode(s, "utf-16", drop_breaks=True)
    if repair_text or lead == codecs.BOM_UTF8:
        return _Recode(s, "utf-8-sig", "cp1252" if repair_text else "strict")
    return s
