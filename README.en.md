# iSubscribe Presets

[简体中文](README.md) | English

The official public subscription template catalog for [iSubscribe](https://github.com/chen3286822/iSubscribe). Organized as per-company YAML files with automated GitHub Actions validation and pricing checks, ready for one-click remote subscription inside the app.

---

## 1. Client Subscription URLs

In the **iSubscribe** app, go to **Settings → Preset Catalog & Sources → Subscribe Remote URL** and paste any of the following URLs:

- **jsDelivr CDN (Recommended for China / Global CDN)**:
  `https://cdn.jsdelivr.net/gh/chen3286822/iSubscribe-Presets@main/dist/presets.yaml`
- **GitHub Raw**:
  `https://raw.githubusercontent.com/chen3286822/iSubscribe-Presets/main/dist/presets.yaml`
- **Multi-File Index (loads `companies/*.yaml` on demand)**:
  `https://cdn.jsdelivr.net/gh/chen3286822/iSubscribe-Presets@main/index.yaml`

---

## 2. Directory Structure

```text
iSubscribe-Presets/
├── catalog/            # China Top 200 & Global Top 500 seed lists (resumable expansion)
│   ├── china_top_200.txt
│   └── global_top_500.txt
├── companies/          # Source YAML files: one file per company (human edits / PRs / bot updates)
├── dist/               # Auto-compiled distribution bundles (fast single-file fetch for clients)
│   ├── presets.yaml    # Full v2 YAML bundle
│   ├── presets.json    # Full v2 JSON bundle
│   └── manifest.json   # Version metadata & SHA256 digest
├── index.yaml          # Multi-file index (`includes:` referencing all `companies/*.yaml`)
├── sources.yaml        # Official pricing pages & App Store IAP inspection manifest
├── LICENSE             # MIT License
└── scripts/
    ├── build_registry.py  # Validates all YAML files and compiles index.yaml & dist/
    ├── check_updates.py   # Fetches official pricing / App Store pages & compares via LLM
    ├── batch_discover.py  # Batch-discovers and expands new services toward Top 500
    └── seed_from_app.py   # Optional: seeds initial entries from app/assets/data/presets.json
```

---

## 3. GitHub Actions Automation (2-Step Setup)

This repository includes three built-in workflows:
1. `.github/workflows/presets-ci.yml`: Validates `companies/*.yaml` on every PR; automatically rebuilds and commits `index.yaml` and `dist/` after merging to `main`.
2. `.github/workflows/presets-auto-update.yml`: Weekly scheduled pricing check on `sources.yaml` (Mondays 10:00 CST; leaving `keys` empty on manual dispatch runs a full check).
3. `.github/workflows/presets-expand.yml`: **One-click expansion** toward China Top 200 & Global Top 500 (resumable, skips existing entries, opens automated PRs).

How to enable:
1. Under **Settings → Secrets and variables → Actions → New repository secret**, add:
   - `LLM_API_KEY` (required): DeepSeek / OpenAI / OpenAI-compatible API key
   - `LLM_BASE_URL` (optional, defaults to `https://api.deepseek.com/v1`)
   - `LLM_MODEL` (optional, defaults to `deepseek-chat`)
2. Under **Settings → Actions → General → Workflow permissions**, select **Read and write permissions** and check **Allow GitHub Actions to create and approve pull requests**.

---

## 4. Local Maintenance & Catalog Expansion

```bash
pip install -r requirements.txt

# Validate and compile index.yaml & dist/
python scripts/build_registry.py

# Validate companies/*.yaml schema only
python scripts/build_registry.py --validate-only

# Dry-run pricing check for specific keys (no file modifications)
set LLM_API_KEY=your_api_key
python scripts/check_updates.py --keys chatgpt,claude --dry-run

# Batch-discover new services
python scripts/batch_discover.py --services "Figma,Linear,Vercel,Raycast,115,Xunlei"
python scripts/build_registry.py
```

Contributions are welcome! Edit or add `companies/<company>.yaml` and open a Pull Request—once validated and merged into `main`, `dist/` bundles update automatically.

---

## 5. License & Disclaimers

- **License**: This preset catalog is released under the **[MIT License](LICENSE)**.
- **Trademarks & Non-Affiliation Disclaimer**: All company names, product names, logos, icon URLs, and trademarks referenced in this catalog belong to their respective owners. This repository is a community-maintained data index and is not affiliated with, endorsed by, or sponsored by any listed vendor.
- **Pricing Disclaimer**: Listed prices, currencies, billing cycles, and plans are compiled by contributors and automated checks **for reference only**. Actual pricing varies by region, promotions, and vendor updates—always verify against official vendor pricing pages and your actual invoices.
