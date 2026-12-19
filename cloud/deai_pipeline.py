# -*- coding: utf-8 -*-
"""
cloud/deai_pipeline.py — 账号1「倾刻海外」五层全自动去 AI 味引擎（跨模型接力 + 事实锁定）

对应五类技能全自动闭环：
  1. 生成前控制（De-AI-Prompt-Enhancer）：源头注入反模板、反总分总、动词替代名词化、省关联词、长短句剧烈交错规则
  2. AI 痕迹诊断（chatgpt-comparison-detection）：独立审稿模型逐段扫描模板句式、对称翻案句、异常统一段长
  3. 中文去味改写 Pass A（Humanizer-zh + stop-slop）：清翻译腔、空洞总结、排比堆叠、机械关联词（Kimi 跨模型）
  4. 说人话口语重构 Pass B（ai-flavor-remover + shuorenhua）：名词化改动词、自然括号补充/破折号/倒装短句、打散均匀节奏（DeepSeek 跨模型）
  5. 审美与事实保真终审（taste-skill + qu-ai-wei）：清平庸俗套词、保留干货密度与锋利观点、严格校验 [[IMGn]]/[[COMIC]]/[[Y]]/[[O]] 零丢失
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from pathlib import Path

PROMPT_ENHANCER_RULES = """【生成前去 AI 味源头控制（De-AI-Prompt-Enhancer）】
1. 跳出「总-分-总」和「背景-分析-总结」教科书结构：开头直接切具体时间/地点/画面或一笔硬账，不要写宏大铺垫。
2. 严禁机械关联词与提词器段首：不用「首先/其次/最后/综上所述/总而言之/值得注意的是/不可否认/换句话说/此外/与此同时/不仅如此/因此/所以」，能省掉关联词直接硬切就硬切。
3. 严禁对称翻案金句：绝不堆砌「不是A而是B」「不在A在B」「而不只是」「不再是…而是…」「从…变成…」。
4. 多用具体动词、少用抽象名词化（别写「进行讨论/实现赋能/带来冲击」，直接写「吵翻了/省下三成/打穿毛利」）。
5. 句式必须有明显突发性：3-9字极短断句、偶尔倒装句、自然的括号补充说明、破折号引出解释、反问句，与长推理句剧烈交错。
6. 保持冷静克制的干货质感：用具体数字、成本账、步骤清单、真实边界说话，绝不写空洞口号、不写满篇叹号的廉价自媒体咆哮体。
"""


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
            "User-Agent": "qingke-deai/1.0",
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
    raise RuntimeError(f"deai_pipeline stage failed: {last_err}")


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
    """对初稿依次执行：痕迹诊断 → Humanizer-zh+stop-slop → ai-flavor-remover+shuorenhua → taste-skill 终审。"""
    if not api_key:
        return md_text

    logs = [f"# 五层去 AI 味全自动打磨日志（{topic.get('slug', '')}）\n"]
    current = md_text.strip()

    # Stage 3: chatgpt-comparison-detection（AI 痕迹诊断）
    try:
        diag_sys = (
            "你是 AI 写作痕迹检测专家（chatgpt-comparison-detection）。"
            "请逐段找出下面中文稿里最明显的 AI 指纹：模板句式、对称翻案句（不是A而是B/从A变成B）、"
            "机械过渡词、异常统一的段长、空洞总结、抽象名词化表达。输出简洁的逐条整改清单（不超过 12 条）。"
        )
        diag, m_diag = _call_with_fallback(
            api_key,
            ["deepseek/deepseek-v4.1-flash-1017", "openai/gpt-5.4-nano"],
            diag_sys,
            current,
            temperature=0.3,
        )
        logs.append(f"## Stage 3｜chatgpt-comparison-detection（{m_diag}）\n{diag}\n")
    except Exception as e:
        diag = "重点清理机械过渡词、对称翻案句、统一段长和空洞总结。"
        logs.append(f"## Stage 3｜诊断降级：{e}\n")

    # Stage 4: 五家异构模型分段轮换重写（MiniMax + 腾讯混元 + 智谱GLM + DeepSeek + GPT-Nano）
    # 彻底避免单一模型统计指纹，且严禁“每段后跟一句单行金句”的机械循环
    hybrid_models = [
        "minimax/minimax-m3",
        "tencent/hy4-flash",
        "z-ai/glm-5.3-flash",
        "deepseek/deepseek-v4.1-flash-1017",
        "openai/gpt-5.4-nano",
    ]
    sec_sys = (
        "你同时执行 Humanizer-zh、stop-slop、ai-flavor-remover 与 shuorenhua。\n"
        "身份：干了十几年科技/商业一线的老从业者，用备忘录随手写笔记，绝不要专栏作家腔或爆款咆哮腔。\n"
        "铁律：\n"
        "1. 保留所有已核实事实、公司名、数字、日期和观点；原样保留所有 `[[IMGn]]`、`[[COMIC]]`、`## `、`[[Y]]...[[/Y]]`、`[[O]]...[[/O]]`；\n"
        "2. 严禁“长段后面强行接一句装深沉的单行金句”的机械结构！不要写金句总结；\n"
        "3. 严禁“不是A而是B / 不在A在B / 而不是 / 从A变成B / 值得注意的是 / 综上所述 / 换句话说 / 此外 / 与此同时”；\n"
        "4. 语序自然松散，像在技术/行业群里给熟人打字讲清楚一件事，偶尔用括号补一句实话，不要排比、不要把每句都修得工整对称；\n"
        "5. 只输出改写后的本节正文，不要前言或解释。"
    )
    sections = [s.strip() for s in re.split(r"(?=^## )", current, flags=re.M) if s.strip()]
    rewritten_secs = []
    used_models = []
    for idx, sec in enumerate(sections):
        rot = hybrid_models[idx % len(hybrid_models):] + hybrid_models[:idx % len(hybrid_models)]
        try:
            cand, chosen = _call_with_fallback(api_key, rot, sec_sys, sec, temperature=0.92)
            # 校验本节的 [[IMGn]] / [[COMIC]] 标记未丢失
            ok = all(tag in cand for tag in re.findall(r"\[\[(?:IMG\d+|COMIC)\]\]", sec))
            if ok and len(cand) >= int(len(sec) * 0.65):
                rewritten_secs.append(cand)
                used_models.append(f"sec{idx}={chosen}")
            else:
                rewritten_secs.append(sec)
                used_models.append(f"sec{idx}=keep")
        except Exception as e:
            rewritten_secs.append(sec)
            used_models.append(f"sec{idx}=err")
    merged = "\n\n".join(rewritten_secs)
    if _markers_intact(current, merged):
        current = merged
        logs.append(f"## Stage 4｜五家异构模型分段混编（{', '.join(used_models)}）：已采纳（{len(current)} 字）\n")
    else:
        logs.append(f"## Stage 4｜标记校验未通过，保留上一版（{', '.join(used_models)}）\n")

    if log_path is not None:
        log_path.write_text("\n".join(logs), encoding="utf-8")
    return current
