# 开源 TTS（语音合成）模型全景对比板

整理截至 2026 年主流开源 TTS 模型与推理框架的横向对比看板，当前共收录 **52 个开源项目**（含新一代语音大模型、CPU/GPU 高并发轻量方案、少样本微调工具箱与多角色对话表现力模型），支持关键词检索、分类切换、能力标签多选叠加（含独立的 **CPU 高并发** / **GPU 高并发** 筛选）、排序、以及带 UTF-8 BOM 的 CSV 导出。

- **在线访问（开启 GitHub Pages 后生效）**：`https://emptywall.github.io/newttsboard/`
- **仓库地址**：`https://github.com/emptywall/newttsboard`
- **特性**：生成的 `index.html` 为完全离线自包含单页（无外部 CDN 依赖），内网或本地双击即可打开。

---

## 目录结构

```text
newttsboard/
├── .github/
│   └── workflows/
│       ├── pages.yml           # 推送 main 时自动构建、校验并部署 Pages
│       └── daily-discover.yml  # 每日 22:00 自动发现新模型、校验并上线
├── .gitignore
├── .nojekyll                   # 跳过 Jekyll 处理
├── data/
│   ├── models.json             # 模型结构化数据源（日常只需维护这个文件）
│   └── ignored.json            # 自动发现忽略清单（屏蔽非 TTS/套壳仓库）
├── templates/
│   └── index.template.html     # 页面 HTML/CSS/JS 模板
├── scripts/
│   ├── build.py                # 根据 JSON + 模板生成 index.html（支持 --check）
│   ├── discover.py             # HF/GitHub 定时发现 + LLM 抽取 + 链接探活
│   └── validate.py             # 校验 JSON、ignored.json、HTML、外链及 JS 语法
├── index.html                  # 构建生成的静态发布页
└── README.md
```

---

## 日常更新模型流程

本项目已改为 **数据驱动 + 脚本构建** 模式，不需要再手动编辑几千行 HTML：

1. 编辑 [data/models.json](data/models.json)，新增或修改模型条目（每个模型需包含 `name`、`category`、`flags`、`links` 中至少 `repo` 与 `doc` 两条有效 `https://` 链接）。
2. 在仓库根目录运行构建与校验（仅依赖 Python 3 标准库，可选安装 `node` 用于校验内联 JS 语法）：
   ```bash
   python3 scripts/build.py
   python3 scripts/validate.py
   ```
3. 提交并推送至 `main` 分支：
   ```bash
   git add data/models.json index.html
   git commit -m "feat: add/update TTS model entries"
   git push
   ```

> 也可以运行 `python3 scripts/build.py --check` 检查 `index.html` 是否与 `data/models.json` 保持同步。

---

## 开启 GitHub Pages 发布网页

首次推送后，在 GitHub 仓库页面打开 **Settings → Pages**，任选一种方式启用即可：

- **方式 A（推荐，自动构建校验）**：`Source` 选择 **GitHub Actions**，之后每次推送到 `main`（或手动触发 `workflow_dispatch`）都会自动运行 `.github/workflows/pages.yml` 完成构建、校验与发布。
- **方式 B（最简分支直出）**：`Source` 选择 **Deploy from a branch**，分支选择 `main`，目录选择 `/ (root)`，保存后即可直接发布仓库根目录的 `index.html`。

---

## 每日 22:00 自动收集与发布配置

仓库内置 [daily-discover.yml](.github/workflows/daily-discover.yml) 与 [discover.py](scripts/discover.py)，每天 **UTC 14:17（北京时间 22:17，已错开整点高峰）** 自动执行：
1. 抓取 Hugging Face 与 GitHub 上热度上升的 TTS 新候选，结合 `data/models.json`、`data/ignored.json` 与 30 天缓存去重去噪；
2. 拉取真实 README / Model Card 并提取真实 URL 白名单，调用 OpenAI 兼容 LLM API 判断是否收录并生成结构化 JSON；
3. 严格校验字段、去重并逐条 HTTP 探活外链；通过后执行 `build.py` 与 `validate.py`；
4. **全部校验通过后**自动提交推送至 `main` 并直接部署到 GitHub Pages（校验失败绝不提交发布）。

### 1. 配置 Secrets（必需）

打开仓库 **Settings → Secrets and variables → Actions → New repository secret**：

| 名称 | 是否必填 | 说明 |
| :--- | :---: | :--- |
| `LLM_API_KEY` | **必填** | 任意 OpenAI Chat Completions 兼容接口的 API Key |
| `LLM_BASE_URL` | 可选 | 默认 `https://api.openai.com/v1`（也可填在 Variables 中） |
| `LLM_MODEL` | 可选 | 默认 `gpt-4o-mini`（也可填在 Variables 中） |
| `HF_TOKEN` | 可选 | 提升 Hugging Face API 请求限额 |

常见厂商配置参考：
- **DeepSeek**：`LLM_BASE_URL=https://api.deepseek.com/v1`，`LLM_MODEL=deepseek-chat`
- **阿里云百炼（通义千问）**：`LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1`，`LLM_MODEL=qwen-plus`
- **硅基流动（SiliconFlow）**：`LLM_BASE_URL=https://api.siliconflow.cn/v1`，`LLM_MODEL=Qwen/Qwen2.5-72B-Instruct`
- **OpenRouter**：`LLM_BASE_URL=https://openrouter.ai/api/v1`，`LLM_MODEL=openai/gpt-4o-mini`
- **OpenAI**：只需配 `LLM_API_KEY`（其余留空使用默认值）

### 2. 检查 Actions 写入权限

确认仓库 **Settings → Actions → General → Workflow permissions** 已允许 **Read and write permissions**（工作流本身已声明 `contents: write` / `pages: write` / `id-token: write`）。

### 3. 手动试跑验证（推荐）

打开 **Actions → Daily Discover & Publish TTS Models → Run workflow**，先勾选 **`dry_run`** 试跑一次，在任务 Summary 里确认抓取与 LLM 审核输出符合预期；之后无需干预，每天北京时间 22:00 会自动运行并上线新模型。

> 本地也可零费用测试候选抓取：`python3 scripts/discover.py --fetch-only --max-candidates 5`。

### 4. 忽略不想收录的仓库

将确认不收录的 GitHub `owner/repo` 或 Hugging Face `org/model` 填入 [data/ignored.json](data/ignored.json)，自动发现脚本会永久跳过。

---

## 合规提示

开源 TTS 选型请务必区分**推理代码协议**与**模型权重协议**（详见页面底部合规避坑提示条）。例如 ChatTTS / Llasa / Echo-TTS / OuteTTS 1B / Gradium Phonon 40M 多语种版均存在非商用权重限制，Fish Speech 与 OmniVoice 等需核查对应权重版本的授权条款。
