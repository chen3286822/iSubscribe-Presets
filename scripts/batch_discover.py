#!/usr/bin/env python3
"""Batch-generate v2 company/preset YAML entries from catalogs or lists via LLM."""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import yaml

from build_registry import (
    ANNUAL_HINT_RE,
    BARE_DISPLAY_NAMES,
    MONTHLY_HINT_RE,
    QUARTERLY_HINT_RE,
    SEMIANNUAL_HINT_RE,
    dump_yaml,
    load_and_validate_registry,
    validate_preset_item,
)
from check_updates import USER_AGENT, fetch_url_text

GENERIC_SEGMENT_TOKENS = {
    "会员",
    "vip",
    "svip",
    "月卡",
    "季卡",
    "年卡",
    "半年卡",
    "短剧",
    "黑钻",
    "专业版",
    "高级版",
    "个人版",
    "青春版",
    "免费版",
    "标准版",
    "极速",
    "短剧会员",
    "白金会员",
    "钻石会员",
    "黄金会员",
    "超级会员",
}


REGISTRY_DIR = Path(__file__).resolve().parents[1]
COMPANIES_DIR = REGISTRY_DIR / "companies"
CATALOG_DIR = REGISTRY_DIR / "catalog"
SOURCES_YAML = REGISTRY_DIR / "sources.yaml"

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

VALID_ICONS = [
    "sparkles",
    "brain",
    "code",
    "palette",
    "search",
    "doc",
    "bolt",
    "apps",
    "lock",
    "globe",
    "cloud",
    "film",
    "play",
    "tv",
    "music",
    "book",
    "bag",
    "game",
    "server",
    "phone",
    "wifi",
    "dining",
    "fitness",
    "social",
    "credit_card",
]


def _normalize_token(s: str) -> str:
    return re.sub(r"[\s_\-:：/()（）.·+]+", "", s.strip().lower())


def _parse_lines(lines: list[str], region_hint: str) -> list[dict[str, str]]:
    specs: list[dict[str, str]] = []
    for line in lines:
        clean = line.strip()
        if not clean or clean.startswith("#"):
            continue
        if "|" in clean:
            name, url = clean.split("|", 1)
            specs.append(
                {
                    "name": name.strip(),
                    "url": url.strip(),
                    "region": region_hint,
                }
            )
        else:
            specs.append({"name": clean, "url": "", "region": region_hint})
    return specs


def collect_specs(
    catalog_choice: str,
    raw_services: str,
    input_file: str,
) -> list[dict[str, str]]:
    specs: list[dict[str, str]] = []
    if catalog_choice in {"china_top_200", "all"}:
        cn_file = CATALOG_DIR / "china_top_200.txt"
        if cn_file.exists():
            specs.extend(_parse_lines(cn_file.read_text(encoding="utf-8").splitlines(), "cn"))
    if catalog_choice in {"global_top_500", "all"}:
        gl_file = CATALOG_DIR / "global_top_500.txt"
        if gl_file.exists():
            specs.extend(_parse_lines(gl_file.read_text(encoding="utf-8").splitlines(), "global"))
    if raw_services.strip():
        specs.extend(_parse_lines(raw_services.split(","), "auto"))
    if input_file.strip():
        specs.extend(
            _parse_lines(
                Path(input_file).read_text(encoding="utf-8").splitlines(),
                "auto",
            )
        )
    return specs


def _is_meaningful_token(norm: str) -> bool:
    return len(norm) >= 3 or (
        len(norm) >= 2 and any("\u4e00" <= ch <= "\u9fff" for ch in norm)
    )


def _strip_membership_suffix(s: str) -> str:
    return re.sub(
        r"(?:豪华|白金|钻石|付费|免费|超级|普通|黄金)?(?:svip|vip|会员|专业版|高级版|个人版)\s*$",
        "",
        s.strip(),
        flags=re.IGNORECASE,
    ).strip()


def _expand_name_tokens(raw_name: str, *, require_meaningful: bool = True) -> set[str]:
    out: set[str] = set()
    clean = str(raw_name or "").strip()
    if not clean:
        return out

    def _add(candidate: str, force: bool = False) -> None:
        norm = _normalize_token(candidate)
        if not norm or norm in GENERIC_SEGMENT_TOKENS:
            return
        if force or not require_meaningful or _is_meaningful_token(norm):
            out.add(norm)

    _add(clean, force=not require_meaningful)
    stripped = _strip_membership_suffix(clean)
    if stripped and stripped != clean:
        _add(stripped)

    if "/" in clean:
        for seg in clean.split("/"):
            seg_clean = seg.strip()
            if not seg_clean:
                continue
            _add(seg_clean)
            seg_stripped = _strip_membership_suffix(seg_clean)
            if seg_stripped and seg_stripped != seg_clean:
                _add(seg_stripped)

    return out


def build_existing_lookup(existing_presets: list[dict[str, Any]]) -> set[str]:
    tokens: set[str] = set()
    for p in existing_presets:
        for field in (p.get("key"), p.get("name")):
            if field:
                tokens.update(_expand_name_tokens(str(field), require_meaningful=False))
        for alias in p.get("aliases") or []:
            tokens.update(_expand_name_tokens(str(alias), require_meaningful=True))
    return tokens


def lookup_app_store_id(name: str, country: str) -> str | None:
    cleaned = _strip_membership_suffix(name.split("/", 1)[0]) or name.strip()
    query = urllib.parse.urlencode(
        {"term": cleaned, "country": country, "entity": "software", "limit": 5}
    )
    url = f"https://itunes.apple.com/search?{query}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        results = data.get("results") or []
        norm_clean = _normalize_token(cleaned)
        for res in results:
            track_id = res.get("trackId")
            track_name = _normalize_token(str(res.get("trackName", "")))
            if not track_id or not track_name:
                continue
            if norm_clean and (
                norm_clean in track_name
                or track_name in norm_clean
                or (len(norm_clean) >= 4 and norm_clean[:2] == track_name[:2])
            ):
                return str(track_id)
    except Exception:
        return None
    return None


def call_llm_batch(
    *,
    api_key: str,
    base_url: str,
    model: str,
    batch_items: list[dict[str, str]],
    existing_company_keys: list[str],
) -> list[dict[str, Any]]:
    system_prompt = (
        "You are a subscription pricing catalog builder for iSubscribe.\n"
        "Generate accurate v2 preset entries in STRICT JSON for EVERY item in the input batch.\n"
        f"Allowed categories: {', '.join(VALID_CATEGORIES)}.\n"
        f"Allowed icons: {', '.join(VALID_ICONS)}.\n"
        "Allowed units: day, week, month, year, once.\n"
        "Rules:\n"
        "1. Only reuse an existing company_key from existing_companies if the service is TRULY owned by that parent company. NEVER force an unrelated brand into an existing company, and NEVER put branded services into 'generic'.\n"
        "2. For region='cn', prefer CNY and Mainland China official list pricing; for region='global', prefer USD/HKD/EUR standard list pricing. Do NOT include temporary first-month promo/trial discount plans.\n"
        "3. Include realistic standard plans[] (up to 4 common tiers). Whenever a plan's billing cycle differs from the outer preset unit (e.g., an annual plan inside a monthly preset), you MUST explicitly set `unit: \"year\"` (or `\"month\"`) on that plan! Furthermore, `price` on any `year`, multi-month, or multi-year plan MUST be the actual total charge per billing period (e.g., $180.0 with `unit: \"year\"`, NEVER a monthly-equivalent marketing price like $15/mo billed annually), and multi-month/multi-year plans (e.g., 3 Months, 6 Months, 2-Year, 3-Year) MUST include explicit `count` (`3`, `6`, `2`, `3`). When paid tiers exist, the outer preset `price` MUST be the primary paid tier's price (never 0.0 Free tier).\n"
        "4. Every plan's `display_name` MUST include the brand/service name (e.g. '小宇宙播客会员 年卡', NEVER bare '连续包月' or 'VIP年卡').\n"
        "5. Set `supports_stacked_tiers: false` unless the service genuinely has >=2 stacked hierarchical membership tiers (e.g. SVIP containing VIP) AND you provide those tiers in `tiers[]`.\n"
        "6. Return STRICT JSON ONLY matching:\n"
        '{"items": [\n'
        "  {\n"
        '    "company_key": "lowercase_snake_id",\n'
        '    "company_info": {"zh": "...", "en": "...", "zh_sort": "pinyin_or_en", "en_sort": "en"},\n'
        '    "preset": {\n'
        '      "key": "lowercase_snake_id",\n'
        '      "name": "Display Name",\n'
        '      "company": "same_as_company_key",\n'
        '      "category": "one_of_allowed_categories",\n'
        '      "icon": "one_of_allowed_icons",\n'
        '      "color": "#RRGGBB",\n'
        '      "url": "https://...",\n'
        '      "currency": "CNY|USD|HKD|EUR|JPY",\n'
        '      "unit": "month|year|day|week|once",\n'
        '      "count": 1,\n'
        '      "price": 10.0,\n'
        '      "supports_stacked_tiers": false,\n'
        '      "aliases": ["alias1", "alias2"],\n'
        '      "plans": [{"label": "连续包月", "price": 18.0, "unit": "month", "display_name": "服务名 连续包月"}, {"label": "年卡", "price": 168.0, "unit": "year", "display_name": "服务名 年卡"}]\n'
        "    }\n"
        "  }\n"
        "]}"
    )

    items_desc = []
    for it in batch_items:
        line = f"- name: {it['name']} | region: {it['region']}"
        if it["url"]:
            line += f" | url: {it['url']}"
        if it.get("excerpt"):
            line += f"\n  page_excerpt: {it['excerpt']}"
        items_desc.append(line)

    user_prompt = (
        f"existing_companies: {', '.join(existing_company_keys[:120])}\n\n"
        "Services to generate:\n" + "\n".join(items_desc)
    )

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
    last_exc: Exception | None = None
    parsed: Any = None
    backoff_delays = [6, 14, 28]
    json_retries = 0
    for attempt in range(4):
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            content = body["choices"][0]["message"]["content"].strip()
            if content.startswith("```"):
                content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.DOTALL)
            parsed = json.loads(content)
            break
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:350]
            last_exc = RuntimeError(f"HTTP {exc.code}: {detail}")
            if exc.code in {429, 503} and attempt < 3:
                wait_s = backoff_delays[attempt] + random.uniform(0.5, 2.5)
                print(f"  Retrying batch after HTTP {exc.code} in {wait_s:.1f}s...")
                time.sleep(wait_s)
                continue
            raise last_exc from exc
        except (TimeoutError, socket.timeout, urllib.error.URLError) as exc:
            last_exc = exc
            if attempt < 3:
                wait_s = backoff_delays[attempt] + random.uniform(0.5, 2.5)
                print(f"  Retrying batch after {type(exc).__name__} in {wait_s:.1f}s...")
                time.sleep(wait_s)
                continue
            raise
        except json.JSONDecodeError as exc:
            last_exc = exc
            if json_retries < 2 and attempt < 3:
                json_retries += 1
                wait_s = 3.0 + random.uniform(0.5, 1.5)
                print(f"  Retrying batch after JSONDecodeError ({exc}) in {wait_s:.1f}s...")
                time.sleep(wait_s)
                continue
            raise

    if parsed is None:
        raise last_exc or RuntimeError("Empty LLM response")

    if isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
        return [x for x in parsed["items"] if isinstance(x, dict)]
    if isinstance(parsed, dict) and "preset" in parsed:
        return [parsed]
    return []


def call_llm_batch_with_split(
    *,
    api_key: str,
    base_url: str,
    model: str,
    batch_items: list[dict[str, str]],
    existing_company_keys: list[str],
    delay: float,
) -> tuple[list[dict[str, Any]], int]:
    """Calls call_llm_batch; if a larger batch fails after retries, splits into sub-batches of 2."""
    try:
        items = call_llm_batch(
            api_key=api_key,
            base_url=base_url,
            model=model,
            batch_items=batch_items,
            existing_company_keys=existing_company_keys,
        )
        return items, 0
    except Exception as exc:
        if len(batch_items) < 4:
            print(f"  WARN: Batch LLM call failed: {exc}")
            return [], len(batch_items)
        print(f"  WARN: Batch of {len(batch_items)} failed ({exc}); splitting into sub-batches of 2...")
        collected: list[dict[str, Any]] = []
        failed = 0
        for sub_start in range(0, len(batch_items), 2):
            sub_chunk = batch_items[sub_start : sub_start + 2]
            if delay > 0:
                time.sleep(delay)
            try:
                collected.extend(
                    call_llm_batch(
                        api_key=api_key,
                        base_url=base_url,
                        model=model,
                        batch_items=sub_chunk,
                        existing_company_keys=existing_company_keys,
                    )
                )
            except Exception as sub_exc:
                print(f"  WARN: Sub-batch failed ({', '.join(x['name'] for x in sub_chunk)}): {sub_exc}")
                failed += len(sub_chunk)
        return collected, failed


def sanitize_preset(preset: dict[str, Any], company_key: str) -> dict[str, Any]:
    out = dict(preset)
    out["key"] = re.sub(r"[^a-z0-9_]+", "_", str(out.get("key", "")).strip().lower()).strip("_")
    out["company"] = company_key
    cat = str(out.get("category", "tools")).strip()
    if cat not in VALID_CATEGORIES:
        out["category"] = "tools"
    icon = str(out.get("icon", "credit_card")).strip()
    if icon not in VALID_ICONS:
        out["icon"] = "credit_card"
    color = str(out.get("color", "#007AFF")).strip()
    if not color.startswith("#"):
        color = f"#{color}"
    if not re.match(r"^#[0-9A-Fa-f]{6}$", color):
        color = "#007AFF"
    out["color"] = color.upper()
    out["currency"] = str(out.get("currency", "USD")).strip().upper()[:3] or "USD"
    unit = str(out.get("unit", "month")).strip().lower()
    out["unit"] = unit if unit in {"day", "week", "month", "year", "once"} else "month"
    try:
        out["count"] = max(1, int(out.get("count", 1)))
    except (TypeError, ValueError):
        out["count"] = 1
    try:
        out["price"] = max(0.0, float(out.get("price", 0.0)))
    except (TypeError, ValueError):
        out["price"] = 0.0

    tiers = out.get("tiers")
    if isinstance(tiers, list) and len(tiers) >= 2:
        out["tiers"] = [str(t).strip() for t in tiers if str(t).strip()]
        out["supports_stacked_tiers"] = len(out["tiers"]) >= 2
    else:
        out.pop("tiers", None)
        out["supports_stacked_tiers"] = False

    clean_plans = []
    for pl in out.get("plans") or []:
        if not isinstance(pl, dict):
            continue
        label = str(pl.get("label", "")).strip()
        if not label:
            continue
        try:
            p_price = max(0.0, float(pl.get("price", out["price"])))
        except (TypeError, ValueError):
            continue
        p_out: dict[str, Any] = {"label": label, "price": p_price}
        if pl.get("currency"):
            p_out["currency"] = str(pl["currency"]).strip().upper()[:3]

        raw_dn = str(pl.get("display_name") or pl.get("displayName") or "").strip()
        hint_text = f"{label} {raw_dn}"
        has_annual = bool(ANNUAL_HINT_RE.search(hint_text))
        has_monthly = bool(MONTHLY_HINT_RE.search(hint_text))
        explicit_unit = str(pl.get("unit") or "").strip().lower()
        if SEMIANNUAL_HINT_RE.search(hint_text):
            p_out["unit"] = "month"
            p_out["count"] = 6
        elif QUARTERLY_HINT_RE.search(hint_text):
            p_out["unit"] = "month"
            p_out["count"] = 3
        elif has_annual and has_monthly:
            p_out["unit"] = explicit_unit if explicit_unit in {"month", "year"} else out["unit"]
        elif has_annual:
            p_out["unit"] = "year"
        elif has_monthly:
            p_out["unit"] = "month"
        elif explicit_unit in {"day", "week", "month", "year", "once"}:
            p_out["unit"] = explicit_unit
        else:
            p_out["unit"] = out["unit"]

        if pl.get("count") is not None and "count" not in p_out:
            try:
                p_out["count"] = max(1, int(pl["count"]))
            except (TypeError, ValueError):
                pass

        if raw_dn:
            if raw_dn.lower().replace(" ", "") in BARE_DISPLAY_NAMES:
                svc_name = str(out.get("name", "")).strip()
                p_out["display_name"] = f"{svc_name} {raw_dn}".strip() if svc_name else raw_dn
            else:
                p_out["display_name"] = raw_dn
        clean_plans.append(p_out)
    if clean_plans:
        out["plans"] = clean_plans
    else:
        out.pop("plans", None)
    return out


def append_to_sources_yaml(new_sources: list[dict[str, Any]]) -> int:
    if not new_sources or not SOURCES_YAML.exists():
        return 0
    doc = yaml.safe_load(SOURCES_YAML.read_text(encoding="utf-8")) or {}
    sources: list[dict[str, Any]] = doc.setdefault("sources", [])
    existing_keys = {str(s.get("key", "")) for s in sources}
    added = 0
    for s in new_sources:
        if s["key"] not in existing_keys:
            sources.append(s)
            existing_keys.add(s["key"])
            added += 1
    if added > 0:
        SOURCES_YAML.write_text(dump_yaml(doc), encoding="utf-8")
    return added


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--catalog",
        choices=["none", "china_top_200", "global_top_500", "all"],
        default="none",
        help="Built-in seed catalog to expand from (default: none)",
    )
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
        "--limit",
        type=int,
        default=50,
        help="Max new services to add in this run (0 = all remaining; default: 50)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=5,
        help="Services generated per LLM request (default: 5)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=4.0,
        help="Seconds to wait between LLM batch calls (default: 4.0)",
    )
    parser.add_argument(
        "--enrich-appstore",
        action="store_true",
        help="Lookup Apple App Store IDs and register new entries in sources.yaml",
    )
    parser.add_argument(
        "--report",
        default="",
        help="Optional Markdown file path for batch summary report",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print generated YAML without writing to companies/",
    )
    args = parser.parse_args()

    all_specs = collect_specs(args.catalog, args.services, args.input)
    if not all_specs:
        print("Provide --catalog, --services, or --input.", file=sys.stderr)
        return 1

    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not api_key:
        print("ERROR: LLM_API_KEY environment variable is required.", file=sys.stderr)
        return 1
    base_url = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1").strip()
    model = os.environ.get("LLM_MODEL", "deepseek-chat").strip()

    _, existing_companies, existing_presets, _ = load_and_validate_registry()
    seen_keys = {str(p["key"]) for p in existing_presets}
    existing_tokens = build_existing_lookup(existing_presets)

    pending: list[dict[str, str]] = []
    skipped_existing = 0
    for spec in all_specs:
        spec_tokens = _expand_name_tokens(spec["name"], require_meaningful=False)
        if spec_tokens & existing_tokens:
            skipped_existing += 1
            continue
        pending.append(spec)
        existing_tokens.update(
            _expand_name_tokens(spec["name"], require_meaningful=True)
        )

    if args.limit > 0:
        pending = pending[: args.limit]

    print(
        f"Catalog total={len(all_specs)}, already_present={skipped_existing}, "
        f"queued_this_run={len(pending)}"
    )

    added_records: list[dict[str, Any]] = []
    new_sources: list[dict[str, Any]] = []
    failed_count = 0

    batch_size = max(1, min(args.batch_size, 15))
    for start in range(0, len(pending), batch_size):
        chunk = pending[start : start + batch_size]
        for item in chunk:
            if item["url"]:
                try:
                    item["excerpt"] = fetch_url_text(item["url"], timeout=10, max_chars=2500)
                except Exception:
                    item["excerpt"] = ""

        if start > 0 and args.delay > 0:
            time.sleep(args.delay)

        print(
            f"Generating batch {start // batch_size + 1} "
            f"({len(chunk)} items: {', '.join(x['name'] for x in chunk)})..."
        )
        generated_items, sub_failed = call_llm_batch_with_split(
            api_key=api_key,
            base_url=base_url,
            model=model,
            batch_items=chunk,
            existing_company_keys=sorted(existing_companies.keys()),
            delay=args.delay,
        )
        failed_count += sub_failed
        if not generated_items:
            continue

        batch_by_company: dict[Path, dict[str, Any]] = {}
        for idx_g, g in enumerate(generated_items):
            try:
                c_key = re.sub(
                    r"[^a-z0-9_]+",
                    "_",
                    str(g.get("company_key", "")).strip().lower(),
                ).strip("_")
                raw_preset = g.get("preset")
                if not c_key or not isinstance(raw_preset, dict):
                    failed_count += 1
                    continue

                if c_key == "generic" and str(raw_preset.get("url", "")).strip():
                    raw_k = re.sub(
                        r"[^a-z0-9_]+",
                        "_",
                        str(raw_preset.get("key", "")).strip().lower(),
                    ).strip("_")
                    c_key = re.sub(r"_(vip|svip|pro|plus|membership)$", "", raw_k) or raw_k

                c_info = g.get("company_info")
                if not isinstance(c_info, dict) or c_key != str(g.get("company_key", "")).strip().lower():
                    svc_label = str(raw_preset.get("name") or c_key).strip()
                    c_info = {"zh": svc_label, "en": svc_label}
                c_info_clean = {
                    "zh": str(c_info.get("zh") or c_info.get("en") or c_key).strip(),
                    "en": str(c_info.get("en") or c_info.get("zh") or c_key).strip(),
                    "zh_sort": str(c_info.get("zh_sort") or c_key).strip().lower(),
                    "en_sort": str(c_info.get("en_sort") or c_key).strip().lower(),
                }
                preset = sanitize_preset(raw_preset, c_key)
                if not preset["key"]:
                    failed_count += 1
                    continue

                temp_companies = {**existing_companies, c_key: c_info_clean}
                errors = validate_preset_item(
                    preset, temp_companies, set(seen_keys), f"batch:{preset['key']}"
                )
                if errors:
                    print(f"  WARN invalid item {preset.get('key')}: {errors}")
                    failed_count += 1
                    continue

                seen_keys.add(preset["key"])
                if c_key not in existing_companies:
                    existing_companies[c_key] = c_info_clean

                target_file = COMPANIES_DIR / f"{c_key}.yaml"
                if target_file in batch_by_company:
                    doc = batch_by_company[target_file]
                elif target_file.exists():
                    doc = yaml.safe_load(target_file.read_text(encoding="utf-8")) or {}
                else:
                    doc = {"companies": {c_key: existing_companies[c_key]}, "presets": []}

                doc.setdefault("companies", {}).setdefault(c_key, existing_companies[c_key])
                doc.setdefault("presets", []).append(preset)
                batch_by_company[target_file] = doc

                added_records.append(
                    {
                        "key": preset["key"],
                        "name": preset["name"],
                        "company": c_key,
                        "price": f"{preset['price']} {preset['currency']}/{preset['unit']}",
                        "plans_count": len(preset.get("plans") or []),
                    }
                )

                if args.enrich_appstore and not args.dry_run:
                    region = chunk[idx_g]["region"] if idx_g < len(chunk) else "global"
                    country = "cn" if region == "cn" else "us"
                    pricing_url = str(preset.get("url") or "").strip()
                    app_id = lookup_app_store_id(preset["name"], country)
                    if pricing_url or app_id:
                        src_entry: dict[str, Any] = {"key": preset["key"]}
                        if pricing_url:
                            src_entry["pricing_url"] = pricing_url
                        if app_id:
                            src_entry["app_store_id"] = app_id
                            src_entry["country"] = country
                        src_entry["region_note"] = f"{country.upper()} {preset['currency']} standard plans"
                        new_sources.append(src_entry)
            except Exception as exc:
                print(f"  WARN: Failed processing generated item: {exc}")
                failed_count += 1

        if args.dry_run:
            for path, doc in batch_by_company.items():
                print(f"--- DRY RUN ({path.name}) ---")
                print(dump_yaml(doc))
        else:
            for path, doc in batch_by_company.items():
                path.write_text(dump_yaml(doc), encoding="utf-8")

    sources_added = 0
    if not args.dry_run and args.enrich_appstore:
        sources_added = append_to_sources_yaml(new_sources)

    print(
        f"Done. Added={len(added_records)}, failed={failed_count}, "
        f"new_sources={sources_added}."
    )

    if args.report:
        lines = [
            "## 批量扩充订阅模板报告",
            "",
            f"- 目标目录：`{args.catalog}`（种子总数 `{len(all_specs)}`，已收录跳过 `{skipped_existing}`）",
            f"- 本次新增模板：**{len(added_records)}** 个（失败/跳过 `{failed_count}` 个，新增巡检源 `{sources_added}` 个）",
            f"- 当前模板库累计：**{len(seen_keys)}** 个模板",
            "",
        ]
        if added_records:
            lines.extend(
                [
                    "| Key | 名称 | 公司 | 默认价格 | 档位数 |",
                    "| :--- | :--- | :--- | :--- | :--- |",
                ]
            )
            for r in added_records:
                lines.append(
                    f"| `{r['key']}` | {r['name']} | `{r['company']}` | {r['price']} | {r['plans_count']} |"
                )
        Path(args.report).write_text("\n".join(lines) + "\n", encoding="utf-8")

    if len(pending) > 0 and len(added_records) == 0 and failed_count > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
