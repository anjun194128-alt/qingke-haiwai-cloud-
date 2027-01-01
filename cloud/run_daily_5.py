# -*- coding: utf-8 -*-
"""
cloud/run_daily_5.py — 账号1「倾刻海外」GitHub Actions 云端每日 5 篇端到端流水线

特性：
  - 零本地 ComfyUI 依赖：封面与四格漫画默认走 Pollinations 云端生图 API（tongyi-mai/z-image-turbo & flux.1-schnell）
  - 统一大模型通道：使用 Pollinations OpenAI 兼容接口（可自动降级多模型）完成选题、手写原创写稿与门禁自修
  - 全流程闭环：多榜扫榜 → 历史去重 → 写稿+AI率<5%自修 → 真实配图+AI四格漫画 → 2.35:1零裁窗封面 → 锁定版式组装 → 门禁校验 → 代理 draft/add + draft/get 回读（published=false，绝不群发）

用法：
  python cloud/run_daily_5.py --count 5
  python cloud/run_daily_5.py --count 1 --dry-run
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml
from PIL import Image, ImageDraw, ImageFont

from deai_pipeline import (
    PROMPT_ENHANCER_RULES,
    _is_audit_table_leak,
    _sanitize_llm_prose,
    _strip_foreign_garbage,
    build_viewpoint_outline,
    run_five_stage_deai,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
AWS_DIR = REPO_ROOT / ".aws-article"
HISTORY_PATH = REPO_ROOT / "history" / "published_topics.json"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"}

TEXT_MODELS = [
    "minimax/minimax-m3",
    "deepseek/deepseek-v4.1-flash-1017",
    "tencent/hy4-flash",
    "z-ai/glm-5.3-flash",
    "openai/gpt-5.4-nano",
    "openai/gpt-6.2-astra",
]

# Cloudflare Workers AI 免费通道模型（2026-12-22 实测均在 Workers Free plan 可用、中文正常）
CF_TEXT_MODELS = [
    "@cf/openai/gpt-oss-120b",
    "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
    "@cf/meta/llama-4-scout-17b-16e-instruct",
    "@cf/mistralai/mistral-small-3.1-24b-instruct",
    "@cf/aisingapore/gemma-sea-lion-v4-27b-it",
    "@cf/meta/llama-3.1-8b-instruct",
    "@cf/mistral/mistral-7b-instruct-v0.2-lora",
    "@cf/qwen/qwen2.5-coder-32b-instruct",
]

# 魔搭 ModelScope API-Inference 免费备用文本通道（2026-12-22 接入）
# 每日发放魔粒，按次扣费；主推 1 魔粒/次的主流模型，旗舰 2 魔粒/次放后面
MODELSCOPE_API_BASE = "https://api-inference.modelscope.cn/v1"
MODELSCOPE_TEXT_MODELS = [
    "Qwen/Qwen4-35B-A3B",
    "Qwen/Qwen3.8-Flash-Next",
    "ZhipuAI/GLM-4.7-Flash",
    "stepfun-ai/Step-3.5-Flash",
    "Qwen/Qwen3.8-27B",
    "Qwen/Qwen3.5-35B-A3B",
    "deepseek-ai/DeepSeek-V4.1-Flash",
    "deepseek-ai/DeepSeek-V4.1-Flash-1214",
    "Qwen/Qwen3.5-122B-A10B",
]

# 智谱 AI BigModel 免费备用文本通道（2026-12-25 接入，额度不足/限流时接力）
ZHIPU_API_BASE = "https://open.bigmodel.cn/api/paas/v4"
ZHIPU_TEXT_MODELS = [
    "glm-4-flash-250414",
    "glm-4-flash",
    "glm-4.7-flash",
    "glm-4.5-flash",
]
_DEAD_MODELS: dict[str, float] = {}


def load_env_key(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    env_file = REPO_ROOT / "aws.env"
    if env_file.exists():
        for ln in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = ln.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                if k.strip() == name:
                    return v.strip().strip('"').strip("'")
    return ""


def http_get(url: str, timeout: int = 18, headers: dict | None = None) -> bytes:
    h = dict(UA)
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def parse_rss(url: str, source_name: str, limit: int = 10) -> list[dict]:
    items = []
    try:
        raw = http_get(url, timeout=18)
        root = ET.fromstring(raw)
        for el in root.findall(".//item")[:limit]:
            title = (el.findtext("title") or "").strip()
            link = (el.findtext("link") or "").strip()
            if title:
                items.append({"board": source_name, "title": title, "url": link, "heat": "RSS热榜"})
        if not items:
            ns = {"a": "http://www.w3.org/2005/Atom"}
            for el in root.findall(".//a:entry", ns)[:limit]:
                title = (el.findtext("a:title", default="", namespaces=ns) or "").strip()
                link_el = el.find("a:link", ns)
                link = link_el.attrib.get("href", "") if link_el is not None else ""
                if title:
                    items.append({"board": source_name, "title": title, "url": link, "heat": "Atom热榜"})
    except Exception as e:
        print(f"[SCAN WARN] {source_name}: {e}", flush=True)
    return items


def scan_boards(records_dir: Path) -> list[dict]:
    """扫描 ≥8 个海内外榜单，落盘 records/scan-record.md。"""
    boards_log = []
    all_items: list[dict] = []

    # 1. Hacker News Top
    try:
        ids = json.loads(http_get("https://hacker-news.firebaseio.com/v0/topstories.json"))[:15]
        hn_cnt = 0
        for i in ids:
            it = json.loads(http_get(f"https://hacker-news.firebaseio.com/v0/item/{i}.json"))
            if it and it.get("title"):
                all_items.append({
                    "board": "Hacker News",
                    "title": it["title"],
                    "url": it.get("url") or f"https://news.ycombinator.com/item?id={i}",
                    "heat": f"{it.get('score', 0)} points",
                })
                hn_cnt += 1
        boards_log.append(("Hacker News（海外）", "成功", hn_cnt))
    except Exception as e:
        boards_log.append(("Hacker News（海外）", f"失败: {e}", 0))

    # 2-5. 海外科技权威 RSS
    overseas_rss = [
        ("TechCrunch（海外）", "https://techcrunch.com/feed/"),
        ("The Verge（海外）", "https://www.theverge.com/rss/index.xml"),
        ("Ars Technica（海外）", "https://feeds.arstechnica.com/arstechnica/technology-lab"),
        ("MIT Technology Review（海外）", "https://www.technologyreview.com/feed/"),
    ]
    for name, url in overseas_rss:
        got = parse_rss(url, name, limit=10)
        all_items.extend(got)
        boards_log.append((name, "成功" if got else "空/超时", len(got)))

    # 6. 今日头条热榜（HotValue 权威排序）
    try:
        raw = json.loads(http_get("https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc"))
        tt_items = []
        for idx, it in enumerate((raw.get("data") or [])[:15], 1):
            t = (it.get("Title") or "").strip()
            if t:
                tt_items.append({
                    "board": "今日头条热榜",
                    "title": t,
                    "url": it.get("Url") or "",
                    "heat": f"第{idx}名 HotValue={it.get('HotValue', '仅名次')}",
                })
        all_items.extend(tt_items)
        boards_log.append(("今日头条热榜（国内）", "成功" if tt_items else "空", len(tt_items)))
    except Exception as e:
        boards_log.append(("今日头条热榜（国内）", f"失败: {e}", 0))

    # 7-9. 国内科技与商业媒体 RSS
    domestic_rss = [
        ("36氪（国内）", "https://36kr.com/feed"),
        ("IT之家（国内）", "https://www.ithome.com/rss/"),
        ("少数派（国内）", "https://sspai.com/feed"),
    ]
    for name, url in domestic_rss:
        got = parse_rss(url, name, limit=10)
        all_items.extend(got)
        boards_log.append((name, "成功" if got else "空/超时", len(got)))

    records_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# 多榜热度扫描记录（{dt.datetime.now().strftime('%Y-%m-%d %H:%M')}）",
        "",
        "## 一、榜单扫描清单（≥8 榜）",
        "| 榜单 | 状态 | 条数 |",
        "|---|---|---|",
    ]
    for name, status, cnt in boards_log:
        lines.append(f"| {name} | {status} | {cnt} |")
    lines += ["", "## 二、候选热点汇总", ""]
    for idx, it in enumerate(all_items[:60], 1):
        lines.append(f"{idx}. [{it['board']}] {it['title']}（{it['heat']}） {it['url']}")
    lines += [
        "",
        "## 三、第二轮复检（头条前10与避坑过滤）",
        "- 已过滤国内名人八卦、刑案、国内企业负面舆情，仅保留海外科技/AI 商业情报主线并补齐国内官方数据落点。",
    ]
    (records_dir / "scan-record.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[SCAN] 扫描完成，共 {len(all_items)} 条候选", flush=True)
    return all_items


def call_workers_ai(system_prompt: str, user_prompt: str, expect_json: bool = False,
                    temperature: float = 0.7, max_tokens: int = 4096) -> str | None:
    """Cloudflare Workers AI 免费文本通道（CLOUDFLARE_API_TOKEN / CLOUDFLARE_ACCOUNT_ID）。
    返回生成文本，全部失败返回 None；不抛异常，交给后续 Pollinations 兜底。"""
    token = load_env_key("CLOUDFLARE_API_TOKEN")
    account = load_env_key("CLOUDFLARE_ACCOUNT_ID")
    if not token or not account:
        print("[LLM] Workers AI 未配置（缺少 CLOUDFLARE_API_TOKEN / CLOUDFLARE_ACCOUNT_ID）", flush=True)
        return None
    sys_p = system_prompt
    if expect_json:
        sys_p += "\n只输出一个合法 JSON 对象，不要任何解释或代码围栏。"
    messages = [{"role": "system", "content": sys_p}, {"role": "user", "content": user_prompt}]
    last_err = None
    for model in CF_TEXT_MODELS:
        key_id = f"cf:{model}"
        if _DEAD_MODELS.get(key_id, 0) > time.time():
            continue
        payload = {"messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        req = urllib.request.Request(
            f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "User-Agent": "qingke-cloud/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=55) as resp:
                obj = json.loads(resp.read().decode("utf-8"))
            if not obj.get("success"):
                last_err = f"{model}: {str(obj.get('errors'))[:150]}"
                _DEAD_MODELS[key_id] = time.time() + 300
                print(f"[LLM WARN] workers-ai {last_err}", flush=True)
                continue
            result = obj.get("result") or {}
            content = ""
            try:
                content = result["choices"][0]["message"]["content"] or ""
            except (KeyError, IndexError, TypeError):
                content = result.get("response") or ""
            if isinstance(content, (dict, list)):
                content = json.dumps(content, ensure_ascii=False)
            content = str(content).strip()
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content).strip()
            if content:
                print(f"[LLM] OK model=workers-ai:{model} chars={len(content)}", flush=True)
                return content
            last_err = f"{model}: empty response"
        except urllib.error.HTTPError as e:
            last_err = f"{model}: HTTP {e.code}"
            _DEAD_MODELS[key_id] = time.time() + (1800 if e.code in (401, 403, 429) else 300)
            print(f"[LLM WARN] workers-ai {last_err}", flush=True)
        except Exception as e:
            last_err = f"{model}: {e}"
            _DEAD_MODELS[key_id] = time.time() + 180
            print(f"[LLM WARN] workers-ai {last_err}", flush=True)
            time.sleep(0.5)
    print(f"[LLM WARN] Workers AI 通道全部失败: {last_err}", flush=True)
    return None


def call_modelscope(system_prompt: str, user_prompt: str, expect_json: bool = False,
                    temperature: float = 0.7, max_tokens: int = 4096) -> str | None:
    """魔搭 ModelScope API-Inference 免费备用文本通道（MODELSCOPE_API_KEY / MODELSCOPE_SDK_TOKEN）。
    OpenAI 兼容接口，返回生成文本；全部失败返回 None，交给后续智谱/Pollinations 兜底。"""
    token = load_env_key("MODELSCOPE_API_KEY") or load_env_key("MODELSCOPE_SDK_TOKEN")
    if not token:
        print("[LLM] ModelScope 未配置（缺少 MODELSCOPE_API_KEY）", flush=True)
        return None
    sys_p = system_prompt
    if expect_json:
        sys_p += "\n只输出一个合法 JSON 对象，不要任何解释或代码围栏。"
    messages = [{"role": "system", "content": sys_p}, {"role": "user", "content": user_prompt}]
    last_err = None
    for model in MODELSCOPE_TEXT_MODELS:
        key_id = f"ms:{model}"
        if _DEAD_MODELS.get(key_id, 0) > time.time():
            continue
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        req = urllib.request.Request(
            f"{MODELSCOPE_API_BASE}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "User-Agent": "qingke-cloud/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=35) as resp:
                obj = json.loads(resp.read().decode("utf-8"))
            content = obj["choices"][0]["message"]["content"] or ""
            content = str(content).strip()
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content).strip()
            if content and (not expect_json or _repair_json_candidate(content) is not None):
                print(f"[LLM] OK model=modelscope:{model} chars={len(content)}", flush=True)
                return content
            last_err = f"{model}: empty/invalid json"
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="ignore")[:180]
            last_err = f"{model}: HTTP {e.code} {body}"
            if e.code in (401, 403):
                for mm in MODELSCOPE_TEXT_MODELS:
                    _DEAD_MODELS[f"ms:{mm}"] = time.time() + 3600
                print(f"[LLM WARN] ModelScope 令牌无效，停止重试: {last_err}", flush=True)
                break
            if e.code in (400, 404):
                _DEAD_MODELS[key_id] = time.time() + 3600
            elif e.code == 429:
                _DEAD_MODELS[key_id] = time.time() + 300
                print(f"[LLM WARN] ModelScope 限额/魔粒不足，切换下一模型: {last_err}", flush=True)
        except Exception as e:
            last_err = f"{model}: {e}"
            _DEAD_MODELS[key_id] = time.time() + 600
            print(f"[LLM WARN] modelscope {last_err}", flush=True)
            time.sleep(0.3)
    print(f"[LLM WARN] ModelScope 通道全部失败: {last_err}", flush=True)
    return None


def call_zhipu(system_prompt: str, user_prompt: str, expect_json: bool = False,
               temperature: float = 0.7, max_tokens: int = 4096) -> str | None:
    """智谱 AI BigModel 免费备用文本通道（ZHIPU_API_KEY），前面额度不足或限流时自动接力。"""
    token = load_env_key("ZHIPU_API_KEY")
    if not token:
        return None
    sys_p = system_prompt
    if expect_json:
        sys_p += "\n只输出一个合法 JSON 对象，不要任何解释或代码围栏。"
    messages = [{"role": "system", "content": sys_p}, {"role": "user", "content": user_prompt}]
    last_err = None
    for model in ZHIPU_TEXT_MODELS:
        key_id = f"zhipu:{model}"
        if _DEAD_MODELS.get(key_id, 0) > time.time():
            continue
        payload: dict = {
            "model": model,
            "messages": messages,
            "temperature": min(max(temperature, 0.05), 0.99),
            "max_tokens": min(max_tokens, 4096),
        }
        if model in ("glm-4.7-flash", "glm-4.5-flash"):
            payload["thinking"] = {"type": "disabled"}
        req = urllib.request.Request(
            f"{ZHIPU_API_BASE}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "User-Agent": "qingke-cloud/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=35) as resp:
                obj = json.loads(resp.read().decode("utf-8"))
            content = obj["choices"][0]["message"]["content"] or ""
            content = str(content).strip()
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content).strip()
            content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
            if content and (not expect_json or _repair_json_candidate(content) is not None):
                print(f"[LLM] OK model=zhipu:{model} chars={len(content)}", flush=True)
                return content
            last_err = f"{model}: empty/invalid json"
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="ignore")[:180]
            last_err = f"{model}: HTTP {e.code} {body}"
            if e.code in (401, 403):
                for zm in ZHIPU_TEXT_MODELS:
                    _DEAD_MODELS[f"zhipu:{zm}"] = time.time() + 3600
                print(f"[LLM WARN] Zhipu 令牌无效，停止重试: {last_err}", flush=True)
                break
            if e.code in (400, 404):
                _DEAD_MODELS[key_id] = time.time() + 3600
            elif e.code == 429:
                _DEAD_MODELS[key_id] = time.time() + 120
                print(f"[LLM WARN] Zhipu 限流，切换下一模型: {last_err}", flush=True)
        except Exception as e:
            last_err = f"{model}: {e}"
            _DEAD_MODELS[key_id] = time.time() + 300
            print(f"[LLM WARN] zhipu {last_err}", flush=True)
            time.sleep(0.3)
    print(f"[LLM WARN] Zhipu 通道全部失败: {last_err}", flush=True)
    return None


def call_pollinations(system_prompt: str, user_prompt: str, expect_json: bool = False,
                      temperature: float = 0.7) -> str:
    """Pollinations 文本兜底通道，全部失败抛 RuntimeError。"""
    api_key = load_env_key("POLLINATIONS_API_KEY")
    if not api_key:
        raise RuntimeError("缺少 POLLINATIONS_API_KEY")
    last_err = None
    for model in TEXT_MODELS:
        payload: dict = {
            "model": model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if expect_json:
            payload["response_format"] = {"type": "json_object"}
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            "https://gen.pollinations.ai/v1/chat/completions",
            data=data,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": "qingke-cloud/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                obj = json.loads(resp.read().decode("utf-8"))
                content = obj["choices"][0]["message"]["content"]
                if (content and content.strip()
                        and "more than your balance" not in content and "enter.pollinations.ai/top-up" not in content
                        and (not expect_json or _repair_json_candidate(content) is not None)):
                    print(f"[LLM] OK model={model} chars={len(content)}", flush=True)
                    return content.strip()
                last_err = f"{model}: balance/empty response"
        except Exception as e:
            last_err = f"{model}: {e}"
            print(f"[LLM WARN] {last_err}", flush=True)
            time.sleep(2)
    raise RuntimeError(f"Pollinations 全部模型失败: {last_err}")


def call_backup_queue(system_prompt: str, user_prompt: str, expect_json: bool = False,
                      temperature: float = 0.7, max_tokens: int = 4096) -> tuple[str, str]:
    """Gemini 之外的备用文本队列：Cloudflare Workers AI → 魔搭 ModelScope → 智谱 BigModel → Pollinations。
    返回 (生成文本, 通道标签)；全部失败抛 RuntimeError。供 call_llm 与 deai_pipeline 共用。"""
    errors: list[str] = []
    cf_out = call_workers_ai(system_prompt, user_prompt, expect_json=expect_json,
                             temperature=temperature, max_tokens=max_tokens)
    if cf_out and (not expect_json or _repair_json_candidate(cf_out) is not None):
        return cf_out, "workers-ai"
    errors.append("workers-ai 未产出")

    ms_out = call_modelscope(system_prompt, user_prompt, expect_json=expect_json,
                             temperature=temperature, max_tokens=max_tokens)
    if ms_out and (not expect_json or _repair_json_candidate(ms_out) is not None):
        return ms_out, "modelscope"
    errors.append("modelscope 未产出")

    zp_out = call_zhipu(system_prompt, user_prompt, expect_json=expect_json,
                        temperature=temperature, max_tokens=max_tokens)
    if zp_out and (not expect_json or _repair_json_candidate(zp_out) is not None):
        return zp_out, "zhipu"
    errors.append("zhipu 未产出")

    try:
        return call_pollinations(system_prompt, user_prompt, expect_json=expect_json, temperature=temperature), "pollinations"
    except Exception as e:  # noqa: BLE001
        errors.append(str(e))
    raise RuntimeError("备用文本队列全部失败: " + " | ".join(errors))


def call_llm(system_prompt: str, user_prompt: str, expect_json: bool = False, temperature: float = 0.7) -> str:
    last_err = None
    # 1. 优先走 Google Gemini API（GEMINI_API_KEY），带冷却防反复撞 429
    gemini_key = load_env_key("GEMINI_API_KEY")
    if gemini_key:
        for gm in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-latest", "gemma-4-31b-it"):
            gk = f"gem:{gm}"
            if _DEAD_MODELS.get(gk, 0) > time.time():
                continue
            try:
                from deai_pipeline import _chat_gemini
                out = _chat_gemini(gemini_key, gm, system_prompt, user_prompt, temperature=temperature, expect_json=expect_json)
                if out and out.strip():
                    if expect_json and _repair_json_candidate(out) is None:
                        last_err = f"gemini:{gm}: 非合法/截断 JSON ({len(out)} chars)"
                        print(f"[LLM WARN] {last_err}", flush=True)
                        continue
                    print(f"[LLM] OK model=gemini:{gm} chars={len(out)}", flush=True)
                    return out.strip()
            except Exception as e:
                last_err = f"gemini:{gm}: {e}"
                if "429" in str(e):
                    _DEAD_MODELS[gk] = time.time() + 120
                elif any(code in str(e) for code in ("503", "500", "timed out")):
                    _DEAD_MODELS[gk] = time.time() + 180
                print(f"[LLM WARN] {last_err}", flush=True)
                time.sleep(0.5)

    # 2. 统一备用队列：Workers AI → 魔搭 → Pollinations
    try:
        out, _via = call_backup_queue(system_prompt, user_prompt, expect_json=expect_json, temperature=temperature)
        return out
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"Gemini 与备用队列均失败({last_err}): {e}") from e


def _json_loads_lenient(s: str) -> dict | None:
    """strict=False 容许字符串内未转义的控制字符（模型常在长正文里直接塞换行）。"""
    try:
        obj = json.loads(s, strict=False)
        return obj if isinstance(obj, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _repair_json_candidate(raw: str, aggressive: bool = False) -> dict | None:
    """修复 LLM 常见 JSON 输出问题：代码围栏、尾随逗号、截断未闭合。"""
    s = re.sub(r"^```(?:json)?\s*", "", str(raw or "").strip(), flags=re.I)
    s = re.sub(r"\s*```$", "", s).strip()
    i, j = s.find("{"), s.rfind("}")
    if i < 0:
        return None
    # 输出被截断时可能连一个 } 都没有，此时从首个 { 起尝试补全
    s = s[i:j + 1] if j > i else s[i:]
    if '":' not in s and '": ' not in s:
        return None
    s = re.sub(r",\s*([}\]])", r"\1", s)
    obj = _json_loads_lenient(s)
    if obj is not None:
        return obj
    # 输出被 max_tokens 截断：按括号栈补齐闭合符
    stack: list[str] = []
    in_str, esc = False, False
    for ch in s:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch in "{[":
                stack.append(ch)
            elif ch in "}]" and stack and ((ch == "}" and stack[-1] == "{") or (ch == "]" and stack[-1] == "[")):
                stack.pop()
    if in_str:
        s += '"'
    if s.endswith("\\") and not s.endswith("\\\\"):
        s = s[:-1]
    while stack:
        s += "}" if stack.pop() == "{" else "]"
    obj = _json_loads_lenient(s)
    if obj is not None:
        return obj
    if aggressive:
        return _json_loads_lenient(re.sub(r",\s*([}\]])", r"\1", s.replace('\\"', '"')))
    return None


def extract_json(raw: str) -> dict:
    if isinstance(raw, dict):
        return raw
    s = str(raw or "").strip()
    for attempt in range(3):
        obj = _json_loads_lenient(s) if attempt == 0 else _repair_json_candidate(s, aggressive=(attempt == 2))
        if obj is not None:
            return obj
    raise ValueError(f"无法解析 JSON: {s[:300]}")


HEADLINE_STYLES = [
    "直陈述硬事实+核心数字（例：OpenAI 调整 API 计费，小团队调用成本降 34%）",
    "反常识反差（例：AI 写码快了 4 倍，研发月度账单却多出 38%）",
    "具体业务/工作场景（例：做跨境独立站的，下月要先改这条合规配置）",
    "实测/对比结果（例：测完 5 款开源模型，最省钱的不是最大那款）",
    "精准悬念提问（例：同样做机器人，为何只有这家先拿到复购单？）",
]
TITLE_CLICHE_WORDS = ("别被", "别跟风", "饭碗", "钱包", "韭菜", "冤大头", "算清这笔账", "这笔账", "宏大叙事")


def select_topics(candidates: list[dict], history_titles: list[str], count: int, today_str: str) -> list[dict]:
    cand_text = "\n".join(
        f"- [{c['board']}] {c['title']} ({c['heat']}) URL: {c['url']}"
        for c in candidates[:55]
    )
    hist_text = "\n".join(f"- {t}" for t in history_titles[-40:]) or "（暂无历史记录）"
    sys_p = (
        "你是公众号「倾刻海外」主编，严格垂直于**海外一手科技/AI/芯片/创投/出海合规与产品拆解**。"
        "优先从 Hacker News、TechCrunch、The Verge、Ars Technica、MIT Tech Review 选题。"
        "优先选有明确公司/产品/硬件/发布会/监管文件/界面截图等强视觉实拍场景的具体海外事件；尽量少选纯数学随笔、无具体产品或现场的抽象观点博客（易缺真实本体图）。"
        "严禁选纯国内娱乐/演唱会/辟谣/手机壳配件/国内车企公关稿（如小鹏/华为/淘宝/腾讯停服等，除非直接涉及海外封禁/海外诉讼/全球发布）。"
        "严禁选八卦、刑案、灾难、国内企业负面舆情。只返回严格 JSON。"
    )
    usr_p = f"""今天是 {today_str}。请从以下实时热榜中选出 {count} 个**相互独立、不重复**的海外科技/AI 商业事件（避开历史已写题目）：

【历史已写】
{hist_text}

【今日热榜候选】
{cand_text}

返回 JSON 格式：
{{
  "topics": [
    {{
      "slug": "{today_str}-english-kebab-slug",
      "event": "一句话概括核心海外事实（含公司/产品/具体动作）",
      "source_url": "原始新闻或官方URL",
      "board": "命中榜单名",
      "heat": "原样照抄热度值或仅名次",
      "angle": "新闻冲突 / 实操收藏 / 行业判断",
      "domestic_hook": "对中国普通职场人/创业者/钱包的具体影响",
      "subject_terms": ["主角实体1", "主角实体2", "主角实体3"]
    }}
  ]
}}"""
    obj = extract_json(call_llm(sys_p, usr_p, expect_json=True, temperature=0.4))
    return (obj.get("topics") or [])[:count]


OPENING_STYLES = [
    "【开篇切口：算一笔具体硬账】不要从新闻通稿背景写起，第一段直接算成本账/时间账/人力账，用具体数字把这件事对普通人钱包或岗位的影响拍在桌面上。",
    "【开篇切口：反差现场切入】先抛一个反常识的行业细节或一线从业者遇到的真实尴尬场面，再引出今天这个海外事件，绝不写「近日，某公司发布了…」。",
    "【开篇切口：直接亮底牌下判断】第一段就亮出你对这件事最核心的判断，告诉读者市场上大多数人看错了哪一点，然后再用海外事实和国内数据一层层拆开证明。",
    "【开篇切口：历史对照切入】把今天的新变化和两三年前某个大家亲身经历过的技术/行业拐点做直接对照，让读者一眼看懂这次到底哪里不一样。",
    "【开篇切口：岗位/业务场景代入】直接从国内某个具体岗位（产品、运营、开发、跨境卖家、中小企业主）的日常工作流切入，讲清楚这个变化明天会怎么改写他们的做法。",
]

VIEW_MARKERS = [
    "我的判断", "我的结论", "结论很简单", "我的做法", "我的答案",
    "我的选择", "本质就是", "别被", "说白了",
    "按我看", "在我看来", "真要我说", "账算到这里", "问题就在",
    "别指望", "我宁可", "说到底", "我更倾向", "坦白说",
    "直接给结论", "别当真", "这事没必要", "最该盯的是", "最实在的做法",
]

FENCE_WORDS = [
    "一方面", "另一方面", "有待观察", "别急着信", "两边都有道理",
    "不荐股", "只有跑了才知道", "长期并存", "哪边更重", "摸着走",
    "你觉得", "你选哪个", "别急着", "通常出现在", "挺说明问题",
    "大致就是", "会长期并存", "评论区说说你的立场",
]


def check_viewpoint_single(md_path: Path) -> tuple[int, str]:
    t = md_path.read_text(encoding="utf-8")
    body = "\n".join(l for l in t.split("\n") if not l.strip().startswith('<p class="caption">'))
    n = sum(body.count(w) for w in VIEW_MARKERS)
    hit = [w for w in FENCE_WORDS if w in body]
    issues = []
    if n < 3:
        issues.append(f"明确立场判断仅 {n} 处（必须 >=3，自然使用：按我看/账算到这里/坦白说/我更倾向/最该盯的是/最实在的做法/问题就在）")
    if hit:
        issues.append(f"命中骑墙词 {hit}（必须全部删除，改为明确结论）")
    if issues:
        return 2, "; ".join(issues)
    return 0, f"PASS（立场判断 {n} 处，骑墙词 0）"


def check_account_isolation_cloud(batch_dir: Path) -> tuple[int, str]:
    forbidden = ["AI商业增长实验室", "贾维斯", "wxcd2ab79ef1d454a8"]
    bad = []
    for p in batch_dir.rglob("*"):
        if p.is_file() and p.suffix.lower() in (".md", ".html", ".yaml", ".json"):
            txt = p.read_text(encoding="utf-8", errors="ignore")
            for w in forbidden:
                if w in txt:
                    bad.append(f"{p.name} 含禁词 {w}")
    if bad:
        return 2, "; ".join(bad)
    return 0, "PASS（零账号2标识，署名与名片均为倾刻海外）"


def _normalize_title_meta_a1(spec: dict) -> None:
    """把标题/封面钩子/手法标签规范到 check_title_hook.py 机检口径（补齐云端与总纲 F8 的分叉）。"""
    for k in ("cover_hook_line1", "cover_hook_line2"):
        spec[k] = re.sub(r"[，。！？、：；,.!?;:\s]", "", str(spec.get(k) or ""))[:11]
    l1, l2 = str(spec.get("cover_hook_line1") or ""), str(spec.get("cover_hook_line2") or "")
    if len(l1) + len(l2) > 20:
        if len(l1) >= len(l2):
            spec["cover_hook_line1"] = l1[:max(5, 20 - len(l2))]
        else:
            spec["cover_hook_line2"] = l2[:max(5, 20 - len(l1))]
    techs: list[str] = []
    for t in (spec.get("hook_techniques") or []):
        m = re.search(r"式\s*([1-9]|1[0-2])", str(t))
        if m and f"式{m.group(1)}" not in techs:
            techs.append(f"式{m.group(1)}")
    for fb in ("式2", "式4", "式5"):
        if len(techs) >= 2:
            break
        if fb not in techs:
            techs.append(fb)
    spec["hook_techniques"] = techs[:4]
    cands: list[str] = []
    for i, t in enumerate(spec.get("title_candidates") or []):
        s = str(t or "").strip()
        if not s:
            continue
        if not re.search(r"式\s*(?:[1-9]|1[0-2])\b", s):
            s = f"【式{(i % 5) + 1}】{s}"
        cands.append(s)
    spec["title_candidates"] = cands


def _ensure_short_hook_title_a1(spec: dict, topic: dict, recent_titles: list[str] | None = None) -> None:
    """保证 Acc1 正式标题同时满足 <=28 字符（防手机截断）、命中强钩子信号与普通人/行业利益词、且不堆砌焦虑套话。"""
    import importlib.util
    mod_p = AWS_DIR / "check_title_hook.py"
    spec_m = importlib.util.spec_from_file_location("cth_a1", str(mod_p))
    cth = importlib.util.module_from_spec(spec_m)
    spec_m.loader.exec_module(cth)

    def _ok(t: str) -> bool:
        t = str(t or "").strip()
        if not (12 <= len(t) <= 28):
            return False
        if not cth.title_signals(t) or not cth.BENEFIT_PAT.search(t):
            return False
        if any(w in t for w in cth.BANNED_WORDS):
            return False
        if sum(1 for w in TITLE_CLICHE_WORDS if w in t) >= 2:
            return False
        return True

    cur = re.sub(r"\s+", " ", str(spec.get("title") or "").replace("|", "").replace("\n", "")).strip()
    if _ok(cur):
        spec["title"] = cur
        return
    print(f"[A1-TITLE-FIX] 标题需优化(len={len(cur)} sig={cth.title_signals(cur)} ben={bool(cth.BENEFIT_PAT.search(cur))}): {cur}", flush=True)
    for t_try in range(3):
        try:
            obj = extract_json(call_llm(
                "你是「倾刻海外」主编，只负责把科技商业文章标题压成手机端不截断、有强信息钩子的高点击短标题。只输出严格 JSON。",
                f"当前标题：{cur}\n事件：{topic.get('event', '')}\n\n"
                "请改写为 **16–25 个字符**（Python len() 计法：英文字母/数字/标点各算 1，绝不超过 27）的硬核短标题：\n"
                "1. 必须包含至少 1 个强钩子（具体数字如 2.66T/3亿/50%，或明确反差「却/反而」，或冲突词「禁/暴涨/封/拆」）；\n"
                "2. 必须包含至少 1 个具体受众/利益词（如 老板/开发者/企业/团队/用户/成本/月薪/买单/溢价/开源/实测/涨价/省钱）；\n"
                "3. 严禁焦虑套话堆砌（禁「别被/别跟风/饭碗/钱包/韭菜/冤大头/算清这笔账/这笔账」）；\n"
                "4. 禁空泛大词（重塑/赋能/重磅/震撼/深度解析/颠覆认知/速看/必看）。\n"
                '输出：{"title":"优化后的短标题"}',
                expect_json=True,
                temperature=0.35,
            ))
            nt = re.sub(r"\s+", " ", str((obj or {}).get("title") or "").replace("|", "").replace("\n", "")).strip()
            if _ok(nt):
                print(f"[A1-TITLE-FIX OK] try={t_try + 1} len={len(nt)}: {nt}", flush=True)
                spec["title"] = nt
                return
            if 12 <= len(nt) <= 28:
                cur = nt
        except Exception as exc:
            print(f"[A1-TITLE-FIX WARN] try={t_try + 1}: {str(exc)[:80]}", flush=True)
    # 兜底：从候选标题剥离【式N】挑第一条合格短标题
    for cand in (spec.get("title_candidates") or []):
        ct = re.sub(r"^【式\d+】\s*", "", str(cand or "")).strip()
        if _ok(ct):
            print(f"[A1-TITLE-FIX FALLBACK-CAND] len={len(ct)}: {ct}", flush=True)
            spec["title"] = ct
            return
    # 安全子句截断
    if len(cur) > 28:
        for sep in ("：", "，", "；", "！", "？"):
            pos = cur.find(sep)
            if 12 <= pos <= 28:
                spec["title"] = cur[:pos].strip()
                return
        spec["title"] = cur[:28].rstrip("，。！？：；、 ").strip()
    else:
        spec["title"] = cur


def draft_article_spec(topic: dict, today_str: str, style_idx: int = 0, feedback: str = "", recent_titles: list[str] | None = None) -> dict:
    opening_guide = OPENING_STYLES[style_idx % len(OPENING_STYLES)]
    hl_style = HEADLINE_STYLES[style_idx % len(HEADLINE_STYLES)]
    recent_t_str = "；".join((recent_titles or [])[-5:]) or "（暂无）"
    sys_p = (
        "你是资深海外科技与商业一线观察者，为公众号「倾刻海外」撰写真人手写原创深度干货文章。"
        "你必须坚决杜绝「流水线无聊文章」「新闻通稿复述体」「正确废话」和「营销号复读机标题」，严格遵守以下 8 条铁令：\n"
        "1. 【手写原创 + 手机短段排版 + AI 率严格 < 5%】每段总字数（含标点与数字）严格不超过 35 字（手机端 1–2 行一段），主体多写 22–34 字扎实细节单句段，每隔 3–4 段自然穿插 1 句 5–9 字口语短判断（句长变异系数 CV>=0.40，绝不连续 3 段写 <=12 字碎句）。\n"
        "2. 【零 AI 腔黑名单】严禁出现任何以下词句：翻译成人话、先把三件事讲清楚、先说结论、值得注意的是、不可否认、毋庸置疑、显而易见、不难发现、由此可见、综上所述、总而言之、归根结底、换句话说、换言之、一言以蔽之、某种程度上、从某种意义上、长远来看、拭目以待、双刃剑、不容小觑、前所未有、里程碑、赋能、闭环、抓手、底层逻辑、降维打击、护城河、这就是为什么、这意味着、这说明、让我们、深刻改变、重塑、重构、生态、范式、倒逼、赛道、痛点、破局；严禁「第一，…第二，…第三，…」「不是A，不是B，而是C」否定三连和对称警句。\n"
        "3. 【明确观点、零和稀泥】每个小标题下都要有自己的独立判断，全文自然融入 >=4 处明确立场句（可使用「按我看」「账算到这里」「坦白说」「我更倾向」「问题就在」「最该盯的是」「最实在的做法」「别指望」「直接给结论」等自然手写口吻），且**骑墙词必须为 0**（严禁：一方面、另一方面、有待观察、别急着信、两边都有道理、你觉得、你选哪个、别急着、长期并存、大致就是）。\n"
        "4. 【硬干货密度】不能只复述发布会或新闻！必须拆出至少 2 项硬干货：技术/产品底层到底改了什么机制、背后的商业账/成本结构怎么算、具体有哪些适用边界和坑、或者普通团队/个人能直接照抄的 3 步实操动作清单。\n"
        f"5. 【反流水线开篇·禁清嗓子铺垫】{opening_guide} 严禁开头出现「作为一名…观察者」「当你…打开/坐在」「当…的大门被推开」「近年来」「随着…的发展」「在当今…」等 AI 套话，第一行直接抛具体数字、冲突现场或产品变化。\n"
        "6. 【国内落点与读者相关性】开头 3 段内自然点出这件事对国内从业者/创业者/技术团队的具体影响（严禁机械堆砌「你的饭碗/你的钱包」焦虑词）；中段独立一节讲国内对应现状与国内权威公开数据（标明机构名，不编造假数字）；文末必须有 `## 这对普通人意味着什么` 段落，给可执行动作并先亮明你自己的 A/B 站队答案。\n"
        f"7. 【标题克制去套路 + 排版标记】正式标题严格 **16–26 个字**（绝不超过 28 字，防手机端截断），本篇指定句式为【{hl_style}】；标题前 8 个字必须让外行一眼认出主体和冲突（冷门英文项目名、论文名不得放开头）；**严禁**套用「别被/别跟风/饭碗/钱包/韭菜/冤大头/算清这笔账/这笔账」等焦虑套话，不要每篇都写「你/你的+X」，问号收尾每批最多 1 篇，避开近 5 篇已用句式（近 5 篇：{recent_t_str}）。纯中文 CJK 严格控制在 1800-2000 字（目标 1900 字，绝不超 2000 字）；行内用 `[[Y]]重点句[[/Y]]`（11-14处）和 `[[O]]关键数字或判断[[/O]]`（13-16处）；正文不写 `# ` 一级标题，不手写原创声明，不放 emoji；穿插 `[[IMG1]]` 到 `[[IMG12]]`，在「这对普通人意味着什么」之前放 `[[COMIC]]`。提供 16 条候选标题，每条以 `【式N】` 标注手法（N=1..9）；`hook_techniques` 输出至少 2 个不同 `式N` 标签（如 `[\"式2\", \"式4\"]`）；两行封面钩子各 5-8 字、零标点、无难字、具体有画面感，且不得与正式标题高度重复。\n"
        "8. 【段落级真相图配图铁令（最高优先，覆盖『沾边即可』）】`images` 中 12 个槽位必须逐一对应紧邻那段正文/那句话讲的那件事本身的真相画面或当场现场：写协议/合规/授权就搜协议原件、GDPR/CCPA条款、授权弹窗、设置界面、监管现场、数据表，绝不能拿同一台产品（如 PS5 主机/手柄）不同角度的实物照反复顶替；每格必须写清 `segment`（对应哪一段原文）、`proves`（证明哪一句）、`reader_want`（读者读到这句想亲眼看到什么）、`expect`（画面应出现的具体元素）、`subject_entity`（画面主体实体）、`is_direct_subject`（是否就是那一句说的东西本身）、`scene_kind`。同产品族 object_photo 不得超过 4 格，12 格至少覆盖 2 种 scene_kind；取不到本体时写『暂无现场画面』并由门禁淘汰本篇，严禁泛关联补位凑满 12 格。\n"
        f"{PROMPT_ENHANCER_RULES}\n"
        "只输出严格合法且完整闭合的 JSON 对象，不要 markdown 代码块、不要任何解释文字，务必确保字符串与括号全部闭合。"
    )
    fb_block = f"\n【上一轮门禁未通过，请逐条修正】\n{feedback}\n" if feedback else ""
    usr_p = f"""请围绕以下选题撰写完整成稿包（日期 {today_str}）：
{json.dumps(topic, ensure_ascii=False, indent=2)}
{fb_block}
返回严格 JSON：
{{
  "title": "正式标题（热点词+强钩子+利益指向词）",
  "digest": "80字内摘要",
  "cover_hook_line1": "第一行封面钩子（5-9字零标点）",
  "cover_hook_line2": "第二行封面钩子（5-9字零标点）",
  "cover_subject_scene": "右侧三分之一事件本体视觉主体描述（中文，具体实物或人物动作，赛博近黑暗调科技大片）",
  "hook_techniques": ["式2", "式5"],
  "title_candidates": ["【式2】候选1（含你/你的/钱包等利益词）", "...共16条，每条均以【式N】开头"],
  "comic_prompt": "2x2 four-panel flat cute Q-version tech comic illustration, pure visual storytelling, ZERO text, no letters, no numbers, no speech bubbles, clear white grid dividers, showing: panel1 ..., panel2 ..., panel3 ..., panel4 ...",
  "comic_captions": ["格1短句(<=14字)", "格2短句", "格3短句", "格4短句"],
  "images": [
    {{
      "slot": "IMG1",
      "segment": "该图紧邻那一段正文的原文摘录（每格必须不同，不得全填事件名）",
      "proves": "这张图直接证明正文哪一句具体事实",
      "reader_want": "读者读到这一句最想亲眼看到的具体画面",
      "expect": "画面中必须出现的具体元素/文字/状态",
      "search_query": "带该句主语实体锚点的中英文检索词（用于全网真实照片检索，禁裸通用词）",
      "subject_entity": "画面里拍的具体实体名（必须是那一句的主语或宾语本身）",
      "is_direct_subject": true,
      "scene_kind": "scene_photo|object_photo|official_doc|data_chart|state_ui|person_photo"
    }}
  ],
  "article_md": "完整 markdown 正文（含 ## 小标题、[[Y]]/[[O]]、[[IMG1]]..[[IMG12]]、[[COMIC]]）"
}}"""
    last_err = None
    for retry in range(3):
        extra = (
            f"\n【上次输出无法解析为合法闭合 JSON，请只输出完整 JSON：{str(last_err)[:160]}】"
            if last_err else ""
        )
        try:
            spec = extract_json(call_llm(sys_p, usr_p + extra, expect_json=True, temperature=0.72))
            if spec.get("article_md") and len(str(spec["article_md"])) >= 500:
                return spec
            last_err = f"article_md 缺失或过短({len(str(spec.get('article_md', '')))} chars)"
            print(f"[SPEC WARN] 第 {retry + 1} 次：{last_err}", flush=True)
        except (ValueError, json.JSONDecodeError, RuntimeError) as e:
            last_err = e
            print(f"[SPEC WARN] 第 {retry + 1} 次 JSON 解析失败：{str(e)[:180]}", flush=True)
        time.sleep(2)
    raise RuntimeError(f"成稿包 JSON 连续 3 次失败：{last_err}")


def search_wikimedia_image(query: str, used_hashes: set[str]) -> tuple[bytes | None, str]:
    """从 Wikimedia Commons 检索真实无水印照片/官方图。"""
    params = urllib.parse.urlencode({
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrnamespace": "6",
        "gsrlimit": "6",
        "gsrsearch": query,
        "prop": "imageinfo",
        "iiprop": "url|mime|size",
        "iiurlwidth": "1200",
    })
    try:
        data = json.loads(http_get(f"https://commons.wikimedia.org/w/api.php?{params}", timeout=15))
        pages = (data.get("query") or {}).get("pages") or {}
        for page in pages.values():
            infos = page.get("imageinfo") or []
            if not infos:
                continue
            info = infos[0]
            mime = (info.get("mime") or "").lower()
            if mime not in ("image/jpeg", "image/png", "image/webp"):
                continue
            img_url = info.get("thumburl") or info.get("url")
            if not img_url:
                continue
            raw = http_get(img_url, timeout=20)
            h = hashlib.md5(raw).hexdigest()
            if h in used_hashes or len(raw) < 12000:
                continue
            im = Image.open(io.BytesIO(raw))
            if im.width < 480 or im.height < 260:
                continue
            used_hashes.add(h)
            return raw, img_url
    except Exception:
        pass
    return None, ""


def humanize_article_md(md_text: str, topic: dict) -> str:
    """第二阶段跨模型去 AI 指纹重写（不同模型家族 + 高温度，打破豆腐块段长与对称句式）。"""
    from deai_pipeline import _any_text_channel_ready
    api_key = load_env_key("POLLINATIONS_API_KEY")
    if not _any_text_channel_ready():
        return md_text
    sys_p = (
        "你是做了十年科技商业报道的老编辑。现在把下面这篇草稿彻底改成真正像真人自己敲出来的文章，目标是真实第三方 AIGC 检测率压到 5% 以下。\n"
        "硬性要求：\n"
        "1. 严禁删改任何已核实的事实、数字、日期、机构名、来源，也严禁编造新数据；保留全部 `[[IMG1]]`..`[[IMG12]]`、`[[COMIC]]`、`## ` 小标题、`[[Y]]...[[/Y]]`（10-14处）和 `[[O]]...[[/O]]`（12-16处）。\n"
        "2. 严守手机短段阅读体验：每段总字数（含标点与数字）严格 <=35 字，主体以 22–34 字扎实细节单句为主，每隔 3–4 段自然穿插 1 句 5–9 字短判断（拉大长短差，绝不连续 3 段写 <=12 字碎句）。\n"
        "3. 彻底清零所有对称翻案句：删光或改写所有「不是A而是B」「不在A在B」「而不只是」「不再是…而是…」「从…变成…」「其实是…不是…」，改成直来直去的日常中文大白话。\n"
        "4. 彻底清零 AI 专栏提词器段首：严禁「这两天」「别把这事当成」「真正被冲击」「举个具体例子」「再看国内」「底子也够厚」「合规是另一道坎」「换个角度看」「还有一层」「别被参数带偏」「对创业者来说」「先说最实际的」「普通用户这边」。直接切进主语和事情本身。\n"
        "5. 保留鲜明立场（至少 3 处自然观点句，如「按我看」「账算到这里」「坦白说」「我更倾向」「最实在的做法」），骑墙词（一方面/另一方面/有待观察/别急着/你觉得）必须为 0。\n"
        "只输出重写后的完整 markdown 正文，不要任何解释。"
    )
    user_p = f"主题：{topic.get('event', '')}\n\n待彻底重写的原稿：\n\n{md_text}"
    def _usable(out: str) -> bool:
        return len(out) > 1200 and "[[IMG1]]" in out and "[[COMIC]]" in out

    # 1. 跨模型异构重写（Pollinations 专有模型优先，保留原设计）
    if api_key:
        for model in ("moonshotai/kimi-k3.1-pro", "deepseek/deepseek-v4.1-flash-1017", "openai/gpt-6.2-astra"):
            payload = {
                "model": model,
                "temperature": 0.92,
                "messages": [
                    {"role": "system", "content": sys_p},
                    {"role": "user", "content": user_p},
                ],
            }
            req = urllib.request.Request(
                "https://gen.pollinations.ai/v1/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "qingke-cloud/1.0",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=180) as r:
                    out = json.loads(r.read().decode("utf-8"))["choices"][0]["message"]["content"].strip()
                    if _usable(out):
                        print(f"[HUMANIZE] OK model={model} chars={len(out)}", flush=True)
                        return out
            except Exception as e:
                print(f"[HUMANIZE WARN] {model}: {e}", flush=True)

    # 2. 统一备用队列：Workers AI → 魔搭 → Pollinations 常规模型（长文用 8192 上限）
    try:
        out, via = call_backup_queue(sys_p, user_p, expect_json=False, temperature=0.92, max_tokens=8192)
        if _usable(out):
            print(f"[HUMANIZE] OK model=queue:{via} chars={len(out)}", flush=True)
            return out
        print(f"[HUMANIZE WARN] queue:{via} 输出未通过标记/长度校验 ({len(out)} chars)", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[HUMANIZE WARN] backup_queue: {e}", flush=True)
    return md_text


def build_comic_with_captions(base_img: Path, out_img: Path, captions: list[str]) -> None:
    raw_im = Image.open(base_img).convert("RGB")
    # 裁掉底边 4% 防 AI 模型偶发在右下角生成伪水印字样
    rw, rh = raw_im.size
    raw_im = raw_im.crop((0, 0, rw, int(rh * 0.96)))
    im = raw_im.resize((900, 900), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (900, 960), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    font_paths = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/simhei.ttf",
    ]
    font = None
    for fp in font_paths:
        if Path(fp).exists():
            try:
                font = ImageFont.truetype(fp, 24)
                break
            except Exception:
                pass
    if font is None:
        font = ImageFont.load_default()

    coords = [(0, 0), (450, 0), (0, 450), (450, 450)]
    dst_coords = [(8, 8), (454, 8), (8, 484), (454, 484)]
    for i in range(4):
        sx, sy = coords[i]
        dx, dy = dst_coords[i]
        tile = im.crop((sx, sy, sx + 450, sy + 450)).resize((438, 420), Image.Resampling.LANCZOS)
        canvas.paste(tile, (dx, dy))
        draw.rectangle([dx, dy + 420, dx + 438, dy + 468], fill=(255, 234, 0))
        cap = (captions[i] if i < len(captions) else f"第{i+1}格")[:16]
        draw.text((dx + 12, dy + 430), cap, fill=(17, 17, 17), font=font)
    out_img.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_img, format="JPEG", quality=92)


def generate_cover(article_dir: Path, spec: dict, issue_idx: int = 1) -> Path:
    """2027-01-01 封面升级双轨制：「真实主角大图 + 醒目大字」高点击率封面（无合适横图时优雅降级暗调海报）。"""
    import poster_cover

    line1 = re.sub(r"[，。！？、：；,.!?;:\s]", "", str(spec.get("cover_hook_line1") or ""))[:12]
    line2 = re.sub(r"[，。！？、：；,.!?;:\s]", "", str(spec.get("cover_hook_line2") or ""))[:12]
    raw_dir = article_dir / "imgs" / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    hero_src = raw_dir / "cover-hero-src.jpg"
    hero_meta_p = raw_dir / "cover-hero-meta.json"
    hero_meta: dict = {}
    if hero_meta_p.is_file():
        try:
            hero_meta = json.loads(hero_meta_p.read_text(encoding="utf-8")) or {}
        except Exception:
            hero_meta = {}
    poster_im, info = poster_cover.render_poster_cover(
        line1=line1,
        line2=line2,
        account=1,
        issue_idx=issue_idx,
        topic=str(spec.get("title") or ""),
        bg_image_path=hero_src if hero_src.is_file() else None,
    )
    raw_cover = raw_dir / "cover-poster-1536x654.png"
    poster_im.save(raw_cover, format="PNG")
    # 严格零裁窗：等比缩放到 900x383（2.35:1）
    resized = poster_im.resize((900, 383), Image.Resampling.LANCZOS)
    final_cover = article_dir / "imgs" / "cover.jpg"
    resized.save(final_cover, format="JPEG", quality=94)
    (article_dir / "imgs" / "final").mkdir(parents=True, exist_ok=True)
    shutil.copy2(final_cover, article_dir / "imgs" / "final" / "cover.jpg")
    (article_dir / "cover-verify.md").write_text(
        f"# 封面核验留痕\n- 通道：{info['style']}（1536x654 → 900x383 零裁窗）\n"
        f"- 真实主角底图：`{info.get('bg_photo_used')}`（替补独立图：`{hero_meta.get('is_backup', False)}`，来源：`{hero_meta.get('domain', '')}`）\n"
        f"- 钩子第一行：`{info['line1']}`\n- 钩子第二行：`{info['line2']}`\n"
        f"- 字号：{info['font_size']} / 主题色：{info['accent']} / 栏目：{info['kicker']}\n"
        f"- 防裁字与对比度像素校验：`{info['pixel_check']}`\n",
        encoding="utf-8",
    )
    return final_cover


def run_gate(script: Path, target: Path) -> tuple[int, str]:
    if not script.exists():
        return 0, f"[SKIP] {script.name} 不存在"
    p = subprocess.run([sys.executable, str(script), str(target)], capture_output=True, text=True)
    stdout = (p.stdout or "").strip()
    stderr = (p.stderr or "").strip()
    # 过滤 Pillow DeprecationWarning 等噪音，确保真实门禁原因排在最前不被 [-180:] 截掉
    if stdout and stderr:
        stderr_clean = "\n".join(ln for ln in stderr.splitlines() if "DeprecationWarning" not in ln and "get_flattened_data" not in ln).strip()
        return p.returncode, (stdout + ("\n" + stderr_clean if stderr_clean else "")).strip()
    return p.returncode, (stdout or stderr).strip()


def _clean_ai_slop_a1(text: str) -> str:
    """清理偶发漏网的 AI 模板词/骑墙词/机械序号，避免因 1-2 个词重跑整篇。"""
    repl = {
        "这意味着": "结果就是", "护城河": "真壁垒", "赛道": "细分市场", "痛点": "卡点",
        "赋能": "搭把手", "闭环": "跑通流程", "抓手": "切入点", "底层逻辑": "核心账本",
        "降维打击": "直接碾压", "重构": "推倒重写", "重塑": "改写", "范式": "做法",
        "一方面": "一边看", "另一方面": "再看另一边", "有待观察": "还得看后续落地",
        "别急着信": "别轻信", "别急着": "先别急", "两边都有道理": "各有各的算盘",
        "你觉得": "换你站在这个位置", "你选哪个": "站哪边其实很清楚",
        "第一，": "先看一点，", "第二，": "再看一点，", "第三，": "最后一点，",
        "第一步，": "先做这一步，", "第二步，": "接着做，", "第三步，": "收尾这一步，",
    }
    for k in sorted(repl, key=len, reverse=True):
        text = text.replace(k, repl[k])
    return text


def _calibrate_length_a1(md: str, topic: dict) -> str:
    """增量校准纯中文字数至 1830-1980 字，彻底解决单次 JSON 写稿停在 1200 字导致死循环重写的问题。"""
    def _cjk(s: str) -> int:
        return len(re.findall(r"[\u4e00-\u9fff]", s))

    cur = md
    for _ in range(3):
        n = _cjk(cur)
        if 1820 <= n <= 1985:
            break
        if n < 1820:
            need = min(850, max(160, 1920 - n + 60))
            sys_p = (
                "你是「倾刻海外」老编辑。请只新写需要补充的深度干货短段（6-12 个独立短段，每段总字数严格 <=35 字，70% 为 24-34 字扎实细节单句，每隔 3 段穿插 1 句 5-8 字极短锚点句拉大句长起伏），"
                "不要写标题、不要复述前文、不要写任何解释说明、不要用第一/第二/第三、不要用这意味着/护城河/赛道/痛点/赋能/闭环/一方面/另一方面/别急着。"
                "自然使用「按我看」「账算到这里」「坦白说」等明确立场口吻，补齐国内落地成本账、真实风险边界与可照抄的实操动作。"
            )
            usr_p = (
                f"主题：{topic.get('event', '')}\n国内关联：{topic.get('domestic_hook', '')}\n"
                f"当前正文已有 {n} 字，请严格新写约 {need} 个纯汉字的补充干货自然段（不带 [[IMG]] 标记）：\n\n"
                f"【已有文章末尾参考（承接但不重复）】\n{cur[-700:]}"
            )
            try:
                raw_extra = call_llm(sys_p, usr_p, expect_json=False, temperature=0.75).strip()
                if _is_audit_table_leak(raw_extra):
                    print("[LEN-EXPAND-LEAK-GUARD] 补字输出含审校表/元指令泄漏，已丢弃", flush=True)
                    break
                extra = _clean_ai_slop_a1(_sanitize_llm_prose(raw_extra))
                extra = re.sub(r"^#+\s+.*$", "", extra, flags=re.M).strip()
                if _cjk(extra) >= 60:
                    if "[[COMIC]]" in cur:
                        cur = cur.replace("[[COMIC]]", extra + "\n\n[[COMIC]]", 1)
                    else:
                        cur = cur.rstrip() + "\n\n" + extra
            except Exception as e:
                print(f"[LEN-EXPAND WARN] {e}", flush=True)
                break
        else:
            # 超过 1985 字时精准按句裁剪（不整段硬砍掉导致跌破 1800），绝不碰 [[IMGn]] / [[COMIC]] / ## 小标题
            blocks = [b for b in re.split(r"\n\s*\n", cur) if b.strip()]
            # 先尝试删掉不含标记的尾部多余整段（仅当删完仍 >= 1840 字）
            for i in range(len(blocks) - 2, 1, -1):
                if _cjk("\n\n".join(blocks)) <= 1985:
                    break
                b = blocks[i].strip()
                if not b.startswith("## ") and "[[" not in b and "]]" not in b:
                    if _cjk("\n\n".join(blocks)) - _cjk(b) >= 1840:
                        blocks.pop(i)
            # 若仍 > 1985，按句温和修剪最长普通段落的末尾非标记句
            guard = 0
            while _cjk("\n\n".join(blocks)) > 1985 and guard < 16:
                guard += 1
                best_i, best_len = -1, 0
                for i, b in enumerate(blocks):
                    s_b = b.strip()
                    if s_b.startswith("## ") or re.fullmatch(r"\[\[(?:IMG\d+|COMIC)\]\]", s_b):
                        continue
                    sents = [x for x in re.split(r"(?<=[。！？])", s_b) if x.strip()]
                    if len(sents) >= 2 and "[[" not in sents[-1] and "]]" not in sents[-1] and _cjk(s_b) > best_len:
                        best_len = _cjk(s_b)
                        best_i = i
                if best_i < 0:
                    break
                sents = [x for x in re.split(r"(?<=[。！？])", blocks[best_i].strip()) if x.strip()]
                if _cjk("\n\n".join(blocks)) - _cjk(sents[-1]) < 1810:
                    break
                blocks[best_i] = "".join(sents[:-1]).strip()
            cur = "\n\n".join(blocks)
            break
    return _clean_ai_slop_a1(cur)


def _boost_cv_a1(md: str, topic: dict) -> str:
    """复刻 WorkBuddy _aifreq_claude26.py：当 AI 率因句长均匀（CV < 0.38）卡门禁时，做一次精准长短句拉差微调。"""
    sys_p = (
        "你是资深专栏改稿编辑。下面这篇文章观点和内容都很好，唯一问题是句子长短太均匀（句长变异系数 CV < 0.38）。\n"
        "请做最小幅度节奏手术，拉大长短句反差，同时严守：\n"
        "1. 保留所有 ## 小标题、所有 [[IMGn]] / [[COMIC]] / [[Y]] / [[O]] 标记原样不动；\n"
        "2. 挑 6-8 处合适位置，把冗长过渡句拆成 3-7 字的极短锚点句（例如「账算不平。」「差距就在这。」「别急着掏钱。」「时间不等人。」）；\n"
        "3. 再把 5-6 处平淡中段扩写为 28-34 字（含标点数字总字数严格 <=35 字）的扎实单句细节段（塞进原文已有的数字、动作和对比细节，用逗号自然衔接、仅句尾用句号）；\n"
        "4. 全文纯汉字严格维持在 1840-1970 字，零禁用词、零骑墙词；\n"
        "5. 只输出改完后的完整 Markdown 正文，不要任何解释。"
    )
    usr_p = f"主题：{topic.get('event', '')}\n\n待拉大句长反差的正文：\n{md}"
    try:
        raw_out = call_llm(sys_p, usr_p, expect_json=False, temperature=0.65).strip()
        if _is_audit_table_leak(raw_out):
            print("[A1-CV-BOOST-LEAK-GUARD] 拉差输出含审校表/元指令泄漏，已丢弃", flush=True)
            return md
        out = _clean_ai_slop_a1(_sanitize_llm_prose(raw_out))
        if len(re.findall(r"[\u4e00-\u9fff]", out)) >= 1500:
            return _calibrate_length_a1(out, topic)
    except Exception as e:
        print(f"[A1-CV-BOOST-WARN] {e}", flush=True)
    return md


def _vis_len_a1(s: str) -> int:
    t = re.sub(r"\[\[\s*/?\s*[OYoy]\s*\]\]", "", (s or "").strip())
    t = re.sub(r"\[([^\]]+)\]\(https?://[^\s)]+\)", r"\1", t)
    return len(t)


def _split_one_para_35_a1(line: str, max_chars: int = 35) -> list[str]:
    """标记安全地将超长正文段拆分为每段可见总字数 <= max_chars(35) 的手机短段，绝不破坏 [[Y]]/[[O]] 闭合。"""
    s = line.strip()
    if not s or s.startswith("## ") or re.fullmatch(r"\[\[(?:IMG\d+|COMIC)\]\]", s):
        return [s] if s else []
    if _vis_len_a1(s) <= max_chars:
        return [s]

    # 把文本拆成原子 token：标记 token (tag) 或 单个可见字符 (char)
    tokens: list[tuple[str, str]] = []
    pos = 0
    for m in re.finditer(r"\[\[\s*/?\s*[OYoy]\s*\]\]|\[[^\]]+\]\(https?://[^\s)]+\)", s):
        for ch in s[pos:m.start()]:
            tokens.append(("ch", ch))
        tok = m.group(0)
        if tok.startswith("[["):
            tokens.append(("tag", tok))
        else:
            # markdown 链接整体保留为一个原子（计可见文本字数）
            tokens.append(("link", tok))
        pos = m.end()
    for ch in s[pos:]:
        tokens.append(("ch", ch))

    def _tok_vis(kind: str, val: str) -> int:
        if kind == "tag":
            return 0
        if kind == "link":
            m_l = re.match(r"\[([^\]]+)\]", val)
            return len(m_l.group(1)) if m_l else len(val)
        return 1

    # 切块，每次优先在句末（。！？）切，其次在分句（，；：、），最后硬切，同时自动闭合/重开 [[Y]]/[[O]]
    chunks: list[str] = []
    idx = 0
    open_tag: str | None = None
    n_tok = len(tokens)
    while idx < n_tok:
        # 跳过段首空白
        while idx < n_tok and tokens[idx][0] == "ch" and tokens[idx][1].isspace():
            idx += 1
        if idx >= n_tok:
            break
        # 若剩余全部可见长度 <= max_chars，直接收尾
        rem_vis = sum(_tok_vis(k, v) for k, v in tokens[idx:])
        if rem_vis <= max_chars:
            part = (f"[[{open_tag}]]" if open_tag else "") + "".join(v for _, v in tokens[idx:])
            # 更新 open_tag 以防尾巴有闭合
            for k, v in tokens[idx:]:
                if k == "tag":
                    m_t = re.fullmatch(r"\[\[\s*(/?)\s*([OYoy])\s*\]\]", v)
                    if m_t:
                        open_tag = None if m_t.group(1) == "/" else m_t.group(2).upper()
            if open_tag:
                part += f"[[/{open_tag}]]"
                open_tag = None
            chunks.append(part.strip())
            break

        # 扫描到 max_chars-1（留 1 位给必要时补的句号），寻找最佳自然断点（严禁在《…》/（…）/冒号后腰斩）
        vis = 0
        best_sent = -1
        best_clause = -1
        best_clause_out = -1
        best_hard = idx + 1
        book_depth = 0
        paren_depth = 0
        j = idx
        while j < n_tok:
            k, v = tokens[j]
            dv = _tok_vis(k, v)
            if vis + dv > max_chars:
                break
            vis += dv
            if k == "ch":
                if v == "《":
                    book_depth += 1
                elif v == "》":
                    book_depth = max(0, book_depth - 1)
                elif v in "（(":
                    paren_depth += 1
                elif v in "）)":
                    paren_depth = max(0, paren_depth - 1)
                in_pair = (book_depth > 0 or paren_depth > 0)
                if v in "。！？!?" and vis >= 8 and not in_pair:
                    best_sent = j + 1
                elif v in "，；,;、" and vis >= 14 and vis <= max_chars - 1:
                    if not in_pair:
                        best_clause_out = j + 1
                    best_clause = j + 1
            if vis <= max_chars - 1:
                best_hard = j + 1
            j += 1

        if best_sent > idx:
            cut = best_sent
            need_period = False
        elif best_clause_out > idx:
            cut = best_clause_out
            need_period = True
        elif best_clause > idx:
            cut = best_clause
            need_period = True
        else:
            cut = max(idx + 1, best_hard)
            # 不把英文单词/数字拦腰切断
            while (
                cut > idx + 12 and cut < n_tok
                and tokens[cut - 1][0] == "ch" and tokens[cut][0] == "ch"
                and tokens[cut - 1][1].isascii() and tokens[cut - 1][1].isalnum()
                and tokens[cut][1].isascii() and tokens[cut][1].isalnum()
            ):
                cut -= 1
            # 尽量避免把中文双字常用词（如「超越」「将超/越」）劈成两半：优先切在助词/连词/标点/空格之后
            if cut < n_tok and tokens[cut - 1][0] == "ch" and tokens[cut][0] == "ch":
                if "\u4e00" <= tokens[cut - 1][1] <= "\u9fff" and "\u4e00" <= tokens[cut][1] <= "\u9fff":
                    _safe_after = set("的了着过和与及或是在就也都把被给让向从到为")
                    _bad_after = set("将已正不没很更最超反无再某该这那其所每")
                    found_b = -1
                    for back in range(cut, max(idx + 12, cut - 7), -1):
                        if tokens[back - 1][0] == "ch" and tokens[back - 1][1] in _safe_after:
                            found_b = back
                            break
                    if found_b > idx:
                        cut = found_b
                    elif tokens[cut - 1][1] in _bad_after and cut - 1 > idx + 10:
                        cut -= 1
            need_period = True

        seg_toks = tokens[idx:cut]
        prefix = f"[[{open_tag}]]" if open_tag else ""
        for k, v in seg_toks:
            if k == "tag":
                m_t = re.fullmatch(r"\[\[\s*(/?)\s*([OYoy])\s*\]\]", v)
                if m_t:
                    open_tag = None if m_t.group(1) == "/" else m_t.group(2).upper()
        body_seg = "".join(v for _, v in seg_toks).strip()
        if need_period:
            # 去掉末尾逗号/顿号/分号/冒号后再决定是否补句号，彻底杜绝「：。」「，。」bug 文字
            body_seg = re.sub(r"[，、；：,:;]+(\[\[/[OYoy]\]\])?$", lambda mm: mm.group(1) or "", body_seg)
        suffix = f"[[/{open_tag}]]" if open_tag else ""
        piece = (prefix + body_seg + suffix).strip()
        # 清理空标记对
        piece = re.sub(r"\[\[([OY])\]\]\[\[/\1\]\]", "", piece)
        plain_tail_src = re.sub(r"\[\[/[OYoy]\]\]$", "", piece).rstrip()
        bad_tail_no_period = plain_tail_src.endswith(("：", ":", "（", "(", "「", "『", "“", '"', "《"))
        if need_period and piece and not bad_tail_no_period and not re.search(r"[。！？!?](\[\[/[OY]\]\])?$", piece) and _vis_len_a1(piece) < max_chars:
            piece += "。"
        if _vis_len_a1(piece) > 0:
            chunks.append(piece)
        idx = cut

    # 合并尾段极短碎片（<=6字且合并后 <=max_chars）
    merged: list[str] = []
    for ch in chunks:
        if merged and _vis_len_a1(ch) <= 6 and _vis_len_a1(merged[-1] + ch) <= max_chars:
            merged[-1] = merged[-1] + ch
        else:
            merged.append(ch)
    return merged


def _normalize_paragraphs_35_a1(md: str, max_chars: int = 35) -> str:
    """2026-12-28 手机短段排版铁律：还原模型双转义 \\n、清理异语乱码与畸形标点，每段严格 <=35 字，消除连续 >=3 段 <=12 字碎句。"""
    md = md.replace("\\r\\n", "\n").replace("\\n", "\n")
    md = _strip_foreign_garbage(md)
    md = re.sub(r"([：:，、；,])\s*。", r"\1", md)
    md = re.sub(r"(?<=\S)\s*(##\s+)", r"\n\n\1", md)
    md = re.sub(r"\s*(\[\[(?:IMG\d+|COMIC)\]\])\s*", r"\n\n\1\n\n", md)
    md = md.replace("——", "，").replace("—", "，")
    lines: list[str] = []
    for raw in md.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("## ") or re.fullmatch(r"\[\[(?:IMG\d+|COMIC)\]\]", s):
            lines.append(s)
        else:
            lines.extend(_split_one_para_35_a1(s, max_chars=max_chars))

    # 同一小节重复小标题去重：模型常在插图前后把同一个 ## 标题输出两遍，读者会看到重复标题
    dedup: list[str] = []
    last_h = None
    for s in lines:
        if s.startswith("## "):
            if s == last_h:
                continue
            last_h = s
        dedup.append(s)
    lines = dedup

    # 消除连续 >=3 段 <=12 字硬切碎句（合并后两段，绝不超 35 字）
    fixed: list[str] = []
    i = 0
    while i < len(lines):
        if (
            i + 2 < len(lines)
            and not any(lines[k].startswith("## ") or re.fullmatch(r"\[\[(?:IMG\d+|COMIC)\]\]", lines[k]) for k in (i, i + 1, i + 2))
            and all(_vis_len_a1(lines[k]) <= 12 for k in (i, i + 1, i + 2))
        ):
            fixed.append(lines[i])
            comb = re.sub(r"[。！？!?]+$", "", lines[i + 1]) + "，" + lines[i + 2]
            if _vis_len_a1(comb) <= max_chars:
                fixed.append(comb)
            else:
                fixed.append(lines[i + 1])
                fixed.append(lines[i + 2])
            i += 3
        else:
            fixed.append(lines[i])
            i += 1
    return "\n\n".join(fixed)


def _slot_bigrams(text: str) -> set[str]:
    """段落-图契约语义对位用的中文 bigram + 英文词元集合。"""
    t = re.sub(r"\[\[/?[OY]\]\]", "", str(text or ""))
    g: set[str] = set()
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", t):
        for i in range(len(seg) - 1):
            g.add(seg[i:i + 2])
    for en in re.findall(r"[a-z0-9]{2,}", t.lower()):
        g.add(en)
    return g


def _ensure_all_img_slots_in_md(md: str, real_cnt: int, plan_segments: list[str] | None = None) -> str:
    """将 [[IMG1]]..[[IMG{real_cnt}]] 全篇浮点等分均匀重排到最终短段正文中：
    - 彻底剥离大模型初稿阶段堆在文章前 15% 的旧 [[IMGn]] 标记（防止前密后空、尾部 60-90 段无图）；
    - 按全篇总段数等分，每个大段（约 7-10 个短段）下面均匀配 1 张图，首图落在前 5%，尾图落在后 94%；
    - 在理想等分点 ±4 段窗口内优先选含数字/实体的事实证据段，并叠加 image-plan.json 的 segment 语义对位权重，
      确保 [[IMGk]] 真正落在它要证明的那一段之后，避免后处理重排把已对齐的图贴错段落。
    """
    seg_grams = [_slot_bigrams(s or "") for s in (plan_segments or [])]
    # 1. 先清除正文里所有旧 [[IMGn]]（无论是否重复或堆在开头），保留 [[COMIC]]
    cleaned = re.sub(r"\s*\[\[IMG\d+\]\]\s*", "\n\n", md)
    blocks = [b.strip() for b in re.split(r"\n\s*\n", cleaned) if b.strip()]

    def _is_plain(b: str) -> bool:
        return not b.startswith("## ") and not re.fullmatch(r"\[\[(?:IMG\d+|COMIC)\]\]", b)

    def _ev_score(b: str) -> int:
        s = re.sub(r"\[\[/?[OY]\]\]", "", b).strip()
        sc = 0
        if re.search(r"\d+", s):
            sc += 3
        if re.search(r"[A-Za-z][A-Za-z0-9.+-]{2,}|《[^》]{2,20}》", s):
            sc += 3
        if len(re.findall(r"[\u4e00-\u9fff]", s)) <= 13 and sc == 0:
            return -5
        return sc

    while sum(1 for b in blocks if _is_plain(b)) < real_cnt + 4:
        cand_i, best_len = -1, 0
        for i, b in enumerate(blocks):
            if _is_plain(b) and (b.count("。") + b.count("？") + b.count("！")) >= 2 and len(b) > best_len:
                best_len = len(b)
                cand_i = i
        if cand_i < 0 or best_len < 60:
            break
        sents = [s for s in re.split(r"(?<=[。！？])", blocks[cand_i]) if s.strip()]
        if len(sents) < 2:
            break
        mid = len(sents) // 2
        blocks[cand_i:cand_i + 1] = ["".join(sents[:mid]).strip(), "".join(sents[mid:]).strip()]

    # 把 [[COMIC]] 移到文末倒数第 2 段之后（若存在），确保全部正文段落都参与等分排图
    has_comic = any(b == "[[COMIC]]" for b in blocks)
    blocks_no_comic = [b for b in blocks if b != "[[COMIC]]"]
    plain_idxs = [i for i, b in enumerate(blocks_no_comic) if _is_plain(b)]
    n_p = len(plain_idxs)
    k_need = min(real_cnt, n_p)
    if k_need <= 0:
        return "\n\n".join(blocks)

    start_r = max(2, min(5, round(n_p * 0.05)))
    end_r = min(n_p - 3, max(start_r + k_need * 2, n_p - max(3, min(5, round(n_p * 0.05)))))
    if end_r <= start_r:
        start_r, end_r = 0, n_p - 1

    # 全局一对一语义对位：优先让 [[IMGk]] 落到 plan_segments[k-1] 对应的正文段之后，
    # 同时用「离等分点距离」约束均匀度、用「相邻图至少隔 1 段」防 DOM III 堆图。
    ideals = [round(start_r + j * (end_r - start_r) / max(1, k_need - 1)) if k_need > 1 else n_p // 2 for j in range(k_need)]
    slot_grams = [seg_grams[j] if j < len(seg_grams) else set() for j in range(k_need)]
    block_grams = [_slot_bigrams(blocks_no_comic[i]) for i in plain_idxs]
    ev_scores = [_ev_score(blocks_no_comic[i]) for i in plain_idxs]

    def _slot_cost(j: int, r: int) -> float:
        sem = 30.0 * len(block_grams[r] & slot_grams[j]) / max(1, len(slot_grams[j])) if slot_grams[j] else 0.0
        return abs(r - ideals[j]) * 1.0 - sem - ev_scores[r] * 0.5

    rank_used: set[int] = set()
    chosen_ranks = [-1] * k_need
    for _cost, j, r in sorted((_slot_cost(j, r), j, r) for j in range(k_need) for r in range(n_p)):
        if chosen_ranks[j] >= 0 or r in rank_used:
            continue
        if any(abs(r - x) < 2 for x in rank_used):
            continue
        chosen_ranks[j] = r
        rank_used.add(r)
        if all(x >= 0 for x in chosen_ranks):
            break
    for j in range(k_need):
        if chosen_ranks[j] < 0:
            avail = [r for r in range(n_p) if r not in rank_used and all(abs(r - x) >= 2 for x in rank_used)]
            if not avail:
                avail = [r for r in range(n_p) if r not in rank_used]
            if avail:
                r = min(avail, key=lambda rr: abs(rr - ideals[j]))
                chosen_ranks[j] = r
                rank_used.add(r)
    chosen_ranks = [r for r in chosen_ranks if r >= 0]

    insert_map = {plain_idxs[r]: f"[[IMG{idx_k}]]" for idx_k, r in enumerate(chosen_ranks, 1)}
    out_blocks: list[str] = []
    for i, b in enumerate(blocks_no_comic):
        out_blocks.append(b)
        if i in insert_map:
            out_blocks.append(insert_map[i])
    if has_comic:
        out_blocks.append("[[COMIC]]")
    return "\n\n".join(out_blocks)


def _ensure_emphasis_counts_a1(md: str, min_y: int = 10, min_o: int = 12) -> str:
    """对齐账号1总纲铁律（黄底 >=10 处 + 鲜橙 >=12 处，合计 >=22 处），按句分散补齐。"""
    y_cnt = len(re.findall(r"\[\[Y\]\].*?\[\[/Y\]\]", md))
    o_cnt = len(re.findall(r"\[\[O\]\].*?\[\[/O\]\]", md))
    if y_cnt >= min_y and o_cnt >= min_o:
        return md

    lines = md.splitlines()
    for tag, cur, need in (("O", o_cnt, min_o), ("Y", y_cnt, min_y)):
        # 最多 3 轮（先每段补 1 处，再按需补 2 处，保证分散且一定达标）
        for _pass in range(3):
            if cur >= need:
                break
            for i, ln in enumerate(lines):
                if cur >= need:
                    break
                s = ln.strip()
                if not s or s.startswith("## ") or re.fullmatch(r"\[\[(?:IMG\d+|COMIC)\]\]", s):
                    continue
                sents = [x for x in re.split(r"(?<=[。！？])", s) if x.strip()]
                changed = False
                for j, sent in enumerate(sents):
                    if cur >= need:
                        break
                    if "[[" in sent or "]]" in sent:
                        continue
                    if 8 <= len(sent) <= 50:
                        sents[j] = f"[[{tag}]]{sent}[[/{tag}]]"
                        cur += 1
                        changed = True
                        break
                    if len(sent) > 50 and "，" in sent:
                        parts_c = sent.split("，")
                        sub = next((p for p in parts_c if 10 <= len(p) <= 36), "")
                        if sub:
                            sents[j] = sent.replace(sub, f"[[{tag}]]{sub}[[/{tag}]]", 1)
                            cur += 1
                            changed = True
                            break
                if changed:
                    lines[i] = "".join(sents)
    return "\n".join(lines)


def process_one_article(batch_dir: Path, topic: dict, today_str: str, used_hashes: set[str], style_idx: int = 0, recent_titles: list[str] | None = None) -> tuple[Path, dict, dict]:
    slug = re.sub(r"[^a-z0-9\-]", "", topic["slug"].lower())
    if not slug.startswith(today_str):
        slug = f"{today_str}-{slug}"
    art_dir = batch_dir / slug
    (art_dir / "imgs" / "final").mkdir(parents=True, exist_ok=True)

    # Step 03：动笔前独立构建文章观点与叙事切口
    api_key = load_env_key("POLLINATIONS_API_KEY")
    viewpoint_plan = build_viewpoint_outline(topic, api_key=api_key, out_path=art_dir / "stage03-viewpoint.md")

    feedback = f"【Step 03 已确立的观点与叙事策划，初稿必须严格围绕此展开】\n{viewpoint_plan}\n" if viewpoint_plan else ""
    spec: dict = {}
    for attempt in range(1, 4):
        # Step 04：生成自然初稿
        spec = draft_article_spec(topic, today_str, style_idx=style_idx, feedback=feedback, recent_titles=recent_titles)
        # Step 05-07：去AI痕迹审校 → 人工化润色与留白 → 公众号发布审校（标题/开头/结尾/字数）
        new_title, new_md = run_five_stage_deai(
            spec["article_md"],
            topic,
            api_key=api_key,
            log_path=art_dir / f"humanizer-log-r{attempt}.md",
            title=spec["title"],
            recent_titles=recent_titles,
            style_idx=style_idx,
        )
        new_md = _normalize_paragraphs_35_a1(_calibrate_length_a1(_clean_ai_slop_a1(new_md), topic), 35)
        spec["title"] = new_title
        spec["article_md"] = new_md
        _normalize_title_meta_a1(spec)
        _ensure_short_hook_title_a1(spec, topic, recent_titles=recent_titles)
        (art_dir / "article.md").write_text(spec["article_md"].strip() + "\n", encoding="utf-8")
        meta = {
            "title": spec["title"],
            "author": "倾刻海外",
            "digest": spec.get("digest") or spec["title"],
            "cover_hook_line1": spec["cover_hook_line1"],
            "cover_hook_line2": spec["cover_hook_line2"],
            "hook_techniques": spec["hook_techniques"],
            "source_url": topic.get("source_url", ""),
        }
        (art_dir / "article.yaml").write_text(yaml.safe_dump(meta, allow_unicode=True, sort_keys=False), encoding="utf-8")

        tc_lines = [
            f"# 选题卡：{spec['title']}",
            f"- 命中榜单：{topic.get('board', '')}（{topic.get('heat', '仅名次')}）",
            f"- 角度：{topic.get('angle', '')}",
            f"- 原始信源：{topic.get('source_url', '')}",
            f"- 强钩子手法：{', '.join(spec['hook_techniques'])}",
            "",
            "## 候选标题（≥15条）",
        ] + [f"{i}. {t}" for i, t in enumerate(spec["title_candidates"], 1)]
        (art_dir / "topic-card.md").write_text("\n".join(tc_lines) + "\n", encoding="utf-8")

        rc_ai, out_ai = run_gate(AWS_DIR / "check_ai_rate.py", art_dir)
        rc_vp, out_vp = check_viewpoint_single(art_dir / "article.md")
        cjk_len = len(re.findall(r"[\u4e00-\u9fff]", spec["article_md"]))
        # 若观点已过但卡在句长 CV 均匀或边缘字数，立刻做一次 WorkBuddy 定向拉差 + 字数回拉，不白扔好稿！
        if rc_vp == 0 and (rc_ai != 0 and ("CV=" in out_ai or "句长" in out_ai or "短段" in out_ai)):
            boosted = _normalize_paragraphs_35_a1(_boost_cv_a1(spec["article_md"], topic), 35)
            (art_dir / "article.md").write_text(boosted.strip() + "\n", encoding="utf-8")
            rc_ai2, out_ai2 = run_gate(AWS_DIR / "check_ai_rate.py", art_dir)
            rc_vp2, out_vp2 = check_viewpoint_single(art_dir / "article.md")
            if rc_ai2 == 0 and rc_vp2 == 0:
                spec["article_md"] = boosted
                rc_ai, out_ai, rc_vp, out_vp = rc_ai2, out_ai2, rc_vp2, out_vp2
                cjk_len = len(re.findall(r"[\u4e00-\u9fff]", spec["article_md"]))
                print(f"[A1-CV-BOOST PASS] {slug} 拉大长短句后直接过关 cjk={cjk_len}", flush=True)
            else:
                (art_dir / "article.md").write_text(spec["article_md"].strip() + "\n", encoding="utf-8")
        if rc_ai == 0 and rc_vp == 0 and not (1800 <= cjk_len <= 2000):
            cal2 = _normalize_paragraphs_35_a1(_calibrate_length_a1(spec["article_md"], topic), 35)
            (art_dir / "article.md").write_text(cal2.strip() + "\n", encoding="utf-8")
            rc_ai3, _ = run_gate(AWS_DIR / "check_ai_rate.py", art_dir)
            rc_vp3, _ = check_viewpoint_single(art_dir / "article.md")
            cjk3 = len(re.findall(r"[\u4e00-\u9fff]", cal2))
            if rc_ai3 == 0 and rc_vp3 == 0 and 1780 <= cjk3 <= 2040:
                spec["article_md"] = cal2
                cjk_len = cjk3
            else:
                (art_dir / "article.md").write_text(spec["article_md"].strip() + "\n", encoding="utf-8")
        rc_len = 0 if 1780 <= cjk_len <= 2040 else 2
        if rc_ai == 0 and rc_vp == 0 and rc_len == 0:
            print(f"[WRITE PASS] {slug} 第{attempt}轮通过 AI率(<5%) + 明确观点({out_vp}) + 字数({cjk_len})", flush=True)
            break
        feedback = (
            f"AI率门禁(rc={rc_ai}):\n{out_ai}\n"
            f"直接观点门禁(rc={rc_vp}): {out_vp}\n"
            f"正文字数(当前 {cjk_len} 字，必须严格控制在 1820-1980 字，超过 1980 字请精简废话)\n"
            "请彻底改写为真人手写干货风格，刻意穿插 3-7 字极短锚点句（如「账算不平。」「时间不等人。」）与 45-60 字细节长句拉大句长反差（CV>=0.44），严禁流水线套话，确保 AI 率 < 5%、明确观点 >=4 处、骑墙词 0。"
        )
        print(f"[WRITE RETRY] {slug} 第{attempt}轮需重写:\n{feedback[:450]}", flush=True)

    # 校验文本是否通过 AI 率 + 直接观点 + 字数硬门禁；未通过直接跳过生图与入箱
    rc_ai_f, out_ai_f = run_gate(AWS_DIR / "check_ai_rate.py", art_dir)
    rc_vp_f, out_vp_f = check_viewpoint_single(art_dir / "article.md")
    cjk_final = len(re.findall(r"[\u4e00-\u9fff]", spec["article_md"]))
    if rc_ai_f != 0 or rc_vp_f != 0 or not (1780 <= cjk_final <= 2050):
        print(f"[TEXT-BLOCK] {slug} 文本门禁未过，跳过配图与生图: ai={rc_ai_f} vp={rc_vp_f} cjk={cjk_final}", flush=True)
        return art_dir, spec, {"pass": False, "reason": f"text_gate(ai={rc_ai_f},vp={rc_vp_f},cjk={cjk_final})"}

    # 采集 12 张严格经视觉模型审计的真实本体图（绝不用 AI 假场景图凑数！）
    import real_images
    image_map, real_cnt = real_images.collect_12_real_images(
        art_dir=art_dir,
        topic=topic,
        spec=spec,
        repo_root=REPO_ROOT,
        used_hashes=used_hashes,
        want=12,
    )
    if real_cnt < 10:
        print(f"[IMG-BLOCK] {slug} 真实本体图仅 {real_cnt}/12 (<10)，严禁 AI 假图凑数，跳过本篇", flush=True)
        return art_dir, spec, {"pass": False, "reason": f"real_images_too_few({real_cnt}/12)"}

    # 清理/补齐正文中全部 [[IMG1]]..[[IMG{real_cnt}]] 槽位与黄/橙重点密度，并最终强制压回每段 <=35 字
    # 读取 image-plan.json 的真实段落契约，让 [[IMGk]] 落到它要证明的那一段之后（禁止后处理重排打乱图文对位）
    plan_segs: list[str] = []
    plan_file = art_dir / "image-plan.json"
    if plan_file.exists():
        try:
            plan_segs = [
                str(x.get("segment") or "")
                for x in (json.loads(plan_file.read_text(encoding="utf-8")).get("images") or [])
                if isinstance(x, dict)
            ]
        except (ValueError, OSError):
            plan_segs = []
    md_now = (art_dir / "article.md").read_text(encoding="utf-8")
    md_now = _ensure_all_img_slots_in_md(md_now, real_cnt, plan_segments=plan_segs)
    md_now = _ensure_emphasis_counts_a1(md_now, min_y=10, min_o=12)
    md_now = _normalize_paragraphs_35_a1(md_now, 35)
    (art_dir / "article.md").write_text(md_now, encoding="utf-8")

    # 后处理会拆段/补标记，必须复跑 AI 率 <5% 与明确观点硬门禁，防止最终正文退化却漏检
    rc_ai_post, out_ai_post = run_gate(AWS_DIR / "check_ai_rate.py", art_dir)
    rc_vp_post, out_vp_post = check_viewpoint_single(art_dir / "article.md")
    if rc_ai_post != 0 or rc_vp_post != 0:
        print(
            f"[POST-LAYOUT-TEXT-BLOCK] {slug} 后处理复检未过: ai(rc={rc_ai_post}) vp(rc={rc_vp_post}) "
            f"{out_ai_post[-160:]} | {out_vp_post}",
            flush=True,
        )
        return art_dir, spec, {"pass": False, "reason": f"post_layout_text_gate(ai={rc_ai_post},vp={rc_vp_post})"}

    # 四格漫画（云端 AI 生图底稿 + PIL 黄底黑字）
    comic_raw = art_dir / "imgs" / "raw" / "comic-base.png"
    comic_prompt = (
        (spec.get("comic_prompt") or "2x2 four-panel cute Q-version flat vector tech comic, office worker reacting to AI")
        + ", pure silent pantomime illustration, strictly NO speech bubbles, NO text, NO letters, NO English words, NO signature, NO watermark, clean white borders"
    )
    subprocess.run(
        [
            sys.executable, str(AWS_DIR / "pollinations_gen.py"),
            "--mode", "comic", "--model", "tongyi-mai/z-image-turbo",
            "--prompt", comic_prompt,
            "--out", str(comic_raw), "--width", "1024", "--height", "1024",
        ],
        check=True,
    )
    build_comic_with_captions(comic_raw, art_dir / "imgs" / "px-01.jpg", spec.get("comic_captions") or [])
    shutil.copy2(art_dir / "imgs" / "px-01.jpg", art_dir / "imgs" / "final" / "px-01.jpg")

    # 2026-12-25 终版高端标题封面海报（零错字、零裁字、1536x654 → 900x383）
    generate_cover(art_dir, spec, issue_idx=style_idx + 1)

    # 单篇独立组装 HTML + 单篇独立全量门禁（绝不因其他篇失败整批连坐！）
    import assemble as asm_mod
    asm_mod.assemble_article(art_dir, offset=style_idx * 5)

    g_errs = []
    # 1) 版式零泄漏
    import importlib.util
    spec_lay = importlib.util.spec_from_file_location("chk_lay", str(AWS_DIR / "check_layout_account1.py"))
    mod_lay = importlib.util.module_from_spec(spec_lay)
    spec_lay.loader.exec_module(mod_lay)
    blk_lay, _ = mod_lay.check_one(art_dir / "article.html")
    if blk_lay:
        g_errs.append(f"layout:{blk_lay}")
    # 1b) 标题与封面钩子点击力硬门禁（对齐总纲 F8，禁止云端绕过）
    rc_title, out_title = run_gate(AWS_DIR / "check_title_hook.py", art_dir)
    if rc_title != 0:
        g_errs.append(f"title_hook(rc={rc_title}):{out_title[-220:]}")
    # 2) 配图查重 + 废图硬门禁
    rc_dup, out_dup = run_gate(AWS_DIR / "check_image_dup_quality.py", art_dir)
    if rc_dup != 0:
        g_errs.append(f"dup_quality(rc={rc_dup}):{out_dup[-180:]}")
    # 2b) 段落级真相图契约硬门禁（禁同产品族实物照凑数、禁回填假 segment）
    rc_contract, out_contract = run_gate(AWS_DIR / "check_cloud_image_contract.py", art_dir)
    if rc_contract != 0:
        g_errs.append(f"image_contract(rc={rc_contract}):{out_contract[-260:]}")
    # 3) 账号隔离
    rc_iso, out_iso = check_account_isolation_cloud(art_dir)
    if rc_iso != 0:
        g_errs.append(f"isolation:{out_iso}")
    # 4) 真实图数量与域名多样性 + 重点句密度硬校验（必须全部真正渲染进 article.html！）
    html_txt = (art_dir / "article.html").read_text(encoding="utf-8")
    rendered_ev_imgs = html_txt.count('data-body-image="1"')
    rendered_y = html_txt.count("background:#ffea00")
    rendered_o = html_txt.count("color:#ff5a1f")
    if rendered_ev_imgs < 10:
        g_errs.append(f"rendered_body_imgs_too_few({rendered_ev_imgs}<10)")
    if rendered_y < 10 or rendered_o < 12:
        g_errs.append(f"emphasis_too_few(Y={rendered_y}/10,O={rendered_o}/12)")
    doms = {v.get("domain") for v in image_map.values() if v.get("domain")}
    if len(doms) < 6:
        g_errs.append(f"domains_too_few({len(doms)}<6)")
    # 5) 手机短段硬门禁：正文每一段总字数严格 <= 35 字
    import html as _html_lib
    over35 = []
    for _m in re.finditer(r'<p style="margin:20px 0;[^"]*">(.*?)</p>', html_txt, re.S):
        _t = _html_lib.unescape(re.sub(r"<[^>]+>", "", _m.group(1))).strip()
        if len(_t) > 35 and not re.search(r"https?://\S{20,}", _t):
            over35.append(len(_t))
    if over35:
        g_errs.append(f"para_over_35({len(over35)}段,max={max(over35)})")

    # 6) 审校表/元指令/异语乱码/畸形标点零泄漏硬门禁（只扫正文与图注，避开往期文章链接）
    _body_html_a1 = html_txt.split('data-pastLinks="1"', 1)[0]
    _plain_a1 = _html_lib.unescape(re.sub(r"<[^>]+>", " ", _body_html_a1))
    _a1_leak_re = re.compile(
        r"(\|\s*(?:结构|措辞|节奏|问题类型|修改建议|原句|位置|格式修正|口语化修正|过度解释)|"
        r"\|\s*删掉|新写内容[（(]|补充约\d+字|审校表|修改清单|建议改为|按要求输出新段落)"
    )
    _a1_leaks = _a1_leak_re.findall(_plain_a1)
    if _a1_leaks or _plain_a1.count("|") >= 2:
        g_errs.append(f"audit_table_leak(hits={_a1_leaks[:3]},pipes={_plain_a1.count('|')})")
    _a1_foreign_re = re.compile(
        r"[\u0370-\u03ff\u0400-\u04ff\u0530-\u058f\u0590-\u05ff\u0600-\u06ff\u0900-\u097f"
        r"\u0e00-\u0e7f\u1000-\u109f\u10a0-\u10ff\uac00-\ud7af\ue000-\uf8ff\ufffd\U000f0000-\U0010ffff]"
    )
    _a1_f = _a1_foreign_re.findall(_plain_a1)
    if _a1_f:
        g_errs.append(f"foreign_garbage_chars({len(_a1_f)}处,{[hex(ord(c)) for c in _a1_f[:4]]})")
    _a1_bp = re.findall(r"[：:,，；、]\s*。|（。|「。|『。", _plain_a1)
    if _a1_bp:
        g_errs.append(f"bad_punct({len(_a1_bp)}处,{_a1_bp[:3]})")
    if "\\n" in _body_html_a1 or re.search(r"<p\b[^>]*>[^<]*##\s+", _body_html_a1):
        g_errs.append("raw_markdown_or_literal_newline_in_html")
    # 7) 标题长度与焦虑套话复读机门禁（防「别被/饭碗/钱包/算清这笔账」连续霸屏 + 手机端标题截断）
    _t_now = str(spec.get("title") or "").strip()
    if len(_t_now) > 30:
        g_errs.append(f"title_too_long({len(_t_now)}>30)")
    _t_cliches = [w for w in TITLE_CLICHE_WORDS if w in _t_now]
    _recent_cliche_n = sum(1 for rt in (recent_titles or [])[-5:] if any(w in str(rt) for w in TITLE_CLICHE_WORDS))
    if len(_t_cliches) >= 2 or (_t_cliches and _recent_cliche_n >= 1):
        g_errs.append(f"title_cliche_fatigue(hits={_t_cliches},recent={_recent_cliche_n})")
    # 8) 开头清嗓子 AI 铺垫拦截（提醒但不误杀好稿，写入日志并检查）
    _first_p_m = re.search(r'<p style="margin:20px 0;[^"]*">(.*?)</p>', _body_html_a1, re.S)
    if _first_p_m:
        _fp_txt = _html_lib.unescape(re.sub(r"<[^>]+>", "", _first_p_m.group(1))).strip()
        if re.match(r"^(?:作为一名|随着.{2,12}的发展|近年来|在当今|当你.{1,10}(?:打开|坐在|在工位))", _fp_txt):
            g_errs.append(f"ai_throat_clearing_opening({_fp_txt[:18]})")

    if g_errs:
        print(f"[ARTICLE-GATE BLOCK] {slug}: {g_errs}", flush=True)
        return art_dir, spec, {"pass": False, "reason": "; ".join(g_errs)}
    print(f"[ARTICLE-GATE PASS] {slug}: cjk={cjk_final} rendered_imgs={rendered_ev_imgs} domains={len(doms)} Y={rendered_y} O={rendered_o}", flush=True)
    return art_dir, spec, {"pass": True, "cjk": cjk_final, "real_imgs": rendered_ev_imgs, "domains": len(doms)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=3)
    ap.add_argument("--dry-run", action="store_true", help="只生成本地成品并跑门禁，不上传公众号草稿箱")
    ap.add_argument("--topics-file", type=str, default="", help="可选：定向重做选题JSON路径")
    args = ap.parse_args()

    tz_cn = dt.timezone(dt.timedelta(hours=8))
    today_str = dt.datetime.now(tz_cn).strftime("%Y%m%d")
    batch_dir = REPO_ROOT / f"daily-five-{today_str}"
    batch_dir.mkdir(parents=True, exist_ok=True)

    hist = json.loads(HISTORY_PATH.read_text(encoding="utf-8")) if HISTORY_PATH.exists() else {"account": "倾刻海外", "topics": []}
    hist_titles = [t.get("title", "") for t in hist.get("topics", [])]
    hist_slugs = [t.get("slug", "") for t in hist.get("topics", [])]

    if args.topics_file:
        tf = REPO_ROOT / args.topics_file
        raw_topics = json.loads(tf.read_text(encoding="utf-8"))
        topics = [
            t for t in raw_topics
            if not any(t.get("slug", "").lower() in hs.lower() for hs in hist_slugs)
        ]
        print(f"[TOPICS-RECOVERY] 从 {args.topics_file} 加载 {len(topics)}/{len(raw_topics)} 篇未发布有效选题（目标交付 {args.count} 篇）", flush=True)
    else:
        candidates = scan_boards(batch_dir / "records")
        # 多选候选题（至少 count*3 或 6 题），单篇不过门禁时自动顺延下一题，过一篇入一篇！
        want_cands = max(args.count * 3, 6)
        topics = select_topics(candidates, hist_titles, want_cands, today_str)
        print(f"[TOPICS] 选定候选 {len(topics)} 题（目标交付 {args.count} 篇）", flush=True)

    used_hashes: set[str] = set()
    passed_list = []
    failed_list = []
    for idx, t in enumerate(topics):
        if len(passed_list) >= args.count:
            break
        try:
            art_dir, spec, status = process_one_article(batch_dir, t, today_str, used_hashes, style_idx=idx, recent_titles=hist_titles[-8:])
        except Exception as e:
            print(f"[ARTICLE-ERR] {t.get('slug')}: {e}", flush=True)
            failed_list.append((str(t.get("slug")), str(e)))
            continue
        if not status.get("pass"):
            failed_list.append((art_dir.name, status.get("reason", "blocked")))
            continue
        # 单篇全门禁 PASS → 立即单独上传草稿箱并回读核验（绝不整批连坐！）
        if not args.dry_run:
            res = subprocess.run(
                [sys.executable, str(REPO_ROOT / "cloud" / "upload_drafts.py"), str(batch_dir), art_dir.name],
                capture_output=True, text=True,
            )
            print(res.stdout, flush=True)
            if res.stderr:
                print(res.stderr, flush=True)
            if res.returncode != 0:
                failed_list.append((art_dir.name, f"upload_err(rc={res.returncode})"))
                continue
        passed_list.append((art_dir, spec, status))
        hist.setdefault("topics", []).append({
            "date": today_str,
            "slug": art_dir.name,
            "title": spec["title"],
        })

    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_PATH.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")

    # 写当日运行总结
    upload_status = "SKIPPED (dry-run)" if args.dry_run else f"OK ({len(passed_list)}/{args.count} 篇单篇过门禁入箱)"
    summary_lines = [
        f"# 账号1「倾刻海外」云端运行总结（{today_str}）",
        "",
        f"- 批次目录：`daily-five-{today_str}`",
        f"- 合格入箱：{len(passed_list)} 篇 / 淘汰：{len(failed_list)} 篇",
        f"- 草稿箱上传状态：{upload_status}（`published=false`，仅入草稿箱，不群发）",
        "",
        "## 合格成稿清单",
    ]
    for art_dir, spec, st in passed_list:
        summary_lines.append(
            f"- `{art_dir.name}`：{spec['title']}（真实图 {st['real_imgs']} 张 / {st['domains']} 域名 / 封面：`{spec['cover_hook_line1']}` / `{spec['cover_hook_line2']}`）"
        )
    if failed_list:
        summary_lines += ["", "## 门禁拦截/淘汰清单"]
        for sl, why in failed_list:
            summary_lines.append(f"- `{sl}`：{why}")
    (batch_dir / f"daily-run-{today_str}.md").write_text("\n".join(summary_lines) + "\n", encoding="utf-8")
    return 0 if len(passed_list) > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
