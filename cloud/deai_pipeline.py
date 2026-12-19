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
import re
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WW_DIR = REPO_ROOT / "wechat-writer"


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


def _call_with_fallback(api_key: str, models: list[str], system_prompt: str, user_prompt: str, temperature: float) -> tuple[str, str]:
    last_err = ""
    for m in models:
        try:
            out = _chat(api_key, m, system_prompt, user_prompt, temperature=temperature)
            if out and len(out) > 80 and "more than your balance" not in out and "enter.pollinations.ai/top-up" not in out:
                return out, m
            last_err = f"{m}: balance/short"
        except Exception as e:
            last_err = f"{m}: {e}"
            time.sleep(1.5)
    raise RuntimeError(f"wechat-writer stage failed: {last_err}")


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


def run_five_stage_deai(md_text: str, topic: dict, api_key: str, log_path: Path | None = None) -> str:
    """执行 wechat-writer Step 05（去AI痕迹审校）→ Step 06（人工化润色与留白）→ Step 07（公众号发布审校）。"""
    if not api_key:
        return md_text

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
        "tencent/hy4-flash",
        "z-ai/glm-5.3-flash",
        "minimax/minimax-m3",
        "deepseek/deepseek-v4.1-flash-1017",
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
            )
            ok = all(tag in cand for tag in re.findall(r"\[\[(?:IMG\d+|COMIC)\]\]", sec))
            if ok and len(cand) >= int(len(sec) * 0.65):
                rewritten_secs.append(cand)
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

    # Step 07: 公众号发布审校记录（只检不覆写破坏文风）
    logs.append(f"## Step 07｜公众号发布审校标准已加载（{len(review)} 字），交由四项硬门禁脚本复核。\n")
    if log_path is not None:
        log_path.write_text("\n".join(logs), encoding="utf-8")
    return current
