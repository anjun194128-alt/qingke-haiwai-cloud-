# -*- coding: utf-8 -*-
"""
cloud/deai_pipeline.py — 账号1「倾刻海外」wechat-writer 七步写作与去 AI 味自动化引擎

动态加载仓库内 wechat-writer/ 全部规范与文风知识库：
  - Step 01-02：persona.md + writing-style.md + references/{samples,vocabulary}.md（人设与文风指纹）
  - Step 03-04：storytelling.md + headline.md（先定观点 + 动态叙事初稿，由 run_daily_5.py 调用）
  - Step 05：anti-ai.md + vocabulary.md（去 AI 痕迹逐段审校，查模板/对仗/过度解释/虚假情绪）
  - Step 06：persona.md + writing-style.md + samples.md（分段异构模型人工化润色与留白，零机械金句）
  - Step 07：review.md（公众号发布终审与标记完整性校验）
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WW_DIR = REPO_ROOT / "wechat-writer"

GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-flash-latest",
]
_DEAD_GEMINI: dict[str, float] = {}


def _get_gemini_key() -> str:
    k = os.environ.get("GEMINI_API_KEY", "").strip()
    if k:
        return k
    env_file = REPO_ROOT / "aws.env"
    if env_file.exists():
        for ln in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = ln.strip()
            if s and not s.startswith("#") and "=" in s:
                ek, ev = s.split("=", 1)
                if ek.strip() == "GEMINI_API_KEY":
                    return ev.strip().strip('"').strip("'")
    return ""


def _chat_gemini(gemini_key: str, model: str, system_prompt: str, user_prompt: str, temperature: float = 0.85,
                 expect_json: bool = False, max_output_tokens: int = 16384) -> str:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gemini_key}"
    gen_cfg: dict = {"temperature": temperature, "maxOutputTokens": max_output_tokens}
    if expect_json and not model.startswith("gemma"):
        gen_cfg["responseMimeType"] = "application/json"

    def _post(cfg: dict) -> str:
        if model.startswith("gemma"):
            payload = {
                "contents": [{"role": "user", "parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]}],
                "generationConfig": cfg,
            }
        else:
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": cfg,
            }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "qingke-wechat-writer/2.0"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=28) as r:
            obj = json.loads(r.read().decode("utf-8"))
            parts = obj["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()

    try:
        return _post(gen_cfg)
    except Exception as e:  # noqa: BLE001
        # 部分模型不接受 16384，自动降级到 8192
        if getattr(e, "code", None) == 400 and max_output_tokens != 8192:
            gen_cfg["maxOutputTokens"] = 8192
            return _post(gen_cfg)
        raise


def _read_ww(rel: str) -> str:
    p = WW_DIR / rel
    return p.read_text(encoding="utf-8").strip() if p.exists() else ""


def build_pre_write_context() -> str:
    """加载 Step 01-04 所需人设、文风指纹、去 AI 味十条指令、叙事技巧、标题规则与范本。"""
    parts = [
        _read_ww("persona.md"),
        _read_ww("writing-style.md"),
        _read_ww("anti-ai.md"),
        _read_ww("storytelling.md"),
        _read_ww("headline.md"),
        _read_ww("references/samples.md"),
        _read_ww("references/vocabulary.md"),
    ]
    return "\n\n".join(p for p in parts if p)


PROMPT_ENHANCER_RULES = build_pre_write_context()


def _chat(api_key: str, model: str, system_prompt: str, user_prompt: str, temperature: float = 0.85) -> str:
    payload = {
        "model": model,
        "temperature": temperature,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    req = urllib.request.Request(
        "https://gen.pollinations.ai/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "qingke-wechat-writer/2.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read().decode("utf-8"))["choices"][0]["message"]["content"].strip()


def _any_text_channel_ready() -> bool:
    """任一文本通道凭证就位即允许进入去 AI 审校（不再只认 Pollinations Key）。"""
    if _get_gemini_key():
        return True
    for name in ("CLOUDFLARE_API_TOKEN", "MODELSCOPE_API_KEY", "MODELSCOPE_SDK_TOKEN", "ZHIPU_API_KEY", "POLLINATIONS_API_KEY"):
        if os.environ.get(name, "").strip():
            return True
    return False


def _call_with_fallback(api_key: str, models: list[str], system_prompt: str, user_prompt: str, temperature: float,
                        max_tokens: int = 4096) -> tuple[str, str]:
    """与 run_daily_5.call_llm 共用备用队列：Gemini → Workers AI → 魔搭 → Pollinations。"""
    last_err = ""
    # 1. 优先走 Google Gemini 免费 API（带冷却，429/503 不再反复卡死）
    gkey = _get_gemini_key()
    if gkey:
        g_list = [m for m in models if m.startswith(("gemini-", "gemma-"))] or GEMINI_MODELS
        for gm in g_list:
            if _DEAD_GEMINI.get(gm, 0) > time.time():
                continue
            try:
                out = _chat_gemini(gkey, gm, system_prompt, user_prompt, temperature=temperature)
                if out and len(out) > 60:
                    return out, f"gemini:{gm}"
            except Exception as e:
                last_err = f"gemini:{gm}: {e}"
                if "429" in str(e):
                    _DEAD_GEMINI[gm] = time.time() + 180
                elif any(x in str(e) for x in ("503", "500", "timed out", "404")):
                    _DEAD_GEMINI[gm] = time.time() + 300
                time.sleep(0.3)
    # 2. 统一备用文本队列（延迟导入避免与 run_daily_5 循环引用）
    try:
        from run_daily_5 import call_backup_queue
        out, via = call_backup_queue(system_prompt, user_prompt, expect_json=False,
                                     temperature=temperature, max_tokens=max_tokens)
        if out and len(out) > 60:
            return out, f"queue:{via}"
        last_err = f"queue:{via}: short output ({len(out)} chars)"
    except Exception as e:
        last_err = f"backup_queue: {e}"
    raise RuntimeError(f"wechat-writer stage failed: {last_err}")


AUDIT_LEAK_RE = re.compile(
    r"(\|\s*(?:结构|措辞|节奏|问题类型|修改建议|原句|位置|格式修正|口语化修正|过度解释)|"
    r"\|\s*删掉|建议改为|修改建议|按要求输出新段落|审校清单|审校意见|修改清单)"
)
META_PREFIX_LINE_RE = re.compile(
    r"^(?:(?:新写内容|补充内容|新增段落|润色后正文|改写后正文|精修后正文|修订后正文|审校后正文|第[一二三四五六七]阶段|阶段\s*0?[1-7]).*[:：]?\s*|"
    r"(?:以下是|下面(?:是|为))(?:.*?(?:清单|表格|改写|润色|段落|修改|正文|建议|内容).*|.*[:：]\s*))$"
)
FOREIGN_GARBAGE_RE = re.compile(
    r"[\u0370-\u03ff\u0400-\u04ff\u0530-\u058f\u0590-\u05ff\u0600-\u06ff\u0900-\u097f"
    r"\u0e00-\u0e7f\u1000-\u109f\u10a0-\u10ff\uac00-\ud7af\ue000-\uf8ff\ufffd\U000f0000-\U0010ffff]+"
)


def _strip_foreign_garbage(text: str) -> str:
    """剔除免费大模型偶发吐出的希腊/缅甸/亚美尼亚/西里尔/私用区等异语乱码 token。"""
    return FOREIGN_GARBAGE_RE.sub("", str(text or ""))


def _is_audit_table_leak(text: str) -> bool:
    if not text:
        return True
    if AUDIT_LEAK_RE.search(text):
        return True
    if any(ln.count("|") >= 2 for ln in text.splitlines()) or text.count("|") >= 3:
        return True
    return False


def _sanitize_llm_prose(text: str) -> str:
    out_lines = []
    for ln in str(text or "").splitlines():
        s = _strip_foreign_garbage(ln).strip()
        if not s:
            out_lines.append("")
            continue
        if META_PREFIX_LINE_RE.match(s) or re.match(r"^新写内容[（(].*[)）][:：]?$", s):
            continue
        if s.count("|") >= 2 or AUDIT_LEAK_RE.search(s):
            continue
        out_lines.append(s)
    return "\n".join(out_lines).strip()


def _parse_json_lenient_d(raw: str) -> dict:
    s = re.sub(r"<think>.*?</think>", "", str(raw or ""), flags=re.S).strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I).strip()
    i = s.find("{")
    if i < 0:
        raise ValueError("no json start")
    j = s.rfind("}")
    cand = s[i:j + 1] if j > i else s[i:]
    for attempt in (cand, re.sub(r",\s*([}\]])", r"\1", cand)):
        try:
            obj = json.loads(attempt, strict=False)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    obj, _ = json.JSONDecoder(strict=False).raw_decode(s[i:])
    if not isinstance(obj, dict):
        raise ValueError("not dict")
    return obj


def _markers_intact(original: str, candidate: str) -> bool:
    if len(candidate) < 1100:
        return False
    for i in range(1, 13):
        tag = f"[[IMG{i}]]"
        if tag in original and tag not in candidate:
            return False
    if "[[COMIC]]" in original and "[[COMIC]]" not in candidate:
        return False
    if len(re.findall(r"\[\[Y\]\]", candidate)) < 8 or len(re.findall(r"\[\[O\]\]", candidate)) < 10:
        return False
    return True


def build_viewpoint_outline(topic: dict, api_key: str, out_path: Path | None = None) -> str:
    """Step 03【构建文章观点】：动笔前独立形成 3 个核心判断、1 条站队结论与动态叙事切口。"""
    if not _any_text_channel_ready():
        return ""
    persona = _read_ww("persona.md")
    story = _read_ww("storytelling.md")
    sys_p = (
        "你执行 wechat-writer Step 03【构建文章观点】。\n"
        f"{persona}\n\n{story}\n\n"
        "现在不要写正文！请只围绕这个选题输出一份精炼的《观点与叙事策划单》（300字以内）：\n"
        "1. 核心独立判断（3 条，每条必须落到具体商业账/技术机制/国内落点，绝不和稀泥）；\n"
        "2. 明确站队结论（1 句）；\n"
        "3. 最适合本篇的动态叙事切口（从 5 类中选 1 种，严禁套用“提出问题-分析问题-总结升华”固定模子）；\n"
        "4. 本文必须拆透的 2 项硬干货要点。"
    )
    try:
        plan, m = _call_with_fallback(
            api_key,
            ["deepseek/deepseek-v4.1-flash-1017", "tencent/hy4-flash", "z-ai/glm-5.3-flash"],
            sys_p,
            json.dumps(topic, ensure_ascii=False, indent=2),
            temperature=0.6,
        )
        if out_path is not None:
            out_path.write_text(f"# Step 03 观点与叙事策划（{m}）\n\n{plan}\n", encoding="utf-8")
        return plan
    except Exception:
        return ""


def run_publish_review(title: str, md_text: str, api_key: str, recent_titles: list[str] | None = None, style_idx: int = 0) -> tuple[str, str, str]:
    """Step 07【公众号发布审校】：专门优化标题（限长去套路）、开头与结尾，并校验 1800-2000 字与标记完整性。"""
    if not _any_text_channel_ready():
        return title, md_text, "skipped"
    headline_rule = _read_ww("headline.md")
    review_rule = _read_ww("review.md")
    hl_styles = [
        "直陈述硬事实+核心数字",
        "反常识反差",
        "具体业务/工作场景",
        "实测/对比结果",
        "精准悬念提问",
    ]
    chosen_hl = hl_styles[style_idx % len(hl_styles)]
    recent_str = "；".join((recent_titles or [])[-5:]) or "（暂无）"
    sys_p = (
        "你执行 wechat-writer Step 07【公众号发布审校】。\n"
        f"{headline_rule}\n\n{review_rule}\n\n"
        "任务：审校下面这篇文章的标题、开头前两段与结尾段（中段只删明显重复废话、不重做破坏原节奏），确保：\n"
        f"1. 标题严格 **16–26 字**（绝不超过 28 字），采用【{chosen_hl}】风格，**严禁**出现「别被/别跟风/饭碗/钱包/韭菜/冤大头/算清这笔账/这笔账」等焦虑套话，避开近 5 篇句式（{recent_str}）；\n"
        "2. 开头零铺垫直切具体数字/事实/冲突（严禁「作为一名…观察者」「当你…打开」「近年来」「随着…」开场），结尾有明确站队与可执行动作、无强行升华；\n"
        "3. 纯中文严格控制在 1800-2000 字（若偏长则精简冗余解释）；\n"
        "4. 原样保留所有 `[[IMG1]]`..`[[IMG12]]`、`[[COMIC]]`、`## `、`[[Y]]...[[/Y]]`、`[[O]]...[[/O]]`。\n"
        "返回严格 JSON：{\"title\": \"审校后正式标题\", \"article_md\": \"审校后完整markdown正文\", \"notes\": \"一句话审校说明\"}"
    )
    try:
        raw, m = _call_with_fallback(
            api_key,
            ["z-ai/glm-5.3-flash", "tencent/hy4-flash", "deepseek/deepseek-v4.1-flash-1017"],
            sys_p,
            f"原标题：{title}\n\n待发布审校正文：\n{md_text}",
            temperature=0.55,
            max_tokens=8192,
        )
        raw_clean = re.sub(r"^```[a-zA-Z]*\n|\n```$", "", raw.strip()).strip()
        obj = _parse_json_lenient_d(raw_clean)
        new_title = _strip_foreign_garbage((obj.get("title") or title).strip()).replace("|", "").replace("\n", " ").strip()
        if not new_title or _is_audit_table_leak(new_title):
            new_title = title
        new_md_raw = (obj.get("article_md") or "").strip()
        if _is_audit_table_leak(new_md_raw):
            return new_title, md_text, f"{m}: 正文含审校表/元指令泄漏，保留 Step 06 版"
        new_md = _sanitize_llm_prose(new_md_raw)
        notes = _strip_foreign_garbage((obj.get("notes") or f"reviewed by {m}").strip())
        if _markers_intact(md_text, new_md):
            return new_title, new_md, f"{m}: {notes}"
        return new_title, md_text, f"{m}: 标题已审校，正文因标记保护保留 Step 06 版"
    except Exception as e:
        return title, md_text, f"Step 07 降级保留 Step 06 版: {e}"


def run_five_stage_deai(md_text: str, topic: dict, api_key: str, log_path: Path | None = None, title: str = "",
                        recent_titles: list[str] | None = None, style_idx: int = 0) -> tuple[str, str]:
    """执行 wechat-writer Step 05（去AI痕迹审校）→ Step 06（人工化润色与留白）→ Step 07（公众号发布审校）。"""
    if not _any_text_channel_ready():
        return (title or str(topic.get("event") or "")), md_text

    anti_ai = _read_ww("anti-ai.md")
    vocab = _read_ww("references/vocabulary.md")
    persona = _read_ww("persona.md")
    style = _read_ww("writing-style.md")
    samples = _read_ww("references/samples.md")
    review = _read_ww("review.md")

    logs = [f"# wechat-writer 七步工作流审校日志（{topic.get('slug', '')}）\n"]
    current = md_text.strip()

    # Step 05: 去 AI 痕迹审校（查模板词、对称句、过度解释、虚假情绪、机械节奏）
    try:
        s5_sys = (
            "你执行 wechat-writer Step 05【去 AI 痕迹审校】。\n"
            "严格依据以下规则逐段排查问题，只输出简明逐条整改清单（不超过 10 条）：\n\n"
            f"{anti_ai}\n\n{vocab}"
        )
        diag, m_diag = _call_with_fallback(
            api_key,
            ["deepseek/deepseek-v4.1-flash-1017", "tencent/hy4-flash", "z-ai/glm-5.3-flash"],
            s5_sys,
            current,
            temperature=0.3,
        )
        logs.append(f"## Step 05｜去 AI 痕迹审校（{m_diag}）\n{diag}\n")
    except Exception as e:
        diag = "重点清除模板词、对称句、过度解释、虚假情绪和机械过渡。"
        logs.append(f"## Step 05｜审校降级：{e}\n")

    # Step 06: 人工化润色（按人设与文风指纹，分段异构模型自然改写，注重留白与思考过程，不编造经历）
    hybrid_models = [
        "gemini-3.5-flash-lite",
        "gemma-4-31b-it",
        "gemini-3.5-flash",
        "gemini-flash-latest",
        "tencent/hy4-flash",
        "z-ai/glm-5.3-flash",
        "minimax/minimax-m3",
    ]
    s6_sys = (
        "你执行 wechat-writer Step 06【人工化润色】。\n"
        f"{persona}\n\n{style}\n\n{samples}\n\n"
        "执行要求：\n"
        "1. 对照审校清单改写本节，删掉同义反复的过度解释，适当留白，呈现真实的思考推进过程；\n"
        "2. 严禁编造个人经历、人物案例、数据和事实；所有已核实数字、日期、机构名与观点立场原样保留；\n"
        "3. 严禁「长段后硬接一句单行金句」的机械循环，严禁「不是A而是B / 不仅…更是… / 从A变成B」；\n"
        "4. 原样保留本节所有的 `[[IMGn]]`、`[[COMIC]]`、`## `、`[[Y]]...[[/Y]]`、`[[O]]...[[/O]]`；\n"
        "5. 只输出润色后的本节正文，不要前言或解释。"
    )
    sections = [s.strip() for s in re.split(r"(?=^## )", current, flags=re.M) if s.strip()]
    rewritten_secs = []
    used_models = []
    for idx, sec in enumerate(sections):
        rot = hybrid_models[idx % len(hybrid_models):] + hybrid_models[:idx % len(hybrid_models)]
        try:
            cand, chosen = _call_with_fallback(
                api_key,
                rot,
                s6_sys,
                f"【审校要点】\n{diag}\n\n【待润色本节】\n{sec}",
                temperature=0.92,
                max_tokens=8192,
            )
            ok = all(tag in cand for tag in re.findall(r"\[\[(?:IMG\d+|COMIC)\]\]", sec))
            if _is_audit_table_leak(cand):
                rewritten_secs.append(sec)
                used_models.append(f"sec{idx}=leak_guard")
            else:
                cand_clean = _sanitize_llm_prose(cand)
                ok_c = all(tag in cand_clean for tag in re.findall(r"\[\[(?:IMG\d+|COMIC)\]\]", sec))
                if ok_c and len(cand_clean) >= int(len(sec) * 0.65):
                    rewritten_secs.append(cand_clean)
                    used_models.append(f"sec{idx}={chosen}")
                else:
                    rewritten_secs.append(sec)
                    used_models.append(f"sec{idx}=keep")
        except Exception:
            rewritten_secs.append(sec)
            used_models.append(f"sec{idx}=err")

    merged = "\n\n".join(rewritten_secs)
    if _markers_intact(current, merged):
        current = merged
        logs.append(f"## Step 06｜人工化润色与留白（{', '.join(used_models)}）：已采纳（{len(current)} 字）\n")
    else:
        logs.append(f"## Step 06｜标记校验未通过，保留上一版（{', '.join(used_models)}）\n")

    # Step 07: 公众号发布审校（独立优化标题、开头、结尾与字数/排版合规）
    final_title, current, s7_note = run_publish_review(
        title or topic.get("event", ""), current, api_key,
        recent_titles=recent_titles, style_idx=style_idx,
    )
    logs.append(f"## Step 07｜公众号发布审校：{s7_note}\n")
    if log_path is not None:
        log_path.write_text("\n".join(logs), encoding="utf-8")
    return final_title, current
