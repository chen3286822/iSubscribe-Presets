#!/usr/bin/env python3
"""Validate per-company YAML files and build index.yaml + dist/presets.{yaml,json}."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import yaml


REGISTRY_DIR = Path(__file__).resolve().parents[1]
COMPANIES_DIR = REGISTRY_DIR / "companies"
INDEX_YAML = REGISTRY_DIR / "index.yaml"
DIST_DIR = REGISTRY_DIR / "dist"
DIST_YAML = DIST_DIR / "presets.yaml"
DIST_JSON = DIST_DIR / "presets.json"
DIST_MANIFEST = DIST_DIR / "manifest.json"

VALID_UNITS = {"day", "week", "month", "year", "once"}
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
ANNUAL_HINT_RE = re.compile(
    r"((?<!半)年卡|(?<!半)包年|(?<!半)年付|\bannual\b|\byearly\b)", re.IGNORECASE
)
SEMIANNUAL_HINT_RE = re.compile(
    r"(半年卡|包半年|半年付|\bsemi-?annual\b)", re.IGNORECASE
)
QUARTERLY_HINT_RE = re.compile(r"(季卡|包季|\bquarterly\b)", re.IGNORECASE)
MONTHLY_HINT_RE = re.compile(r"(月卡|包月|月付|\bmonthly\b)", re.IGNORECASE)
BARE_DISPLAY_NAMES = {
    "连续包月",
    "连续包年",
    "包月",
    "包年",
    "月卡",
    "年卡",
    "季卡",
    "vip月卡",
    "vip年卡",
    "vip连续包月",
    "vip连续包年",
}


class CleanYamlDumper(yaml.SafeDumper):
    pass


def _str_representer(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    if "\n" in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


CleanYamlDumper.add_representer(str, _str_representer)


def dump_yaml(data: Any) -> str:
    return yaml.dump(
        data,
        Dumper=CleanYamlDumper,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        width=100,
    )


def validate_preset_item(
    preset: dict[str, Any],
    companies: dict[str, dict[str, Any]],
    seen_keys: set[str],
    source_label: str,
) -> list[str]:
    errors: list[str] = []
    key = str(preset.get("key", "")).strip()
    name = str(preset.get("name", "")).strip()
    if not key:
        errors.append(f"{source_label}: preset missing non-empty 'key'")
        return errors
    if key in seen_keys:
        errors.append(f"{source_label}: duplicate preset key '{key}'")
    seen_keys.add(key)

    if not name:
        errors.append(f"{source_label} ({key}): missing non-empty 'name'")

    company = str(preset.get("company", "generic")).strip() or "generic"
    url = str(preset.get("url", "")).strip()
    if company == "generic" and url:
        errors.append(
            f"{source_label} ({key}): branded services with url '{url}' must not use company 'generic'"
        )
    if company != "generic" and company not in companies:
        errors.append(
            f"{source_label} ({key}): company '{company}' is not defined in companies"
        )

    tiers = preset.get("tiers") or []
    if preset.get("supports_stacked_tiers") is True and (
        not isinstance(tiers, list) or len(tiers) < 2
    ):
        errors.append(
            f"{source_label} ({key}): supports_stacked_tiers=true requires at least 2 tiers"
        )

    unit = str(preset.get("unit", "month")).strip()
    if unit not in VALID_UNITS:
        errors.append(f"{source_label} ({key}): invalid unit '{unit}'")

    try:
        count = int(preset.get("count", 1))
        if count < 1:
            errors.append(f"{source_label} ({key}): count must be >= 1")
    except (TypeError, ValueError):
        errors.append(f"{source_label} ({key}): invalid integer count")

    try:
        price = float(preset.get("price", 0.0))
        if price < 0:
            errors.append(f"{source_label} ({key}): price must be >= 0")
    except (TypeError, ValueError):
        errors.append(f"{source_label} ({key}): invalid numeric price")

    currency = str(preset.get("currency", "CNY")).strip()
    if not CURRENCY_RE.match(currency):
        errors.append(
            f"{source_label} ({key}): currency '{currency}' must be 3 uppercase letters"
        )

    color = str(preset.get("color", "#007AFF")).strip()
    if not HEX_COLOR_RE.match(color):
        errors.append(
            f"{source_label} ({key}): color '{color}' must match #RRGGBB"
        )

    plans = preset.get("plans") or []
    if not isinstance(plans, list):
        errors.append(f"{source_label} ({key}): 'plans' must be a list")
    else:
        for idx, plan in enumerate(plans):
            if not isinstance(plan, dict):
                errors.append(f"{source_label} ({key}): plans[{idx}] must be a mapping")
                continue
            label = str(plan.get("label", "")).strip()
            if not label:
                errors.append(f"{source_label} ({key}): plans[{idx}] missing label")
            try:
                p_price = float(plan["price"])
                if p_price < 0:
                    errors.append(
                        f"{source_label} ({key}): plans[{idx}] price must be >= 0"
                    )
            except (KeyError, TypeError, ValueError):
                errors.append(
                    f"{source_label} ({key}): plans[{idx}] invalid or missing price"
                )
            if plan.get("unit") is not None and str(plan["unit"]) not in VALID_UNITS:
                errors.append(
                    f"{source_label} ({key}): plans[{idx}] invalid unit '{plan['unit']}'"
                )
            if plan.get("currency") is not None and not CURRENCY_RE.match(
                str(plan["currency"])
            ):
                errors.append(
                    f"{source_label} ({key}): plans[{idx}] invalid currency '{plan['currency']}'"
                )

            eff_unit = str(plan.get("unit") or unit).strip()
            try:
                eff_count = int(plan.get("count") if plan.get("count") is not None else count)
            except (TypeError, ValueError):
                eff_count = 1
            dn = str(plan.get("display_name") or plan.get("displayName") or "").strip()
            hint_text = f"{label} {dn}"
            has_annual = bool(ANNUAL_HINT_RE.search(hint_text))
            has_monthly = bool(MONTHLY_HINT_RE.search(hint_text))
            if SEMIANNUAL_HINT_RE.search(hint_text):
                if eff_unit != "month" or eff_count != 6:
                    errors.append(
                        f"{source_label} ({key}): plans[{idx}] '{label}' indicates semi-annual billing but effective cycle is '{eff_count} {eff_unit}'"
                    )
            elif QUARTERLY_HINT_RE.search(hint_text):
                if eff_unit != "month" or eff_count != 3:
                    errors.append(
                        f"{source_label} ({key}): plans[{idx}] '{label}' indicates quarterly billing but effective cycle is '{eff_count} {eff_unit}'"
                    )
            elif has_annual and has_monthly:
                if eff_unit not in {"month", "year"}:
                    errors.append(
                        f"{source_label} ({key}): plans[{idx}] '{label}' indicates monthly/annual billing but effective unit is '{eff_unit}'"
                    )
            elif has_annual and eff_unit != "year":
                errors.append(
                    f"{source_label} ({key}): plans[{idx}] '{label}' indicates annual billing but effective unit is '{eff_unit}'"
                )
            elif has_monthly and eff_unit != "month":
                errors.append(
                    f"{source_label} ({key}): plans[{idx}] '{label}' indicates monthly billing but effective unit is '{eff_unit}'"
                )
            if dn and dn.lower().replace(" ", "") in BARE_DISPLAY_NAMES:
                errors.append(
                    f"{source_label} ({key}): plans[{idx}] display_name '{dn}' must include the brand/service name"
                )

    return errors


def load_and_validate_registry() -> tuple[
    list[str], dict[str, dict[str, Any]], list[dict[str, Any]], list[str]
]:
    if not COMPANIES_DIR.exists():
        raise FileNotFoundError(f"Missing directory: {COMPANIES_DIR}")

    files = sorted(COMPANIES_DIR.glob("*.yaml")) + sorted(COMPANIES_DIR.glob("*.yml"))
    if not files:
        raise ValueError(f"No company YAML files found in {COMPANIES_DIR}")

    companies: dict[str, dict[str, Any]] = {}
    presets: list[dict[str, Any]] = []
    includes: list[str] = []
    errors: list[str] = []

    raw_docs: list[tuple[Path, dict[str, Any]]] = []
    for path in files:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            errors.append(f"{path.name}: top-level YAML must be a mapping")
            continue
        raw_docs.append((path, data))
        includes.append(f"companies/{path.name}")
        raw_companies = data.get("companies") or {}
        if isinstance(raw_companies, dict):
            for c_key, c_val in raw_companies.items():
                if not isinstance(c_val, dict):
                    errors.append(f"{path.name}: company '{c_key}' must be a mapping")
                    continue
                companies[str(c_key)] = dict(c_val)
        elif isinstance(raw_companies, list):
            for c_val in raw_companies:
                if isinstance(c_val, dict) and c_val.get("key"):
                    c_key = str(c_val["key"])
                    companies[c_key] = {
                        k: v for k, v in c_val.items() if k != "key"
                    }

    seen_keys: set[str] = set()
    for path, data in raw_docs:
        file_presets = data.get("presets") or []
        if not isinstance(file_presets, list):
            errors.append(f"{path.name}: 'presets' must be a list")
            continue
        for item in file_presets:
            if not isinstance(item, dict):
                errors.append(f"{path.name}: preset item must be a mapping")
                continue
            errors.extend(validate_preset_item(item, companies, seen_keys, path.name))
            presets.append(item)

    return includes, companies, presets, errors


def strip_volatile(doc: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in doc.items() if k not in {"version", "updated_at"}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Only validate companies/*.yaml without touching or checking dist/",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate and verify index.yaml and dist/ match companies/*.yaml",
    )
    args = parser.parse_args()

    includes, companies, presets, errors = load_and_validate_registry()
    if errors:
        for err in errors:
            print(f"ERROR: {err}")
        return 1

    if args.validate_only:
        print(f"Validation OK: {len(companies)} companies, {len(presets)} presets.")
        return 0

    now = dt.datetime.now(dt.timezone.utc)
    version = now.strftime("%Y.%m.%d")
    updated_at = now.strftime("%Y-%m-%d")

    index_doc = {
        "schema_version": 2,
        "name": "iSubscribe 社区订阅模板库",
        "version": version,
        "updated_at": updated_at,
        "description": "开源可持续更新的消费级订阅与软件会员模板库（按公司拆分 YAML）",
        "includes": includes,
    }

    compiled_doc = {
        "schema_version": 2,
        "name": "iSubscribe 社区订阅模板库",
        "version": version,
        "updated_at": updated_at,
        "description": "开源可持续更新的消费级订阅与软件会员模板库（单文件全量编译版）",
        "companies": dict(sorted(companies.items(), key=lambda kv: kv[0])),
        "presets": presets,
    }

    if args.check:
        if not INDEX_YAML.exists() or not DIST_YAML.exists() or not DIST_JSON.exists():
            print("ERROR: index.yaml or dist/ outputs missing. Run scripts/build_registry.py.")
            return 1
        existing_index = yaml.safe_load(INDEX_YAML.read_text(encoding="utf-8"))
        existing_dist_yaml = yaml.safe_load(DIST_YAML.read_text(encoding="utf-8"))
        existing_dist_json = json.loads(DIST_JSON.read_text(encoding="utf-8"))
        if strip_volatile(existing_index) != strip_volatile(index_doc):
            print("ERROR: index.yaml is out of date. Run scripts/build_registry.py.")
            return 1
        if strip_volatile(existing_dist_yaml) != strip_volatile(compiled_doc):
            print("ERROR: dist/presets.yaml is out of date. Run scripts/build_registry.py.")
            return 1
        if strip_volatile(existing_dist_json) != strip_volatile(compiled_doc):
            print("ERROR: dist/presets.json is out of date. Run scripts/build_registry.py.")
            return 1
        print(f"Check OK: {len(companies)} companies, {len(presets)} presets in sync.")
        return 0

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    INDEX_YAML.write_text(dump_yaml(index_doc), encoding="utf-8")
    yaml_text = dump_yaml(compiled_doc)
    DIST_YAML.write_text(yaml_text, encoding="utf-8")
    DIST_JSON.write_text(
        json.dumps(compiled_doc, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    manifest = {
        "schema_version": 2,
        "version": version,
        "updated_at": updated_at,
        "companies_count": len(companies),
        "presets_count": len(presets),
        "yaml_sha256": hashlib.sha256(yaml_text.encode("utf-8")).hexdigest(),
    }
    DIST_MANIFEST.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Built registry: {len(companies)} companies, {len(presets)} presets.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
