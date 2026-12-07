#!/usr/bin/env python3
"""Optional sync helper: seed companies/*.yaml from the sibling iSubscribe app assets."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import yaml

from build_registry import dump_yaml


REGISTRY_DIR = Path(__file__).resolve().parents[1]
COMPANIES_DIR = REGISTRY_DIR / "companies"
DEFAULT_APP_DIR = REGISTRY_DIR.parent / "iSubscribe" / "app"


def _unquote_dart(raw: str) -> str:
    raw = raw.strip()
    if (raw.startswith("'") and raw.endswith("'")) or (
        raw.startswith('"') and raw.endswith('"')
    ):
        return raw[1:-1].replace("\\'", "'").replace('\\"', '"')
    return raw


def parse_company_meta(dart_text: str) -> dict[str, dict[str, str]]:
    match = re.search(
        r"companyMeta\s*=\s*\{(?P<body>.*?)\n\s*\};",
        dart_text,
        re.DOTALL,
    )
    if not match:
        return {}
    body = match.group("body")
    entry_re = re.compile(
        r"['\"](?P<key>[^'\"]+)['\"]\s*:\s*PresetCompanyInfo\((?P<args>.*?)\)\s*,",
        re.DOTALL,
    )
    field_re = re.compile(
        r"(?P<name>zhName|enName|zhSortKey|enSortKey)\s*:\s*(?P<val>'[^']*'|\"[^\"]*\")"
    )
    result: dict[str, dict[str, str]] = {}
    for m in entry_re.finditer(body):
        key = m.group("key")
        args = m.group("args")
        fields = {
            fm.group("name"): _unquote_dart(fm.group("val"))
            for fm in field_re.finditer(args)
        }
        result[key] = {
            "zh": fields.get("zhName", key),
            "en": fields.get("enName", key),
            "zh_sort": fields.get("zhSortKey", key),
            "en_sort": fields.get("enSortKey", key),
        }
    return result


def parse_preset_aliases(dart_text: str) -> dict[str, list[str]]:
    match = re.search(
        r"presetAliases\s*=\s*\{(?P<body>.*?)\n\s*\};",
        dart_text,
        re.DOTALL,
    )
    if not match:
        return {}
    body = match.group("body")
    entry_re = re.compile(
        r"['\"](?P<key>[^'\"]+)['\"]\s*:\s*\[(?P<items>.*?)\]\s*,",
        re.DOTALL,
    )
    item_re = re.compile(r"'([^']*)'|\"([^\"]*)\"")
    result: dict[str, list[str]] = {}
    for m in entry_re.finditer(body):
        key = m.group("key")
        items = [im.group(1) or im.group(2) for im in item_re.finditer(m.group("items"))]
        if items:
            result[key] = items
    return result


def convert_preset(
    raw: dict[str, Any], aliases_map: dict[str, list[str]]
) -> dict[str, Any]:
    key = raw["key"]
    tiers = raw.get("tiers") or []
    aliases = aliases_map.get(key) or raw.get("aliases") or []
    entry: dict[str, Any] = {
        "key": key,
        "name": raw["name"],
        "company": raw.get("company", "generic"),
        "category": raw.get("category", "other"),
        "icon": raw.get("icon", "credit_card"),
        "color": raw.get("color", "#007AFF"),
        "url": raw.get("url", ""),
        "currency": raw.get("currency", "CNY"),
        "unit": raw.get("unit", "month"),
        "count": int(raw.get("count", 1)),
        "price": float(raw.get("price", 0.0)),
    }
    if raw.get("iconUrl") or raw.get("icon_url"):
        entry["icon_url"] = raw.get("iconUrl") or raw.get("icon_url")
    if tiers:
        entry["supports_stacked_tiers"] = True
        entry["tiers"] = list(tiers)
    if aliases:
        entry["aliases"] = list(aliases)
    raw_plans = raw.get("plans") or []
    if raw_plans:
        plans: list[dict[str, Any]] = []
        for p in raw_plans:
            plan_out: dict[str, Any] = {
                "label": p["label"],
                "price": float(p["price"]),
            }
            if p.get("currency"):
                plan_out["currency"] = p["currency"]
            if p.get("unit"):
                plan_out["unit"] = p["unit"]
            if p.get("count") is not None:
                plan_out["count"] = int(p["count"])
            display_name = p.get("displayName") or p.get("display_name")
            if display_name:
                plan_out["display_name"] = display_name
            plans.append(plan_out)
        entry["plans"] = plans
    return entry


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--app-dir",
        default=str(DEFAULT_APP_DIR),
        help="Path to iSubscribe/app directory",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing company YAML files",
    )
    args = parser.parse_args()

    app_dir = Path(args.app_dir).resolve()
    app_presets_json = app_dir / "assets" / "data" / "presets.json"
    preset_repo_dart = app_dir / "lib" / "core" / "presets" / "preset_repository.dart"

    presets_raw = json.loads(app_presets_json.read_text(encoding="utf-8"))
    dart_text = preset_repo_dart.read_text(encoding="utf-8")
    company_meta = parse_company_meta(dart_text)
    aliases_map = parse_preset_aliases(dart_text)

    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in presets_raw:
        company_key = item.get("company", "generic")
        grouped.setdefault(company_key, []).append(convert_preset(item, aliases_map))

    COMPANIES_DIR.mkdir(parents=True, exist_ok=True)
    written = 0
    skipped = 0
    for company_key in sorted(grouped.keys()):
        target = COMPANIES_DIR / f"{company_key}.yaml"
        if target.exists() and not args.overwrite:
            skipped += 1
            continue
        c_info = company_meta.get(
            company_key,
            {
                "zh": company_key,
                "en": company_key,
                "zh_sort": company_key,
                "en_sort": company_key,
            },
        )
        doc = {
            "companies": {company_key: c_info},
            "presets": grouped[company_key],
        }
        target.write_text(dump_yaml(doc), encoding="utf-8")
        written += 1

    print(
        f"Seeded {len(presets_raw)} presets across {len(grouped)} company files "
        f"(written={written}, skipped={skipped})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
