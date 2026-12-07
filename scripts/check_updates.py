#!/usr/bin/env python3
"""Check official pricing / App Store pages and propose preset updates via LLM."""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import yaml

from build_registry import dump_yaml


REGISTRY_DIR = Path(__file__).resolve().parents[1]
COMPANIES_DIR = REGISTRY_DIR / "companies"
SOURCES_YAML = REGISTRY_DIR / "sources.yaml"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "noscript", "svg"}:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript", "svg"} and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            stripped = data.strip()
            if stripped:
                self.parts.append(stripped)


def fetch_url_text(url: str, timeout: int = 20, max_chars: int = 14000) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    parser = _TextExtractor()
    parser.feed(raw)
    text = html.unescape("\n".join(parser.parts))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:max_chars]


def fetch_source_snapshot(source: dict[str, Any]) -> tuple[str, str]:
    """Fetches pricing_url and/or App Store IAP text. Returns (source_url, combined_text)."""
    chunks: list[str] = []
    primary_url = ""

    pricing_url = str(source.get("pricing_url") or "").strip()
    if pricing_url:
        primary_url = pricing_url
        try:
            chunks.append(f"=== Official Pricing Page ({pricing_url}) ===\n{fetch_url_text(pricing_url)}")
        except Exception as exc:
            chunks.append(f"=== Official Pricing Page ({pricing_url}) FAILED: {exc} ===")

    app_store_id = str(source.get("app_store_id") or "").strip()
    if app_store_id:
        country = str(source.get("country") or "cn").strip().lower()
        app_url = f"https://apps.apple.com/{country}/app/id{app_store_id}"
        if not primary_url:
            primary_url = app_url
        try:
            app_text = fetch_url_text(app_url)
            chunks.append(f"=== App Store Page ({app_url}) ===\n{app_text}")
        except Exception as exc:
            chunks.append(f"=== App Store Page ({app_url}) FAILED: {exc} ===")

    return primary_url, "\n\n".join(chunks)


def call_llm(
    *,
    api_key: str,
    base_url: str,
    model: str,
    current_preset: dict[str, Any],
    region_note: str,
    page_text: str,
) -> dict[str, Any]:
    system_prompt = (
        "You are a subscription pricing auditor for iSubscribe. "
        "Compare the current YAML preset against the fetched official page text. "
        "Rules:\n"
        "1. Ignore temporary/first-month promo discounts or seasonal coupons; track standard list prices only.\n"
        "2. Match the currency and region described in region_note.\n"
        "3. If the fetched page failed to load, lacks clear pricing, or matches the current preset, set changed=false.\n"
        "4. Return STRICT JSON only (no markdown fences) with keys:\n"
        '   {"changed": bool, "confidence": float (0..1), "summary": str, '
        '"evidence": str, "updated_preset": object_or_null}\n'
        "5. When changed=true, updated_preset MUST keep the exact same key, company, category, icon, color, and structure, "
        "updating only price/plans/unit/count/currency that truly changed."
    )
    user_prompt = (
        f"region_note: {region_note or 'standard'}\n\n"
        f"Current preset:\n{dump_yaml(current_preset)}\n\n"
        f"Fetched page excerpt:\n{page_text}"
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
    body: dict[str, Any] | None = None
    for attempt in range(2):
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
            break
        except urllib.error.HTTPError as exc:
            err_detail = exc.read().decode("utf-8", errors="replace")[:400]
            if exc.code in {429, 503} and attempt == 0:
                time.sleep(5)
                last_exc = RuntimeError(f"HTTP {exc.code}: {err_detail}")
                continue
            raise RuntimeError(f"HTTP {exc.code}: {err_detail}") from exc
        except (TimeoutError, socket.timeout, urllib.error.URLError) as exc:
            last_exc = exc
            if attempt == 0:
                time.sleep(5)
                continue
            raise

    if body is None:
        raise last_exc or RuntimeError("Empty LLM response")

    content = body["choices"][0]["message"]["content"].strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.DOTALL)
    return json.loads(content)


def load_preset_index() -> dict[str, tuple[Path, dict[str, Any], int]]:
    """Returns mapping key -> (company_file_path, full_doc, preset_index)."""
    index: dict[str, tuple[Path, dict[str, Any], int]] = {}
    for path in sorted(COMPANIES_DIR.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for i, preset in enumerate(doc.get("presets") or []):
            if isinstance(preset, dict) and preset.get("key"):
                index[str(preset["key"])] = (path, doc, i)
    return index


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--keys",
        default="",
        help="Comma-separated preset keys to check (default: all in sources.yaml)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write accepted updates back to companies/*.yaml",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Check and print proposals without writing files",
    )
    parser.add_argument(
        "--report",
        default="",
        help="Optional Markdown file path to write PR diff report",
    )
    parser.add_argument(
        "--min-confidence",
        type=float,
        default=0.85,
        help="Minimum LLM confidence required to apply an update (default: 0.85)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=2.0,
        help="Seconds to sleep between consecutive LLM checks (default: 2.0)",
    )
    args = parser.parse_args()

    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not api_key:
        print("ERROR: LLM_API_KEY environment variable is required.", file=sys.stderr)
        return 1
    base_url = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1").strip()
    model = os.environ.get("LLM_MODEL", "deepseek-chat").strip()

    sources_doc = yaml.safe_load(SOURCES_YAML.read_text(encoding="utf-8")) or {}
    sources: list[dict[str, Any]] = sources_doc.get("sources") or []
    filter_keys = {k.strip() for k in args.keys.split(",") if k.strip()}
    if filter_keys:
        sources = [s for s in sources if s.get("key") in filter_keys]

    preset_index = load_preset_index()
    changes: list[dict[str, Any]] = []
    dirty_files: dict[Path, dict[str, Any]] = {}
    checked_ok = 0
    failed = 0

    for idx_src, src in enumerate(sources):
        key = str(src.get("key", "")).strip()
        if key not in preset_index:
            print(f"WARN: '{key}' in sources.yaml not found in companies/*.yaml, skipping.")
            continue

        path, doc, idx = preset_index[key]
        current_preset = doc["presets"][idx]
        region_note = str(src.get("region_note") or "")
        print(f"Checking {key}...")
        source_url, page_text = fetch_source_snapshot(src)
        print(f"  Fetched {len(page_text)} chars from {source_url or 'N/A'}")
        if not page_text.strip():
            print(f"  Skipped {key}: empty fetch output.")
            continue

        if idx_src > 0 and args.delay > 0:
            time.sleep(args.delay)

        try:
            verdict = call_llm(
                api_key=api_key,
                base_url=base_url,
                model=model,
                current_preset=current_preset,
                region_note=region_note,
                page_text=page_text,
            )
        except Exception as exc:
            print(f"  WARN: LLM check failed for {key}: {exc}")
            failed += 1
            continue

        checked_ok += 1

        changed = bool(verdict.get("changed"))
        confidence = float(verdict.get("confidence", 0.0))
        summary = str(verdict.get("summary", "")).strip()
        evidence = str(verdict.get("evidence", "")).strip()
        updated = verdict.get("updated_preset")

        if changed and confidence >= args.min_confidence and isinstance(updated, dict):
            updated["key"] = current_preset["key"]
            updated["company"] = current_preset.get("company", "generic")
            print(f"  UPDATE ({confidence:.2f}): {summary}")
            changes.append(
                {
                    "key": key,
                    "old_price": f"{current_preset.get('price')} {current_preset.get('currency')}/{current_preset.get('unit')}",
                    "new_price": f"{updated.get('price')} {updated.get('currency')}/{updated.get('unit')}",
                    "confidence": confidence,
                    "summary": summary,
                    "evidence": evidence,
                    "source_url": source_url,
                }
            )
            if args.apply and not args.dry_run:
                target_doc = dirty_files.get(path, doc)
                target_doc["presets"][idx] = updated
                dirty_files[path] = target_doc
        else:
            print(f"  No change (changed={changed}, confidence={confidence:.2f}).")

    if args.apply and not args.dry_run:
        for path, doc in dirty_files.items():
            path.write_text(dump_yaml(doc), encoding="utf-8")
        print(f"Applied updates to {len(dirty_files)} company YAML file(s).")

    if args.report:
        lines = [
            "## 自动巡检订阅价格变更报告",
            "",
            f"- 巡检模板数：`{len(sources)}`",
            f"- 检出变更数：`{len(changes)}`（置信度阈值 `>= {args.min_confidence}`）",
            "",
        ]
        if changes:
            lines.extend(
                [
                    "| Key | 原默认价 | 新默认价 | 置信度 | 变更说明 | 来源 |",
                    "| :--- | :--- | :--- | :--- | :--- | :--- |",
                ]
            )
            for c in changes:
                lines.append(
                    f"| `{c['key']}` | {c['old_price']} | {c['new_price']} | "
                    f"{c['confidence']:.2f} | {c['summary']} | {c['source_url']} |"
                )
        else:
            lines.append("本次巡检未发现高置信度的常规价格或档位变化。")
        Path(args.report).write_text("\n".join(lines) + "\n", encoding="utf-8")

    if checked_ok == 0 and failed > 0:
        print("ERROR: All LLM checks failed.", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
