# iSubscribe Presets

简体中文 | [English](README.en.md)

[iSubscribe](https://github.com/chen3286822/iSubscribe) 的官方独立公开订阅模板库，采用按公司拆分的 YAML 结构与 GitHub Actions 自动化巡检管线，支持客户端直接在线订阅更新。

---

## 一、客户端订阅地址（直接复制到 iSubscribe App）

在 iSubscribe App 中进入 **「设置」→「预设模板库与订阅源」→「订阅远程地址」**，填入以下任一地址：

- **国内加速推荐（jsDelivr CDN）**：
  `https://cdn.jsdelivr.net/gh/chen3286822/iSubscribe-Presets@main/dist/presets.yaml`
- **GitHub Raw 直连**：
  `https://raw.githubusercontent.com/chen3286822/iSubscribe-Presets/main/dist/presets.yaml`
- **多文件索引版（按需拉取 `companies/*.yaml`）**：
  `https://cdn.jsdelivr.net/gh/chen3286822/iSubscribe-Presets@main/index.yaml`

---

## 二、目录结构

```text
iSubscribe-Presets/
├── catalog/            # 国内 Top 200 & 国际 Top 500 种子清单（支持断点续跑）
│   ├── china_top_200.txt
│   └── global_top_500.txt
├── companies/          # 源文件：每个公司一个 YAML（人工维护 / 社区 PR / 机器人更新这里）
├── dist/               # 自动编译产物（供客户端单文件高速拉取）
│   ├── presets.yaml    # 完整 v2 YAML
│   ├── presets.json    # 完整 v2 JSON
│   └── manifest.json   # 版本号与 SHA256 摘要
├── index.yaml          # 多文件索引（includes 引用全部 companies/*.yaml）
├── sources.yaml        # 官方定价页 & App Store 内购巡检清单
└── scripts/
    ├── build_registry.py  # 校验全部 YAML 并编译 index.yaml 与 dist/
    ├── check_updates.py   # 抓取官网/App Store，调用 LLM 对比价格变更并输出报告
    ├── batch_discover.py  # 批量扩充新服务（向 Top 500 扩展）
    └── seed_from_app.py   # 可选：从主仓库 app/assets/data/presets.json 同步初始数据
```

---

## 三、GitHub Actions 自动巡检配置（2 步开启）

本仓库已内置三条工作流：
1. `.github/workflows/presets-ci.yml`：PR 时自动校验 `companies/*.yaml` 格式；合入 `main` 后自动重新编译 `index.yaml` 与 `dist/` 并提交。
2. `.github/workflows/presets-auto-update.yml`：每周一北京时间 10:00 自动巡检 `sources.yaml`（手动触发时 `keys` 留空即为全量巡检）。
3. `.github/workflows/presets-expand.yml`：**一键扩充国内 Top 200 与国际 Top 500**（支持断点续跑、自动跳过已收录服务、自动生成 PR）。

开启方式：
1. 在 GitHub 仓库 **Settings → Secrets and variables → Actions → New repository secret** 添加：
   - `LLM_API_KEY`（必填）：DeepSeek / OpenAI / 兼容接口密钥
   - `LLM_BASE_URL`（可选，默认 `https://api.deepseek.com/v1`）
   - `LLM_MODEL`（可选，默认 `deepseek-chat`）
2. 在 **Settings → Actions → General → Workflow permissions** 选择 **Read and write permissions**，并勾选 **Allow GitHub Actions to create and approve pull requests**。

---

## 四、本地维护与向 Top 500 扩充

```bash
pip install -r requirements.txt

# 校验并编译 index.yaml 与 dist/
python scripts/build_registry.py

# 仅校验 companies/*.yaml 格式
python scripts/build_registry.py --validate-only

# 试跑单个服务价格巡检（不修改文件）
set LLM_API_KEY=你的密钥
python scripts/check_updates.py --keys chatgpt,claude --dry-run

# 批量扩充新服务（向 Top 500 推进）
python scripts/batch_discover.py --services "Figma,Linear,Vercel,Raycast,115网盘,迅雷会员"
python scripts/build_registry.py
```

欢迎直接修改或新增 `companies/<company>.yaml` 提交 Pull Request，PR 检查通过并合入 `main` 后会自动更新 `dist/` 分发文件。

---

## 五、开源协议与免责声明

- **开源协议**：本模板数据仓库采用 **[MIT License](LICENSE)** 开源。
- **商标与非关联声明**：本仓库收录的所有服务名称、公司名称、图标链接及商标均归其各自所有者所有；本仓库为社区整理的数据索引，与所列任何服务商无官方隶属、赞助或背书关系。
- **价格与档位免责声明**：本仓库中的会员价格、币种、周期与档位由社区贡献与自动化脚本整理维护，**仅供参考**；实际定价可能因地区、促销或官网调整而变化，请以各服务商官网及您的实际扣费账单为准。
