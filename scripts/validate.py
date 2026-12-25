#!/usr/bin/env python3
"""Validate data/models.json, generated index.html, external links, build idempotency, and JS syntax."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data" / "models.json"
IGNORED_PATH = ROOT / "data" / "ignored.json"
INDEX_PATH = ROOT / "index.html"

sys.path.insert(0, str(ROOT / "scripts"))
import build as build_mod  # noqa: E402


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_tbody = False
        self.in_tr = False
        self.in_td = False
        self.in_bench = False
        self.in_script = False
        self.rows: list[dict] = []
        self.cur_row: dict | None = None
        self.bench_links: list[dict] = []
        self.script_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = {k: (v or "") for k, v in attrs}
        cls = ad.get("class", "")
        if tag == "tbody" and ad.get("id") == "ttsTbody":
            self.in_tbody = True
        elif self.in_tbody and tag == "tr":
            self.in_tr = True
            self.cur_row = {"attrs": ad, "tds": 0, "links": []}
        elif self.in_tr and tag == "td":
            self.in_td = True
            assert self.cur_row is not None
            self.cur_row["tds"] += 1
        elif self.in_td and tag == "a":
            assert self.cur_row is not None
            self.cur_row["links"].append(ad)
        elif tag == "div" and "benchmark-links" in cls:
            self.in_bench = True
        elif self.in_bench and tag == "a":
            self.bench_links.append(ad)
        elif tag == "script" and "src" not in ad:
            self.in_script = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "tbody" and self.in_tbody:
            self.in_tbody = False
        elif self.in_tr and tag == "tr":
            assert self.cur_row is not None
            self.rows.append(self.cur_row)
            self.cur_row = None
            self.in_tr = False
        elif self.in_td and tag == "td":
            self.in_td = False
        elif tag == "div" and self.in_bench:
            self.in_bench = False
        elif tag == "script" and self.in_script:
            self.in_script = False

    def handle_data(self, data: str) -> None:
        if self.in_script:
            self.script_buf.append(data)


def validate_json(data: dict) -> dict:
    assert "meta" in data and "categories" in data and "models" in data
    valid_cats = {c["id"] for c in data["categories"]}
    assert len(valid_cats) == len(data["categories"]), "Duplicate category id"

    seen_names: set[str] = set()
    required_flags = {"zh", "zeroshot", "finetune", "cpuconc", "gpuconc", "streaming", "commercial", "isnew", "updated"}
    stats = {k: 0 for k in ("total", "commercial", "zeroshot", "cpuconc", "gpuconc", "zh", "isnew")}
    cat_counts = {cid: 0 for cid in valid_cats}
    total_links = 0

    for i, m in enumerate(data["models"], 1):
        for field in ("name", "display_name", "org", "category", "category_tag", "license_rank", "flags", "architecture", "language", "cloning", "concurrency", "license", "notes", "links"):
            assert field in m, f"Model #{i} missing field {field}"
        name = m["name"]
        assert name and name not in seen_names, f"Empty or duplicate model name: {name}"
        seen_names.add(name)
        assert m["category"] in valid_cats, f"Model {name} invalid category {m['category']}"
        assert m["license_rank"] in (1, 2, 3), f"Model {name} invalid license_rank {m['license_rank']}"
        cat_counts[m["category"]] += 1

        fl = m["flags"]
        for fk in required_flags:
            assert isinstance(fl.get(fk), bool), f"Model {name} flag {fk} must be bool"
        stats["total"] += 1
        for k in ("commercial", "zeroshot", "cpuconc", "gpuconc", "zh", "isnew"):
            if fl[k]:
                stats[k] += 1

        links = m["links"]
        assert len(links) >= 2, f"Model {name} must have at least 2 links"
        roles = {lk.get("role") for lk in links}
        assert "repo" in roles and "doc" in roles, f"Model {name} must include both repo and doc links, got {roles}"
        for lk in links:
            url = lk.get("url", "")
            assert url.startswith("https://") and not url.endswith("#"), f"Model {name} invalid URL: {url}"
            assert lk.get("label"), f"Model {name} empty link label"
            total_links += 1

    for b in data.get("benchmarks", []):
        assert b["url"].startswith("https://"), f"Invalid benchmark URL: {b['url']}"

    return {"stats": stats, "cat_counts": cat_counts, "total_links": total_links}


def validate_ignored_json() -> None:
    if not IGNORED_PATH.exists():
        return
    ignored = json.loads(IGNORED_PATH.read_text(encoding="utf-8"))
    assert isinstance(ignored, dict), "data/ignored.json must be a JSON object"
    for key in ("github_repos", "huggingface_ids"):
        val = ignored.get(key, [])
        assert isinstance(val, list) and all(isinstance(x, str) for x in val), (
            f"data/ignored.json field {key} must be a list of strings"
        )


def main() -> int:
    validate_ignored_json()
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    summary = validate_json(data)
    stats = summary["stats"]
    cat_counts = summary["cat_counts"]

    # Check index.html exists and is UTF-8 + matches build.py output byte-for-byte
    assert INDEX_PATH.exists(), "index.html does not exist"
    rendered = build_mod.build_html()
    current = INDEX_PATH.read_text(encoding="utf-8")
    assert current == rendered, "index.html does not match scripts/build.py output (run build.py first)"

    # No external CDN scripts/links and no unresolved placeholders
    assert not re.findall(r'<script[^>]+src\s*=\s*["\']https?://', current, re.I), "External script CDN found"
    assert not re.findall(r'<link[^>]+href\s*=\s*["\']https?://', current, re.I), "External link CDN found"
    leftover = re.findall(r'\{\{[A-Z0-9_]+\}\}', current)
    assert not leftover, f"Unresolved template placeholders: {leftover}"
    assert "data-highconc" not in current, "Legacy data-highconc attribute found"

    parser = PageParser()
    parser.feed(current)
    parser.close()

    assert len(parser.rows) == stats["total"], f"Row count {len(parser.rows)} != JSON total {stats['total']}"
    html_links = 0
    for idx, row in enumerate(parser.rows, 1):
        assert row["tds"] == 8, f"Row #{idx} has {row['tds']} tds, expected 8"
        assert len(row["links"]) >= 2, f"Row #{idx} has < 2 links"
        for lk in row["links"]:
            assert lk.get("href", "").startswith("https://"), f"Row #{idx} invalid href: {lk.get('href')}"
            assert lk.get("target") == "_blank", f"Row #{idx} missing target=_blank"
            html_links += 1

    assert html_links == summary["total_links"], f"HTML link count {html_links} != JSON link count {summary['total_links']}"
    assert len(parser.bench_links) == len(data["benchmarks"]), "Benchmark link count mismatch"
    for lk in parser.bench_links:
        assert lk.get("href", "").startswith("https://") and lk.get("target") == "_blank"

    # Check static stat card numbers
    expected_cards = {
        "statTotal": stats["total"],
        "statCommercial": stats["commercial"],
        "statZeroShot": stats["zeroshot"],
        "statCpuConc": stats["cpuconc"],
        "statGpuConc": stats["gpuconc"],
        "statZh": stats["zh"],
    }
    for elem_id, exp in expected_cards.items():
        m = re.search(rf'id="{elem_id}">(\d+)<', current)
        assert m and int(m.group(1)) == exp, f"Stat card {elem_id} mismatch"

    # Check category button counts
    for c in data["categories"]:
        cid = c["id"]
        exp = cat_counts[cid]
        m = re.search(rf'data-category="{re.escape(cid)}">.*?\((\d+)\)</button>', current, re.S)
        assert m and int(m.group(1)) == exp, f"Category button {cid} count mismatch"

    # Check NEW badge count
    new_badges = len(re.findall(r'class="badge-new">NEW<', current))
    assert new_badges == stats["isnew"], f"NEW badge count {new_badges} != {stats['isnew']}"

    # Check JS syntax with node --check if available
    js_code = "\n".join(parser.script_buf)
    assert len(js_code.strip()) > 100, "Inline script appears empty"
    js_status = "node not installed (skipped)"
    which_node = subprocess.run(["which", "node"], capture_output=True, text=True)
    if which_node.returncode == 0:
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write(js_code)
            tmp_js = tf.name
        try:
            chk = subprocess.run(["node", "--check", tmp_js], capture_output=True, text=True)
            assert chk.returncode == 0, f"JS syntax error: {chk.stderr}"
            js_status = "valid JS syntax"
        finally:
            os.unlink(tmp_js)

    print(
        f"ALL CHECKS PASSED: {stats['total']} models ({stats['isnew']} new), "
        f"cpuconc={stats['cpuconc']}, gpuconc={stats['gpuconc']}, "
        f"commercial={stats['commercial']}, zeroshot={stats['zeroshot']}, zh={stats['zh']}, "
        f"{html_links}+{len(parser.bench_links)} links, {js_status}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
