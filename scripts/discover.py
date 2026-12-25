#!/usr/bin/env python3
"""Discover newly trending open-source TTS models from Hugging Face & GitHub,
extract structured entries via an OpenAI-compatible LLM API, verify URLs,
and safely append validated entries into data/models.json.

Uses Python 3 standard library only (zero third-party dependencies).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data" / "models.json"
IGNORED_PATH = ROOT / "data" / "ignored.json"
CACHE_PATH = ROOT / ".cache" / "checked_candidates.json"

BEIJING_TZ = dt.timezone(dt.timedelta(hours=8))
USER_AGENT = "newttsboard-discover/1.0 (+https://github.com/emptywall/newttsboard)"

HF_SKIP_ORGS = {
    "mlx-community",
    "onnx-community",
    "bartowski",
    "mradermacher",
    "unsloth",
}
HF_SKIP_SUFFIXES = (
    "-gguf",
    "-onnx",
    "-mlx",
    "-4bit",
    "-8bit",
    "-fp8",
    "-fp16",
    "-bf16",
    "-int8",
    "-q4",
    "-q8",
    "-awq",
    "-gptq",
    "_gguf",
    "_onnx",
)
GH_SKIP_NAME_KEYWORDS = (
    "awesome-",
    "-awesome",
    "webui",
    "web-ui",
    "-gui",
    "gui-",
    "studio",
    "comfyui",
    "-mcp",
    "mcp-",
    "plugin",
    "extension",
    "client",
    "cboard",
)

VALID_BADGE_STYLES = {"green", "amber", "red", "blue", "slate"}
VALID_LINK_ROLES = {"repo", "doc", "extra"}
REQUIRED_FLAGS = (
    "zh",
    "zeroshot",
    "finetune",
    "cpuconc",
    "gpuconc",
    "streaming",
    "commercial",
    "isnew",
    "updated",
)
REQUIRED_MODEL_FIELDS = (
    "name",
    "display_name",
    "org",
    "category",
    "category_tag",
    "license_rank",
    "flags",
    "architecture",
    "language",
    "cloning",
    "concurrency",
    "license",
    "notes",
    "links",
)

CACHE_TTL_DAYS = 30
ISNEW_EXPIRE_DAYS = 14


def today_bj() -> dt.date:
    return dt.datetime.now(BEIJING_TZ).date()


def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


def normalize_repo_url(url: str) -> tuple[str | None, str | None]:
    """Return ('gh', 'owner/repo') or ('hf', 'org/model') or (None, None)."""
    if not url or not url.startswith("https://"):
        return None, None
    parsed = urllib.parse.urlparse(url)
    host = parsed.netloc.lower()
    parts = [p for p in parsed.path.split("/") if p]
    if host == "github.com" and len(parts) >= 2:
        owner = parts[0].lower()
        repo = parts[1].lower()
        if repo.endswith(".git"):
            repo = repo[:-4]
        return "gh", f"{owner}/{repo}"
    if host == "huggingface.co" and len(parts) >= 2:
        first = parts[0].lower()
        if first in ("spaces", "datasets", "collections", "docs"):
            return None, None
        return "hf", f"{first}/{parts[1].lower()}"
    return None, None


def strip_url_fragment(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), parsed.params, parsed.query, ""))


def build_chat_endpoint(base_url: str) -> str:
    base = (base_url or "https://api.openai.com/v1").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def is_skipped_hf_id(model_id: str) -> bool:
    if "/" not in model_id:
        return True
    org, name = model_id.split("/", 1)
    if org.lower() in HF_SKIP_ORGS:
        return True
    low = name.lower()
    if any(low.endswith(suf) for suf in HF_SKIP_SUFFIXES):
        return True
    return False


def is_skipped_gh_repo(full_name: str) -> bool:
    if "/" not in full_name:
        return True
    _, repo = full_name.split("/", 1)
    low = repo.lower()
    return any(kw in low for kw in GH_SKIP_NAME_KEYWORDS)


def extract_urls_from_text(text: str, extra_urls: list[str] | None = None, limit: int = 30) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def add(raw: str) -> None:
        cleaned = raw.rstrip(".,;:!?)\"'`]>")
        if not cleaned.startswith("https://"):
            return
        parsed = urllib.parse.urlparse(cleaned)
        if parsed.netloc.lower() not in ("github.com", "huggingface.co"):
            return
        if any(seg in parsed.path.lower() for seg in ("/issues", "/pull", "/blob/", "/raw/", "/resolve/", "/actions", "/releases/tag", "/assets/")):
            return
        norm = strip_url_fragment(cleaned)
        if norm.lower() not in seen:
            seen.add(norm.lower())
            found.append(norm)

    for u in extra_urls or []:
        add(u)
    for m in re.findall(r"https://(?:github\.com|huggingface\.co)/[^\s\"'<>()\[\]]+", text or ""):
        add(m)
        if len(found) >= limit:
            break
    return found[:limit]


def http_get_text(url: str, headers: dict[str, str] | None = None, timeout: int = 20) -> str:
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def http_get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 20):
    hdrs = {"Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    return json.loads(http_get_text(url, headers=hdrs, timeout=timeout))


def probe_url(url: str, timeout: int = 12) -> tuple[bool, int | str]:
    """Verify URL returns HTTP 200-399 via HEAD, falling back to ranged GET."""
    if not url.startswith("https://"):
        return False, "non-https"
    for method in ("HEAD", "GET"):
        hdrs = {"User-Agent": USER_AGENT}
        if method == "GET":
            hdrs["Range"] = "bytes=0-0"
        req = urllib.request.Request(url, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", resp.getcode())
                if 200 <= status < 400:
                    return True, status
                return False, status
        except urllib.error.HTTPError as exc:
            if method == "HEAD" and exc.code in (400, 403, 405, 501):
                continue
            return False, exc.code
        except Exception as exc:
            if method == "HEAD":
                continue
            return False, str(exc)
    return False, "unreachable"


def load_cache() -> dict[str, dict]:
    if not CACHE_PATH.exists():
        return {}
    try:
        raw = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_cache(cache: dict[str, dict]) -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Prune expired entries
    today = today_bj()
    cleaned: dict[str, dict] = {}
    for k, v in cache.items():
        try:
            checked_date = dt.date.fromisoformat(v.get("checked_at", ""))
            if (today - checked_date).days <= CACHE_TTL_DAYS:
                cleaned[k] = v
        except Exception:
            continue
    CACHE_PATH.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_existing_sets(data: dict, ignored: dict, cache: dict[str, dict]) -> tuple[set[str], set[str], set[str], set[str]]:
    names: set[str] = set()
    gh_repos: set[str] = {r.strip().lower() for r in ignored.get("github_repos", []) if isinstance(r, str)}
    hf_ids: set[str] = {m.strip().lower() for m in ignored.get("huggingface_ids", []) if isinstance(m, str)}
    cached_keys: set[str] = set()

    today = today_bj()
    for key, meta in cache.items():
        try:
            d = dt.date.fromisoformat(meta.get("checked_at", ""))
            if (today - d).days <= CACHE_TTL_DAYS:
                cached_keys.add(key.lower())
        except Exception:
            continue

    for m in data.get("models", []):
        names.add(normalize_name(m.get("name", "")))
        names.add(normalize_name(m.get("display_name", "")))
        for lk in m.get("links", []):
            kind, ident = normalize_repo_url(lk.get("url", ""))
            if kind == "gh" and ident:
                gh_repos.add(ident)
            elif kind == "hf" and ident:
                hf_ids.add(ident)

    return names, gh_repos, hf_ids, cached_keys


def fetch_hf_candidates(min_likes: int) -> list[dict]:
    hf_token = os.environ.get("HF_TOKEN", "").strip()
    headers = {"Authorization": f"Bearer {hf_token}"} if hf_token else {}
    urls = [
        "https://huggingface.co/api/models?pipeline_tag=text-to-speech&sort=trendingScore&direction=-1&limit=35",
        "https://huggingface.co/api/models?pipeline_tag=text-to-speech&sort=likes&direction=-1&limit=30",
    ]
    seen: dict[str, dict] = {}
    for url in urls:
        try:
            items = http_get_json(url, headers=headers)
        except Exception as exc:
            print(f"[WARN] HF fetch failed ({url}): {exc}", file=sys.stderr)
            continue
        if not isinstance(items, list):
            continue
        for item in items:
            mid = item.get("id") or ""
            likes = int(item.get("likes") or 0)
            if not mid or likes < min_likes or is_skipped_hf_id(mid):
                continue
            trending = float(item.get("trendingScore") or 0)
            prev = seen.get(mid.lower())
            if prev is None or trending > prev["score"]:
                seen[mid.lower()] = {
                    "source": "hf",
                    "key": f"hf:{mid.lower()}",
                    "id": mid,
                    "url": f"https://huggingface.co/{mid}",
                    "likes": likes,
                    "downloads": int(item.get("downloads") or 0),
                    "trending": trending,
                    "description": "",
                    "score": trending * 5.0 + likes,
                }
    return list(seen.values())


def fetch_gh_candidates(min_stars: int) -> list[dict]:
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    headers = {"Accept": "application/vnd.github+json"}
    if gh_token:
        headers["Authorization"] = f"Bearer {gh_token}"

    today = today_bj()
    pushed_since = (today - dt.timedelta(days=60)).isoformat()
    created_since = (today - dt.timedelta(days=180)).isoformat()

    q1 = urllib.parse.quote(f"topic:text-to-speech stars:>={min_stars} fork:false archived:false pushed:>={pushed_since}")
    q2 = urllib.parse.quote(f'("text-to-speech" OR "tts") in:name,description stars:>={max(min_stars, 500)} fork:false archived:false created:>={created_since}')
    urls = [
        f"https://api.github.com/search/repositories?q={q1}&sort=stars&order=desc&per_page=25",
        f"https://api.github.com/search/repositories?q={q2}&sort=stars&order=desc&per_page=25",
    ]
    seen: dict[str, dict] = {}
    for url in urls:
        try:
            payload = http_get_json(url, headers=headers)
        except Exception as exc:
            print(f"[WARN] GitHub fetch failed ({url}): {exc}", file=sys.stderr)
            continue
        for repo in payload.get("items") or []:
            full_name = repo.get("full_name") or ""
            stars = int(repo.get("stargazers_count") or 0)
            if not full_name or stars < min_stars or is_skipped_gh_repo(full_name):
                continue
            if repo.get("fork") or repo.get("archived"):
                continue
            seen[full_name.lower()] = {
                "source": "gh",
                "key": f"gh:{full_name.lower()}",
                "id": full_name,
                "url": f"https://github.com/{full_name}",
                "stars": stars,
                "default_branch": repo.get("default_branch") or "main",
                "license_spdx": (repo.get("license") or {}).get("spdx_id") or "",
                "description": (repo.get("description") or "").strip(),
                "score": float(stars) / 10.0,
            }
    return list(seen.values())


def fetch_candidate_readme(cand: dict) -> str:
    if cand["source"] == "gh":
        full_name = cand["id"]
        branch = cand.get("default_branch") or "main"
        raw_url = f"https://raw.githubusercontent.com/{full_name}/{branch}/README.md"
        try:
            return http_get_text(raw_url)[:12000]
        except Exception:
            gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
            headers = {"Accept": "application/vnd.github.raw+json"}
            if gh_token:
                headers["Authorization"] = f"Bearer {gh_token}"
            try:
                return http_get_text(f"https://api.github.com/repos/{full_name}/readme", headers=headers)[:12000]
            except Exception as exc:
                print(f"[WARN] Failed to fetch README for {full_name}: {exc}", file=sys.stderr)
                return ""
    else:
        mid = cand["id"]
        hf_token = os.environ.get("HF_TOKEN", "").strip()
        headers = {"Authorization": f"Bearer {hf_token}"} if hf_token else {}
        try:
            return http_get_text(f"https://huggingface.co/{mid}/raw/main/README.md", headers=headers)[:12000]
        except Exception as exc:
            print(f"[WARN] Failed to fetch HF README for {mid}: {exc}", file=sys.stderr)
            return ""


def parse_llm_json(content: str) -> dict:
    text = (content or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise ValueError("LLM response JSON must be an object")
    return obj


def call_llm(prompt: str, api_key: str, base_url: str, model: str) -> dict:
    endpoint = build_chat_endpoint(base_url)
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "User-Agent": USER_AGENT,
    }
    system_msg = (
        "你是开源语音合成（TTS）技术选型编辑。请严格基于提供的仓库 README / Model Card 事实进行判断，"
        "严禁编造参数、性能数据、许可协议或 URL。只输出合法 JSON 对象。"
    )

    for use_json_mode in (True, False):
        body: dict = {
            "model": model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": system_msg},
                {"role": "user", "content": prompt},
            ],
        }
        if use_json_mode:
            body["response_format"] = {"type": "json_object"}
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
            return parse_llm_json(content)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
            if use_json_mode and exc.code in (400, 422):
                print(f"[INFO] LLM endpoint rejected response_format=json_object ({exc.code}); retrying plain JSON mode.")
                continue
            raise RuntimeError(f"LLM API error {exc.code}: {err_body}") from exc
    raise RuntimeError("LLM call failed")


def build_llm_prompt(cand: dict, readme: str, allowed_urls: list[str], data: dict) -> str:
    existing_names = ", ".join(m["name"] for m in data["models"])
    categories_desc = "\n".join(f'- "{c["id"]}": {c["label"]}' for c in data["categories"])
    meta_info = {
        "source": cand["source"],
        "id": cand["id"],
        "url": cand["url"],
        "description": cand.get("description", ""),
        "likes_or_stars": cand.get("likes") or cand.get("stars") or 0,
        "license_spdx": cand.get("license_spdx", ""),
    }
    schema_example = """{
  "accept": true,
  "reason": "简要中文说明为何收录或拒绝",
  "model": {
    "name": "唯一简短英文/通用名",
    "display_name": "页面展示名称（不含 NEW 徽章）",
    "org": "出品方",
    "category": "foundation | lightweight | toolkit | expressive",
    "category_tag": "简短分类标签（如：语音大模型 / 零样本）",
    "license_rank": 1,
    "flags": {
      "zh": true,
      "zeroshot": true,
      "finetune": false,
      "cpuconc": false,
      "gpuconc": true,
      "streaming": true,
      "commercial": true,
      "isnew": true,
      "updated": false
    },
    "architecture": {"detail": "架构说明", "hint": "参数量级说明（无则空字符串）"},
    "language": {"badges": [{"style": "green", "text": "中文优秀"}], "detail": "语种详情", "hint": ""},
    "cloning": {"badges": [{"style": "blue", "text": "零样本克隆"}], "detail": "克隆/微调详情", "hint": ""},
    "concurrency": {"badges": [{"style": "green", "text": "低延迟流式"}, {"style": "blue", "text": "GPU 高并发"}], "detail": "并发/硬件详情", "hint": ""},
    "license": {"badges": [{"style": "green", "text": "Apache 2.0"}], "detail": "", "hint": "商用友好"},
    "notes": "一句话总结亮点、局限与适用场景",
    "links": [
      {"role": "repo", "label": "GitHub 开源仓库", "url": "必须来自 allowed_urls"},
      {"role": "doc", "label": "HF 模型卡 & 说明", "url": "必须来自 allowed_urls"}
    ]
  }
}"""
    return f"""请审核以下候选项目，判断它是否是一个**全新的、值得收录进开源 TTS 模型全景对比板**的独立 TTS 模型或推理框架。

### 拒绝条件（满足任一则返回 {{"accept": false, "reason": "..."}}）
1. 已有模型的重复条目、量化版、微调小权重、社区搬运版或衍生封装（当前已收录：{existing_names}）。
2. 纯 WebUI / GUI / 套壳客户端 / 提示词合集 / 非 TTS 模型（如纯 ASR、纯声码器、通用 LLM 训练框架、无障碍 AAC 工具等）。
3. README 信息严重不足，无法确认基本架构、许可协议或缺乏真实开源/文档链接。

### 分类可选值
{categories_desc}

### 字段规范
- `license_rank`: `1`=Apache 2.0 / MIT / CC BY 4.0 等商用宽松；`2`=自定义权重协议/OpenRAIL/企业许可需核查；`3`=CC BY-NC 非商用或 GPL-3.0 强传染性。
- `flags.commercial`: 仅当代码与权重均明确允许商用（含合理条件商用如 OpenRAIL/NVIDIA Open）时为 `true`；非商用或未知时为 `false`。
- `flags.cpuconc`: 明确支持纯 CPU/端侧高并发实时推理才为 `true`。
- `flags.gpuconc`: 明确支持单卡 GPU 高吞吐（如非自回归/轻量模型，或明确支持 vLLM/SGLang/Triton/TensorRT 动态批处理加速）才为 `true`。
- 徽章 `style` 仅限：`"green"`, `"amber"`, `"red"`, `"blue"`, `"slate"`。
- `links` 必须至少包含 1 个 `"role": "repo"` 和 1 个 `"role": "doc"`，且**每个 URL 必须原样取自下方 allowed_urls 列表**，严禁编造或修改 URL。若列表中没有 GitHub 仓库也没有第二个文档页，请返回 `accept: false`。
- 所有文字描述使用简洁严谨的中文。

### 输出 JSON 格式
{schema_example}

### 候选元信息
{json.dumps(meta_info, ensure_ascii=False, indent=2)}

### allowed_urls（只能从中选择）
{json.dumps(allowed_urls, ensure_ascii=False, indent=2)}

### README / Model Card 节选
{readme[:12000]}
"""


def validate_model_entry(
    model: dict,
    valid_cats: set[str],
    allowed_urls: set[str],
    existing_names: set[str],
    existing_gh: set[str],
    existing_hf: set[str],
    probe_links: bool = True,
) -> tuple[bool, str, dict | None]:
    if not isinstance(model, dict):
        return False, "model is not an object", None
    for f in REQUIRED_MODEL_FIELDS:
        if f not in model:
            return False, f"missing field: {f}", None

    name = str(model["name"]).strip()
    if not name or normalize_name(name) in existing_names:
        return False, f"duplicate or empty name: {name}", None
    if normalize_name(str(model["display_name"])) in existing_names:
        return False, f"duplicate display_name: {model['display_name']}", None

    if model["category"] not in valid_cats:
        return False, f"invalid category: {model['category']}", None
    if model["license_rank"] not in (1, 2, 3):
        return False, f"invalid license_rank: {model['license_rank']}", None

    fl = model["flags"]
    if not isinstance(fl, dict):
        return False, "flags is not an object", None
    for fk in REQUIRED_FLAGS:
        if not isinstance(fl.get(fk), bool):
            return False, f"flag {fk} must be bool", None

    # Validate badge sections
    for sec_name in ("language", "cloning", "concurrency", "license"):
        sec = model[sec_name]
        if not isinstance(sec, dict) or not isinstance(sec.get("badges"), list):
            return False, f"invalid section: {sec_name}", None
        for b in sec["badges"]:
            if not isinstance(b, dict) or b.get("style") not in VALID_BADGE_STYLES or not str(b.get("text", "")).strip():
                return False, f"invalid badge in {sec_name}: {b}", None
        sec.setdefault("detail", "")
        sec.setdefault("hint", "")

    arch = model["architecture"]
    if not isinstance(arch, dict) or not str(arch.get("detail", "")).strip():
        return False, "invalid architecture.detail", None
    arch.setdefault("hint", "")

    # Validate & probe links
    allowed_lower = {u.lower() for u in allowed_urls}
    raw_links = model.get("links")
    if not isinstance(raw_links, list) or len(raw_links) < 2:
        return False, "links must contain at least 2 items", None

    kept_links: list[dict] = []
    seen_urls: set[str] = set()
    for lk in raw_links:
        if not isinstance(lk, dict):
            continue
        role = str(lk.get("role", "")).strip()
        label = str(lk.get("label", "")).strip()
        url = strip_url_fragment(str(lk.get("url", "")).strip())
        if role not in VALID_LINK_ROLES or not label or not url.startswith("https://"):
            continue
        if url.lower() not in allowed_lower:
            if role in ("repo", "doc"):
                return False, f"LLM returned non-whitelisted {role} URL: {url}", None
            continue
        if url.lower() in seen_urls:
            continue
        kind, ident = normalize_repo_url(url)
        if kind == "gh" and ident in existing_gh:
            return False, f"duplicate github repo already in board: {ident}", None
        if kind == "hf" and ident in existing_hf:
            return False, f"duplicate huggingface model already in board: {ident}", None
        if probe_links:
            ok, status = probe_url(url)
            if not ok:
                if role in ("repo", "doc"):
                    return False, f"unreachable {role} URL ({status}): {url}", None
                continue
        seen_urls.add(url.lower())
        kept_links.append({"role": role, "label": label, "url": url})

    roles = {lk["role"] for lk in kept_links}
    if len(kept_links) < 2 or "repo" not in roles or "doc" not in roles:
        return False, f"links missing valid repo/doc after validation: {kept_links}", None

    cleaned = dict(model)
    cleaned["name"] = name
    cleaned["display_name"] = str(model["display_name"]).strip()
    cleaned["org"] = str(model["org"]).strip()
    cleaned["category_tag"] = str(model["category_tag"]).strip()
    cleaned["notes"] = str(model["notes"]).strip()
    cleaned["flags"] = dict(fl)
    cleaned["flags"]["isnew"] = True
    cleaned["flags"]["updated"] = False
    cleaned["links"] = kept_links
    cleaned["added_at"] = today_bj().isoformat()
    return True, "ok", cleaned


def expire_old_new_flags(models: list[dict], today: dt.date | None = None, expire_days: int = ISNEW_EXPIRE_DAYS) -> int:
    """Reset flags.isnew=False for auto-added entries older than expire_days.
    Manual entries without 'added_at' are left untouched.
    """
    ref = today or today_bj()
    expired = 0
    for m in models:
        added_at = m.get("added_at")
        if not added_at or not m.get("flags", {}).get("isnew"):
            continue
        try:
            d = dt.date.fromisoformat(added_at)
        except Exception:
            continue
        if (ref - d).days > expire_days:
            m["flags"]["isnew"] = False
            expired += 1
    return expired


def atomic_write_json(path: Path, payload: dict) -> None:
    content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    backup = path.read_bytes() if path.exists() else None
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tf:
            tf.write(content)
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        if backup is not None:
            path.write_bytes(backup)
        raise


def write_summary(summary_file: str | None, lines: list[str]) -> None:
    if not summary_file:
        return
    p = Path(summary_file)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Discover new open-source TTS models.")
    parser.add_argument("--fetch-only", action="store_true", help="Only fetch/filter candidates without calling LLM.")
    parser.add_argument("--dry-run", action="store_true", help="Run LLM extraction and validation without modifying files.")
    parser.add_argument("--max-candidates", type=int, default=int(os.environ.get("MAX_CANDIDATES", "8")))
    parser.add_argument("--min-hf-likes", type=int, default=int(os.environ.get("MIN_HF_LIKES", "80")))
    parser.add_argument("--min-gh-stars", type=int, default=int(os.environ.get("MIN_GH_STARS", "350")))
    parser.add_argument("--summary-file", type=str, default="")
    args = parser.parse_args()

    api_key = os.environ.get("LLM_API_KEY", "").strip()
    base_url = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").strip()
    model_name = os.environ.get("LLM_MODEL", "gpt-4o-mini").strip()

    if not args.fetch_only and not api_key:
        print(
            "ERROR: LLM_API_KEY environment variable is required.\n"
            "Configure it in GitHub repository Settings -> Secrets and variables -> Actions -> Secrets.",
            file=sys.stderr,
        )
        return 1

    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    ignored = json.loads(IGNORED_PATH.read_text(encoding="utf-8")) if IGNORED_PATH.exists() else {}
    cache = load_cache()
    valid_cats = {c["id"] for c in data["categories"]}

    existing_names, existing_gh, existing_hf, cached_keys = build_existing_sets(data, ignored, cache)

    hf_cands = fetch_hf_candidates(args.min_hf_likes)
    gh_cands = fetch_gh_candidates(args.min_gh_stars)

    merged: list[dict] = []
    seen_keys: set[str] = set()
    for c in hf_cands + gh_cands:
        key = c["key"]
        if key in seen_keys or key in cached_keys:
            continue
        if c["source"] == "gh" and c["id"].lower() in existing_gh:
            continue
        if c["source"] == "hf" and c["id"].lower() in existing_hf:
            continue
        repo_short = c["id"].split("/", 1)[-1]
        if normalize_name(repo_short) in existing_names:
            continue
        seen_keys.add(key)
        merged.append(c)

    merged.sort(key=lambda x: x["score"], reverse=True)
    candidates = merged[: args.max_candidates]

    print(f"Fetched HF={len(hf_cands)}, GH={len(gh_cands)}, after dedup={len(merged)}, selected={len(candidates)}")
    if not candidates:
        print("No new candidates to inspect.")
        write_summary(args.summary_file, ["### 每日 TTS 自动收集结果", "- 未发现新的候选项目。"])
        return 0

    if args.fetch_only:
        for idx, c in enumerate(candidates, 1):
            readme = fetch_candidate_readme(c)
            urls = extract_urls_from_text(readme, [c["url"]])
            print(f"\n[{idx}] ({c['source'].upper()}) {c['id']} | url={c['url']} | score={c['score']:.1f} | readme_chars={len(readme)} | urls={len(urls)}")
            if c.get("description"):
                print(f"    desc: {c['description']}")
            print(f"    sample_urls: {urls[:5]}")
        return 0

    added_models: list[dict] = []
    rejected_logs: list[str] = []
    today_str = today_bj().isoformat()

    for c in candidates:
        print(f"\nInspecting ({c['source'].upper()}) {c['id']} ...")
        readme = fetch_candidate_readme(c)
        if len(readme.strip()) < 80:
            reason = "README 内容过短或无法获取"
            print(f"  -> SKIP: {reason}")
            rejected_logs.append(f"- `{c['id']}`：跳过（{reason}）")
            if not args.dry_run:
                cache[c["key"]] = {"checked_at": today_str, "decision": "skip", "reason": reason}
            continue

        allowed_urls = extract_urls_from_text(readme, [c["url"]], limit=30)
        prompt = build_llm_prompt(c, readme, allowed_urls, data)

        try:
            res = call_llm(prompt, api_key=api_key, base_url=base_url, model=model_name)
        except Exception as exc:
            print(f"  -> ERROR calling LLM: {exc}", file=sys.stderr)
            rejected_logs.append(f"- `{c['id']}`：LLM 调用失败（{exc}）")
            continue

        if not res.get("accept"):
            reason = str(res.get("reason") or "不符合收录条件")
            print(f"  -> REJECT: {reason}")
            rejected_logs.append(f"- `{c['id']}`：未收录（{reason}）")
            if not args.dry_run:
                cache[c["key"]] = {"checked_at": today_str, "decision": "reject", "reason": reason}
            continue

        ok, msg, cleaned = validate_model_entry(
            res.get("model", {}),
            valid_cats=valid_cats,
            allowed_urls=set(allowed_urls),
            existing_names=existing_names,
            existing_gh=existing_gh,
            existing_hf=existing_hf,
            probe_links=True,
        )
        if not ok or cleaned is None:
            print(f"  -> REJECT (validation): {msg}")
            rejected_logs.append(f"- `{c['id']}`：校验未通过（{msg}）")
            if not args.dry_run:
                cache[c["key"]] = {"checked_at": today_str, "decision": "invalid", "reason": msg}
            continue

        # Accept!
        added_models.append(cleaned)
        existing_names.add(normalize_name(cleaned["name"]))
        existing_names.add(normalize_name(cleaned["display_name"]))
        for lk in cleaned["links"]:
            k, ident = normalize_repo_url(lk["url"])
            if k == "gh" and ident:
                existing_gh.add(ident)
            elif k == "hf" and ident:
                existing_hf.add(ident)
        print(f"  -> ACCEPT: {cleaned['display_name']} [{cleaned['category']}] ({res.get('reason', '')})")
        if not args.dry_run:
            cache[c["key"]] = {"checked_at": today_str, "decision": "accept", "reason": str(res.get("reason", ""))}

    expired_count = expire_old_new_flags(data["models"]) if not args.dry_run else 0

    if not args.dry_run:
        save_cache(cache)
        if added_models or expired_count > 0:
            data["models"].extend(added_models)
            data["meta"]["updated_at"] = today_str
            atomic_write_json(DATA_PATH, data)
            print(f"\nUpdated data/models.json: +{len(added_models)} added, {expired_count} expired NEW flags cleared.")
        else:
            print("\nNo changes written to data/models.json.")
    else:
        print(f"\n[DRY-RUN] Would add {len(added_models)} model(s); no files modified.")

    summary_lines = [
        "### 每日 TTS 自动收集结果",
        f"- 候选检查数：{len(candidates)}",
        f"- 新增收录数：{len(added_models)}",
        f"- 运行模式：{'dry-run（未写入）' if args.dry_run else '自动更新'}",
    ]
    if added_models:
        summary_lines.append("\n#### 新增模型")
        for m in added_models:
            summary_lines.append(f"- **{m['display_name']}** (`{m['category']}`) — {m['notes']}")
    if rejected_logs:
        summary_lines.append("\n#### 未收录 / 跳过明细")
        summary_lines.extend(rejected_logs)
    write_summary(args.summary_file, summary_lines)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
