#!/usr/bin/env python3
"""Generate v2 company/preset YAML entries for new services using an OpenAI-compatible LLM."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any

import yaml

from build_registry import dump_yaml, load_and_validate_registry, validate_preset_item
from check_updates import fetch_url_text


REGISTRY_DIR = Path(__file__).resolve().parents[1]
COMPANIES_DIR = REGISTRY_DIR / "companies"

VALID_CATEGORIES = [
    "ai",
    "shopping",
    "entertainment",
    "music-reading",
    "cloud",
    "tools",
    "gaming",
    "security",
    "network",
    "telecom",
    "dining",
    "fitness",
    "social",
]


def parse_service_specs(raw_services: str, input_file: str) -> list[tuple[str, str]]:
    specs: list[tuple[str, str]] = []
    if raw_services.strip():
        for part in raw_services.split(","):
            item = part.strip()
            if item:
                specs.append((item, ""))
    if input_file.strip():
        for line in Path(input_file).read_text(encoding="utf-8").splitlines():
            clean = line.strip()
            if not clean or clean.startswith("#"):
                continue
            if "|" in clean:
                name, url = clean.split("|", 1)
                specs.append((name.strip(), url.strip()))
            else:
                specs.append((clean, ""))
    return specs


def discover_via_llm(
    *,
    api_key: str,
    base_url: str,
    model: str,
    service_name: str,
    pricing_url: str,
    page_text: str,
) -> dict[str, Any]:
    system_prompt = (
        "Generate an iSubscribe v2 preset entry in strict JSON.\n"
        f"Allowed categories: {', '.join(VALID_CATEGORIES)}.\n"
        "Allowed units: day, week, month, year, once.\n"
        "Return strict JSON with keys:\n"
        '{\n'
        '  "company_key": "lowercase_snake_id",\n'
        '  "company_info": {"zh": "...", "en": "...", "zh_sort": "pinyin_or_en", "en_sort": "en"},\n'
        '  "preset": {\n'
        '    "key": "lowercase_snake_id",\n'
        '    "name": "Display Name",\n'
        '    "company": "same_as_company_key",\n'
        '    "category": "one_of_allowed_categories",\n'
        '    "icon": "sparkles|cloud|doc|bag|film|music|game|lock|server|phone|dining|fitness|social",\n'
        '    "color": "#RRGGBB",\n'
        '    "url": "https://...",\n'
        '    "currency": "USD|CNY|HKD|EUR|JPY",\n'
        '    "unit": "month|year|...",\n'
        '    "count": 1,\n'
        '    "price": 10.0,\n'
        '    "supports_stacked_tiers": false,\n'
        '    "aliases": ["alias1", "alias2"],\n'
        '    "plans": [{"label": "Pro", "price": 10.0, "display_name": "..."}]\n'
        "  }\n"
        "}"
    )
    user_prompt = f"Service: {service_name}\nPricing URL: {pricing_url or 'N/A'}\n"
    if page_text:
        user_prompt += f"\nFetched Pricing Page:\n{page_text}\n"

    endpoint = base_url.rstrip("/") + "/chat/completions"
    body_obj: dict[str, Any] = {
        "model": model,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    effort = os.environ.get("LLM_REASONING_EFFORT", "").strip()
    if not effort and "generativelanguage.googleapis.com" in base_url:
        effort = "low"
    if effort:
        body_obj["reasoning_effort"] = effort

    payload = json.dumps(body_obj).encode("utf-8")

    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        body = json.loads(resp.read().decode("utf-8"))

    content = body["choices"][0]["message"]["content"].strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.DOTALL)
    return json.loads(content)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--services",
        default="",
        help='Comma-separated service names, e.g. "Figma,Linear,Vercel"',
    )
    parser.add_argument(
        "--input",
        default="",
        help="Path to text file with one 'ServiceName' or 'ServiceName | https://...' per line",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print generated YAML without writing to companies/",
    )
    args = parser.parse_args()

    specs = parse_service_specs(args.services, args.input)
    if not specs:
        print("Provide --services or --input.", file=sys.stderr)
        return 1

    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not api_key:
        print("ERROR: LLM_API_KEY environment variable is required.", file=sys.stderr)
        return 1
    base_url = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1").strip()
    model = os.environ.get("LLM_MODEL", "deepseek-chat").strip()

    _, existing_companies, existing_presets, _ = load_and_validate_registry()
    seen_keys = {str(p["key"]) for p in existing_presets}
    existing_names = {str(p["name"]).strip().lower() for p in existing_presets}

    added = 0
    for svc_name, pricing_url in specs:
        if svc_name.lower() in existing_names:
            print(f"Skipping '{svc_name}': already present in registry.")
            continue

        page_text = ""
        if pricing_url:
            try:
                page_text = fetch_url_text(pricing_url)
            except Exception as exc:
                print(f"WARN: could not fetch {pricing_url}: {exc}")

        generated = discover_via_llm(
            api_key=api_key,
            base_url=base_url,
            model=model,
            service_name=svc_name,
            pricing_url=pricing_url,
            page_text=page_text,
        )
        c_key = str(generated["company_key"]).strip()
        c_info = generated["company_info"]
        preset = generated["preset"]
        preset["company"] = c_key

        temp_companies = {**existing_companies, c_key: c_info}
        errors = validate_preset_item(
            preset, temp_companies, set(seen_keys), f"discover:{svc_name}"
        )
        if errors:
            print(f"ERROR for '{svc_name}': {errors}")
            continue

        seen_keys.add(str(preset["key"]))
        existing_companies[c_key] = c_info

        target_file = COMPANIES_DIR / f"{c_key}.yaml"
        if target_file.exists():
            doc = yaml.safe_load(target_file.read_text(encoding="utf-8")) or {}
        else:
            doc = {"companies": {c_key: c_info}, "presets": []}
        doc.setdefault("companies", {})[c_key] = c_info
        doc.setdefault("presets", []).append(preset)

        if args.dry_run:
            print(f"--- DRY RUN ({target_file.name}) ---")
            print(dump_yaml(doc))
        else:
            target_file.write_text(dump_yaml(doc), encoding="utf-8")
            print(f"Added '{preset['key']}' into {target_file.name}")
        added += 1

    print(f"Done. Processed {len(specs)} item(s), added {added}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
