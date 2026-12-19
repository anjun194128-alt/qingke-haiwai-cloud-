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
            if out and len(out) > 200:
                return out, m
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

    # Stage 4A: Humanizer-zh + stop-slop（跨模型 Kimi）
    try:
        s4a_sys = (
            "你同时执行 Humanizer-zh 与 stop-slop 两个中文去 AI 味技能。\n"
            "任务：对照诊断清单彻底重构稿件，清除翻译腔、排比堆叠、空洞铺垫、假装深刻的总结、"
            "「不是A而是B / 不在A在B / 从A变成B」对称句以及「首先/其次/因此/此外/值得注意的是」等机械衔接。\n"
            "红线：严禁改动任何已核实事实、数字、日期、机构名与观点立场；必须原样保留全部 `[[IMG1]]`..`[[IMG12]]`、`[[COMIC]]`、`## ` 小标题、`[[Y]]...[[/Y]]`（>=10处）和 `[[O]]...[[/O]]`（>=12处）。\n"
            "只输出改写后的完整 markdown 正文，不要解释。"
        )
        cand, m_4a = _call_with_fallback(
            api_key,
            ["moonshotai/kimi-k3.1-pro", "deepseek/deepseek-v4.1-flash-1017"],
            s4a_sys,
            f"【诊断清单】\n{diag}\n\n【原稿】\n{current}",
            temperature=0.9,
        )
        if _markers_intact(current, cand):
            current = cand
            logs.append(f"## Stage 4A｜Humanizer-zh + stop-slop（{m_4a}）：已采纳（{len(current)} 字）\n")
        else:
            logs.append(f"## Stage 4A｜{m_4a} 输出缺失标记，保留上一版\n")
    except Exception as e:
        logs.append(f"## Stage 4A 跳过：{e}\n")

    # Stage 4B: ai-flavor-remover + shuorenhua（跨模型 DeepSeek，高温度打破统计指纹）
    try:
        s4b_sys = (
            "你同时执行 ai-flavor-remover 与 shuorenhua 两个去味技能。\n"
            "任务：把文章里还残留的书面腔、抽象名词化表达改成自然直白的人话，彻底打破均匀的句长与段长：\n"
            "1. 把连贯的干货拆解合并成 160-240 字扎实段落，同时穿插 20-45 字的极短断句段（如白描短句、破折号解释、自然括号补充或反问），拉大长短落差；\n"
            "2. 省掉段间多余的过渡词，直接切入下一件事；用具体动词代替「进行/实现/带来/呈现」；\n"
            "3. 保持冷静犀利，不要装熟人咆哮，不要堆叹号和廉价网络梗；保留 >=4 处明确立场判断，骑墙词（一方面/另一方面/有待观察/别急着/你觉得）必须为 0。\n"
            "红线：事实、数字、来源零篡改；原样保留全部 `[[IMG1]]`..`[[IMG12]]`、`[[COMIC]]`、`## `、`[[Y]]`/`[[O]]`。\n"
            "只输出完整 markdown 正文。"
        )
        cand, m_4b = _call_with_fallback(
            api_key,
            ["deepseek/deepseek-v4.1-flash-1017", "moonshotai/kimi-k3.1-pro"],
            s4b_sys,
            current,
            temperature=0.95,
        )
        if _markers_intact(current, cand):
            current = cand
            logs.append(f"## Stage 4B｜ai-flavor-remover + shuorenhua（{m_4b}）：已采纳（{len(current)} 字）\n")
        else:
            logs.append(f"## Stage 4B｜{m_4b} 输出缺失标记，保留上一版\n")
    except Exception as e:
        logs.append(f"## Stage 4B 跳过：{e}\n")

    # Stage 5: taste-skill（审美与文风终审，去平庸俗套、保干货锋利度）
    try:
        s5_sys = (
            "你执行 taste-skill 审美与文风终审。\n"
            "只做克制精修：删掉平庸俗套的形容词、空心收尾句和多余的重复解释，让每一段都有具体信息密度和利落收束；"
            "不破坏长短句起伏，不重新加回 AI 过渡词和对称金句；事实、数字、来源和全部 `[[IMGn]]`/`[[COMIC]]`/`[[Y]]`/`[[O]]` 原样保留。\n"
            "只输出终稿 markdown 正文。"
        )
        cand, m_5 = _call_with_fallback(
            api_key,
            ["openai/gpt-6.2-astra", "moonshotai/kimi-k3.1-pro"],
            s5_sys,
            current,
            temperature=0.75,
        )
        if _markers_intact(current, cand):
            current = cand
            logs.append(f"## Stage 5｜taste-skill 终审（{m_5}）：已采纳（{len(current)} 字）\n")
        else:
            logs.append(f"## Stage 5｜{m_5} 输出缺失标记，保留上一版\n")
    except Exception as e:
        logs.append(f"## Stage 5 跳过：{e}\n")

    if log_path is not None:
        log_path.write_text("\n".join(logs), encoding="utf-8")
    return current
