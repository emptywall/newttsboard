#!/usr/bin/env python3
"""Build offline self-contained index.html from data/models.json and templates/index.template.html."""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data" / "models.json"
TEMPLATE_PATH = ROOT / "templates" / "index.template.html"
OUTPUT_PATH = ROOT / "index.html"


def esc(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def b2s(flag: bool) -> str:
    return "1" if flag else "0"


def render_badge_cell(section: dict, indent: str = "                ") -> str:
    lines: list[str] = []
    badges = section.get("badges") or []
    if badges:
        if len(badges) == 1:
            b = badges[0]
            lines.append(
                f'{indent}<div class="badge-row"><span class="badge badge-{esc(b["style"])}">{esc(b["text"])}</span></div>'
            )
        else:
            lines.append(f'{indent}<div class="badge-row">')
            for b in badges:
                lines.append(
                    f'{indent}  <span class="badge badge-{esc(b["style"])}">{esc(b["text"])}</span>'
                )
            lines.append(f"{indent}</div>")
    detail = section.get("detail") or ""
    if detail:
        lines.append(f'{indent}<div class="sub-detail">{esc(detail)}</div>')
    hint = section.get("hint") or ""
    if hint:
        lines.append(f'{indent}<div class="muted-hint">{esc(hint)}</div>')
    return "\n".join(lines)


def render_row(index: int, model: dict) -> str:
    flags = model["flags"]
    is_new = bool(flags.get("isnew"))
    is_updated = bool(flags.get("updated"))

    name_badges = ""
    if is_updated:
        name_badges += '<span class="badge-updated">已更新</span>'
    if is_new:
        name_badges += '<span class="badge-new">NEW</span>'

    arch = model["architecture"]
    arch_lines = [f'                <div class="sub-detail">{esc(arch.get("detail", ""))}</div>']
    if arch.get("hint"):
        arch_lines.append(f'                <div class="muted-hint">{esc(arch["hint"])}</div>')

    link_lines = ['                <div class="links-stack">']
    for lk in model["links"]:
        role = lk["role"]
        style = role if role in ("repo", "doc", "extra") else "extra"
        link_lines.append(
            f'                  <a class="ext-link ext-link-{style}" data-link-role="{esc(role)}" '
            f'href="{esc(lk["url"])}" target="_blank" rel="noopener noreferrer">{esc(lk["label"])}</a>'
        )
    link_lines.append("                </div>")

    cat = model["category"]
    isnew_attr = f' data-isnew="{b2s(is_new)}"' if is_new else ""

    return "\n".join(
        [
            f'            <!-- {index}. {esc(model["name"])} -->',
            f'            <tr data-index="{index}" data-category="{esc(cat)}" '
            f'data-zh="{b2s(bool(flags.get("zh")))}" '
            f'data-zeroshot="{b2s(bool(flags.get("zeroshot")))}" '
            f'data-finetune="{b2s(bool(flags.get("finetune")))}" '
            f'data-cpuconc="{b2s(bool(flags.get("cpuconc")))}" '
            f'data-gpuconc="{b2s(bool(flags.get("gpuconc")))}" '
            f'data-streaming="{b2s(bool(flags.get("streaming")))}" '
            f'data-commercial="{b2s(bool(flags.get("commercial")))}"'
            f'{isnew_attr} data-name="{esc(model["name"])}" '
            f'data-license-rank="{int(model["license_rank"])}">',
            "              <td>",
            f'                <div class="model-name">{esc(model["display_name"])}{name_badges}</div>',
            f'                <div class="model-org">{esc(model["org"])}</div>',
            f'                <span class="cat-tag cat-{esc(cat)}">{esc(model["category_tag"])}</span>',
            "              </td>",
            "              <td>",
            "\n".join(arch_lines),
            "              </td>",
            "              <td>",
            render_badge_cell(model["language"]),
            "              </td>",
            "              <td>",
            render_badge_cell(model["cloning"]),
            "              </td>",
            "              <td>",
            render_badge_cell(model["concurrency"]),
            "              </td>",
            "              <td>",
            render_badge_cell(model["license"]),
            "              </td>",
            "              <td>",
            f'                <div class="sub-detail">{esc(model["notes"])}</div>',
            "              </td>",
            "              <td>",
            "\n".join(link_lines),
            "              </td>",
            "            </tr>",
        ]
    )


def build_html() -> str:
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    template = TEMPLATE_PATH.read_text(encoding="utf-8")

    meta = data["meta"]
    categories = data["categories"]
    cat_order = {c["id"]: idx for idx, c in enumerate(categories)}

    # Group models by category order while preserving intra-category order
    ordered_models = sorted(
        enumerate(data["models"]),
        key=lambda pair: (cat_order.get(pair[1]["category"], 999), pair[0]),
    )
    models = [pair[1] for pair in ordered_models]

    cat_counts: dict[str, int] = {c["id"]: 0 for c in categories}
    stats = {
        "total": len(models),
        "commercial": 0,
        "zeroshot": 0,
        "cpuconc": 0,
        "gpuconc": 0,
        "zh": 0,
        "isnew": 0,
    }
    for m in models:
        cid = m["category"]
        cat_counts[cid] = cat_counts.get(cid, 0) + 1
        fl = m["flags"]
        for k in ("commercial", "zeroshot", "cpuconc", "gpuconc", "zh", "isnew"):
            if fl.get(k):
                stats[k] += 1

    updated_at = meta.get("updated_at", "")
    if stats["isnew"] > 0:
        meta_note = f'共收录 {stats["total"]} 个开源项目（{updated_at} 更新，新增 {stats["isnew"]} 个）· 离线可用 · 支持筛选与 CSV 导出'
        new_chip_button = (
            f'        <button type="button" class="chip-btn" data-flag="isnew">'
            f'<span class="chip-dot"></span>仅看本次新增 ({stats["isnew"]})</button>'
        )
    else:
        meta_note = f'共收录 {stats["total"]} 个开源项目（{updated_at} 更新）· 离线可用 · 支持筛选与 CSV 导出'
        new_chip_button = ""

    cat_buttons = [
        f'        <button type="button" class="cat-btn active" data-category="all">全部 ({stats["total"]})</button>'
    ]
    for c in categories:
        cat_buttons.append(
            f'        <button type="button" class="cat-btn" data-category="{esc(c["id"])}">'
            f'{esc(c["label"])} ({cat_counts.get(c["id"], 0)})</button>'
        )

    table_rows = "\n\n".join(render_row(i, m) for i, m in enumerate(models, 1))

    guide_cards = "\n".join(
        "\n".join(
            [
                '        <div class="guide-card">',
                f'          <h3>{esc(g["title"])}</h3>',
                f'          <p>{esc(g["description"])}</p>',
                f'          <div class="guide-picks">{esc(g["picks"])}</div>',
                "        </div>",
            ]
        )
        for g in data["guides"]
    )

    benchmark_links = "\n".join(
        f'          <a class="ext-link ext-link-{esc(b["style"])}" href="{esc(b["url"])}" '
        f'target="_blank" rel="noopener noreferrer">{esc(b["label"])}</a>'
        for b in data["benchmarks"]
    )

    replacements = {
        "{{PAGE_TITLE}}": esc(meta["title"]),
        "{{META_BADGE}}": esc(meta["badge"]),
        "{{META_SUBTITLE}}": esc(meta["subtitle"]),
        "{{META_NOTE}}": esc(meta_note),
        "{{STAT_TOTAL}}": str(stats["total"]),
        "{{STAT_COMMERCIAL}}": str(stats["commercial"]),
        "{{STAT_ZEROSHOT}}": str(stats["zeroshot"]),
        "{{STAT_CPUCONC}}": str(stats["cpuconc"]),
        "{{STAT_GPUCONC}}": str(stats["gpuconc"]),
        "{{STAT_ZH}}": str(stats["zh"]),
        "{{CATEGORY_BUTTONS}}": "\n".join(cat_buttons),
        "{{NEW_CHIP_BUTTON}}": new_chip_button,
        "{{TABLE_ROWS}}": table_rows,
        "{{EMPTY_TOTAL}}": str(stats["total"]),
        "{{GUIDE_CARDS}}": guide_cards,
        "{{COMPLIANCE_HTML}}": data["compliance_html"],
        "{{BENCHMARK_LINKS}}": benchmark_links,
    }

    output = template
    for key, val in replacements.items():
        if key not in output:
            raise ValueError(f"Placeholder {key} not found in template")
        output = output.replace(key, val)

    return output


def main() -> int:
    parser = argparse.ArgumentParser(description="Build index.html from data/models.json")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify existing index.html matches freshly rendered output without writing.",
    )
    args = parser.parse_args()

    rendered = build_html()
    if args.check:
        if not OUTPUT_PATH.exists():
            print(f"ERROR: {OUTPUT_PATH} does not exist. Run python3 scripts/build.py first.", file=sys.stderr)
            return 1
        current = OUTPUT_PATH.read_text(encoding="utf-8")
        if current != rendered:
            print("ERROR: index.html is out of date with data/models.json. Run python3 scripts/build.py.", file=sys.stderr)
            return 1
        print("BUILD CHECK PASSED: index.html matches data/models.json and template.")
        return 0

    OUTPUT_PATH.write_text(rendered, encoding="utf-8")
    print(f"Built {OUTPUT_PATH.relative_to(ROOT)} ({len(rendered.encode('utf-8'))} bytes).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
