#!/usr/bin/env python3
"""Scrub rented-pod details from run folders before they are committed (gaps E4/E5; complements the unchanged
ESJ ``tools/sanitize_runs.py``, which handles the Spark host names and co-tenants).

    python daps/tools/scrub_pod_hosts.py <run dir> [...]          # rewrite in place
    python daps/tools/scrub_pod_hosts.py --check <run dir> [...]  # exit 1 if anything is left

In text files (json, jsonl, log, txt, csv, xml): every public IPv4 address becomes ``<public-ip>``, every worker
token path ``/t/<hex>`` becomes ``/t/<token>``, and RunPod proxy host names ``<id>-<port>.proxy.runpod.net``
become ``<pod>-<port>.proxy.runpod.net``. Private, loopback and link-local addresses are left to
``sanitize_runs.py`` and the host-name rules. Measured numbers are untouched.

``--private`` (H2 extension: pods on RunPod's private network): also every private (RFC 1918), shared-space
(100.64.0.0/10) and link-local address becomes ``<private-ip>`` and every ``<pod id>.runpod.internal`` name becomes
``<pod>.runpod.internal``; loopback is kept. Use it with ``--check`` too.
"""
from __future__ import annotations

import argparse
import ipaddress
import re
import sys
from pathlib import Path

TEXT = {".json", ".jsonl", ".log", ".txt", ".csv", ".xml"}
IPV4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")
TOKEN = re.compile(r"/t/[0-9a-fA-F]{16,}")
PROXY = re.compile(r"\b[a-z0-9]{10,20}-(\d+)\.proxy\.runpod\.net")
INTERNAL = re.compile(r"\b[a-z0-9]{10,20}\.runpod\.internal\b")
CGNAT = ipaddress.ip_network("100.64.0.0/10")


def _public(m: re.Match) -> str:
    s = m.group(1)
    try:
        ip = ipaddress.ip_address(s)
    except ValueError:
        return s
    return "<public-ip>" if ip.is_global else s


def _is_private(ip) -> bool:
    return not ip.is_loopback and (ip.is_private or ip.is_link_local or ip in CGNAT)


def _private(m: re.Match) -> str:
    try:
        return "<private-ip>" if _is_private(ipaddress.ip_address(m.group(1))) else m.group(1)
    except ValueError:
        return m.group(1)


def scrub_text(s: str, private: bool = False) -> str:
    s = TOKEN.sub("/t/<token>", s)
    s = PROXY.sub(lambda m: f"<pod>-{m.group(1)}.proxy.runpod.net", s)
    if private:
        s = INTERNAL.sub("<pod>.runpod.internal", s)
        s = IPV4.sub(_private, s)
    return IPV4.sub(_public, s)


def leaks(s: str, private: bool = False) -> list[str]:
    out = [m.group(0) for m in TOKEN.finditer(s)] + [m.group(0) for m in PROXY.finditer(s)]
    if private:
        out += [m.group(0) for m in INTERNAL.finditer(s)]
    for m in IPV4.finditer(s):
        try:
            ip = ipaddress.ip_address(m.group(1))
        except ValueError:
            continue
        if ip.is_global or (private and _is_private(ip)):
            out.append(m.group(1))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+", type=Path)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--private", action="store_true", help="also scrub private/shared-space addresses and *.runpod.internal")
    a = ap.parse_args(argv)
    bad = 0
    for run in a.runs:
        for p in sorted(run.rglob("*")):
            if not p.is_file() or p.suffix not in TEXT:
                continue
            s = p.read_text(errors="replace")
            if a.check:
                found = leaks(s, a.private)
                if found:
                    bad += 1
                    print(f"LEAK {p}: {len(found)} item(s)")
            else:
                t = scrub_text(s, a.private)
                if t != s:
                    p.write_text(t)
                    print("scrubbed", p)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
