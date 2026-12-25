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
│       └── pages.yml        # GitHub Actions 自动构建、校验并部署 Pages
├── .gitignore
├── .nojekyll                # 跳过 Jekyll 处理
├── data/
│   └── models.json          # 模型结构化数据源（日常只需维护这个文件）
├── templates/
│   └── index.template.html  # 页面 HTML/CSS/JS 模板
├── scripts/
│   ├── build.py             # 根据 JSON + 模板生成 index.html（支持 --check）
│   └── validate.py          # 校验 JSON 字段、HTML 结构、链接、计数及 JS 语法
├── index.html               # 构建生成的静态发布页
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

## 合规提示

开源 TTS 选型请务必区分**推理代码协议**与**模型权重协议**（详见页面底部合规避坑提示条）。例如 ChatTTS / Llasa / Echo-TTS / OuteTTS 1B / Gradium Phonon 40M 多语种版均存在非商用权重限制，Fish Speech 与 OmniVoice 等需核查对应权重版本的授权条款。
