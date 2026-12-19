# -*- coding: utf-8 -*-
"""
check_ai_rate.py — 账号1「倾刻海外」手写原创与 AI 率硬门禁（目标 AI 率 < 5%）

2026-12-18 用户令（永久，最高优先级）：
  「去掉ai味 现在ai率太高了 我要手写原创的那种
    以后写文章的时候就要按照原创写，以后文章要ai率达到5%以下」

检测维度（基于中文 AIGC 检测器与人工审稿常见高权重信号，加权折算估算 AI 率 %）：
1. 机械单句分段（每段仅 1 句、字数 12–38 字的短行占比过高 —— 典型 AI 提词器节拍）
2. 句长均匀度过低（burstiness 缺乏：真手写长短句交错，标准差/均值 CV 应足够高）
3. AI 模板衔接与口头禅（翻译成人话、先把三件事讲清楚、总而言之、值得注意的是、不可否认、换句话说、一言以蔽之、某种程度上、从某种意义上、毋庸置疑、显而易见、归根结底、长远来看、拭目以待、不难发现、由此可见 等）
4. 机械排比与否定三连（不是A，不是B，而是C；第一，…第二，…第三，…；不仅…而且…甚至…）
5. 端架子金句与对称警句（决定…决定…；不是…而是… 高频复现；说白了/结论很简单/我的判断是 过度堆砌）
6. 过渡套话与空心总结段（这意味着、这说明、这就是为什么、换言之、综上所述）

判定标准：
- estimated_ai_rate < 5.0%  -> PASS
- estimated_ai_rate >= 5.0% -> BLOCK（退出码 2，不得出预览、不得入草稿箱）

用法：
    python .aws-article/check_ai_rate.py <batch_or_article_dir> [--json]
"""
from __future__ import annotations

import json
import math
import re
import statistics
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# 高权重 AI 味模板短语（每命中一次加对应权重）
AI_PHRASES: list[tuple[str, float]] = [
    ("翻译成人话", 2.2),
    ("先把三件事讲清楚", 3.0),
    ("先说结论", 1.5),
    ("值得注意的是", 2.0),
    ("不可否认", 2.0),
    ("毋庸置疑", 2.0),
    ("显而易见", 1.8),
    ("不难发现", 1.8),
    ("由此可见", 1.8),
    ("综上所述", 2.5),
    ("总而言之", 2.5),
    ("归根结底", 1.8),
    ("换句话说", 1.5),
    ("换言之", 1.8),
    ("一言以蔽之", 2.0),
    ("某种程度上", 1.5),
    ("从某种意义上", 2.0),
    ("长远来看", 1.6),
    ("拭目以待", 2.5),
    ("双刃剑", 2.0),
    ("不容小觑", 2.0),
    ("前所未有", 1.6),
    ("里程碑", 1.4),
    ("赋能", 2.0),
    ("闭环", 1.5),
    ("抓手", 2.0),
    ("底层逻辑", 2.0),
    ("降维打击", 1.8),
    ("护城河", 1.2),
    ("这就是为什么", 1.5),
    ("这意味着", 1.0),
    ("这说明", 1.0),
    ("让我们", 1.8),
    ("深刻改变", 1.8),
    ("重塑", 1.5),
    ("重构", 1.2),
    ("生态", 0.8),
    ("范式", 1.8),
    ("倒逼", 1.2),
    ("赛道", 1.2),
    ("痛点", 1.4),
    ("破局", 1.6),
]

# 常见 AI 结构正则
PAT_NOT_NOT_IS = re.compile(r"不是[^，。；！？\n]{1,16}[，,]\s*不是[^，。；！？\n]{1,16}[，,]\s*(?:而是|是)")
PAT_NOT_BUT = re.compile(r"不是[^，。；！？\n]{2,18}[，,]\s*(?:而是|是)[^，。；！？\n]{2,20}")
PAT_ENUM_123 = re.compile(r"第一[，,：:]|第二[，,：:]|第三[，,：:]")
PAT_PARALLEL_DECIDE = re.compile(r"决定[^，。；\n]{2,14}[，,][^，。；\n]{2,14}决定")
PAT_RHETORICAL_Q = re.compile(r"[^。\n]{2,20}？\s*(?:答案|其实|因为|原因|不是|很简单)")
PAT_TEMPLATE_LEAD = re.compile(r"^(?:说白了|结论很简单|我的判断是|我的做法是|本质就是|再说清楚一点|更关键的是|更重要的是|除此之外|与此同时|不仅如此)")
PAT_META_TAG = re.compile(r"\[\[/?[YO]\]\]")
PAT_IMG_TAG = re.compile(r"^\[\[(?:IMG\d+|COMIC)\]\]$")


def clean_body_paragraphs(md_text: str) -> list[str]:
    paras: list[str] = []
    for raw in md_text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            continue
        if line.startswith("<p class=\"caption\">") or line.startswith("!"):
            continue
        if PAT_IMG_TAG.match(line):
            continue
        line = PAT_META_TAG.sub("", line)
        line = re.sub(r"\[([^\]]+)\]\(https?://[^\s)]+\)", r"\1", line)
        line = re.sub(r"\*\*(.+?)\*\*", r"\1", line)
        line = line.strip()
        if len(line) >= 4:
            paras.append(line)
    return paras


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"[。！？!?]+", text)
    return [p.strip() for p in parts if len(p.strip()) >= 4]


def analyze_article(article_dir: Path) -> dict:
    md_path = article_dir / "article.md"
    raw_text = md_path.read_text(encoding="utf-8")
    paras = clean_body_paragraphs(raw_text)
    full_text = "\n".join(paras)
    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", full_text))

    score = 0.0
    findings: list[str] = []

    # 1. 机械单句分段检测
    one_sent_paras = 0
    for p in paras:
        sents = split_sentences(p)
        if len(sents) <= 1 and len(p) <= 45:
            one_sent_paras += 1
    one_sent_ratio = one_sent_paras / max(1, len(paras))
    if one_sent_ratio > 0.35:
        pen = min(22.0, (one_sent_ratio - 0.35) * 40.0)
        score += pen
        findings.append(
            f"机械单句分段占比 {one_sent_ratio:.0%}（{one_sent_paras}/{len(paras)} 段为单句短行，建议合并为自然段，压到 30% 以下）+{pen:.1f}%"
        )

    # 2. 平均段长过短检测（手写自然段通常 65-160 字，AI 提词器式分段常 <40 字）
    avg_para_len = sum(len(p) for p in paras) / max(1, len(paras))
    if avg_para_len < 55:
        pen = min(14.0, (55 - avg_para_len) * 0.45)
        score += pen
        findings.append(
            f"平均段长仅 {avg_para_len:.1f} 字（手写自然段应 >=60 字，当前偏碎）+{pen:.1f}%"
        )

    # 3. 句长变化度（burstiness）
    all_sents = split_sentences(full_text)
    sent_lens = [len(s) for s in all_sents]
    cv = 0.0
    if len(sent_lens) >= 8:
        mean_l = statistics.mean(sent_lens)
        std_l = statistics.pstdev(sent_lens)
        cv = std_l / max(1.0, mean_l)
        if cv < 0.38:
            pen = min(10.0, (0.38 - cv) * 45.0)
            score += pen
            findings.append(
                f"句长节奏过于均匀（变异系数 CV={cv:.2f} < 0.38，缺乏手写长短句起伏）+{pen:.1f}%"
            )

    # 4. AI 高频短语扫描
    phrase_hits = []
    for phrase, weight in AI_PHRASES:
        cnt = full_text.count(phrase)
        if cnt:
            # 轻度容忍极少数常用词（如“这意味着”1次），超出直接计分
            eff = cnt - 1 if (phrase in ("这意味着", "这说明", "生态") and cnt == 1) else cnt
            if eff > 0:
                add = weight * eff
                score += add
                phrase_hits.append(f"{phrase}×{cnt}")
    if phrase_hits:
        findings.append(f"AI 味模板词命中：{', '.join(phrase_hits)}")

    # 5. 结构性 AI 句式
    n_not_not = len(PAT_NOT_NOT_IS.findall(full_text))
    if n_not_not:
        pen = n_not_not * 3.0
        score += pen
        findings.append(f"否定三连排比（不是…不是…是/而是）{n_not_not} 处 +{pen:.1f}%")

    n_not_but = len(PAT_NOT_BUT.findall(full_text))
    if n_not_but > 2:
        pen = (n_not_but - 2) * 1.6
        score += pen
        findings.append(f"「不是…而是/是…」高频复现 {n_not_but} 处（上限 2）+{pen:.1f}%")

    n_enum = len(PAT_ENUM_123.findall(full_text))
    if n_enum >= 3:
        pen = 3.5
        score += pen
        findings.append(f"机械序号罗列（第一/第二/第三）{n_enum} 处 +{pen:.1f}%")

    n_dec = len(PAT_PARALLEL_DECIDE.findall(full_text))
    if n_dec:
        pen = n_dec * 2.5
        score += pen
        findings.append(f"对称警句（…决定…，…决定…）{n_dec} 处 +{pen:.1f}%")

    n_rq = len(PAT_RHETORICAL_Q.findall(full_text))
    if n_rq > 1:
        pen = (n_rq - 1) * 1.8
        score += pen
        findings.append(f"自问自答套路 {n_rq} 处 +{pen:.1f}%")

    lead_hits = [p[:12] for p in paras if PAT_TEMPLATE_LEAD.search(p)]
    if len(lead_hits) > 2:
        pen = (len(lead_hits) - 2) * 1.8
        score += pen
        findings.append(f"模板句首（说白了/我的判断是/结论很简单等）{len(lead_hits)} 处（上限 2）+{pen:.1f}%")

    # 6. 连续两段同句首（前 3 字相同）
    dup_starts = 0
    for i in range(1, len(paras)):
        if paras[i][:3] == paras[i - 1][:3]:
            dup_starts += 1
    if dup_starts >= 2:
        pen = dup_starts * 1.5
        score += pen
        findings.append(f"相邻段落同句首 {dup_starts} 处 +{pen:.1f}%")

    # 7. 2026-12-19 新增：豆腐块段长均匀度检测（真实第三方检测器高敏信号）
    para_lens = [len(p) for p in paras]
    if len(para_lens) >= 8:
        p_std = statistics.pstdev(para_lens)
        mid_block = sum(1 for l in para_lens if 65 <= l <= 125) / len(para_lens)
        if p_std < 28.0:
            pen = min(16.0, (28.0 - p_std) * 0.7)
            score += pen
            findings.append(f"豆腐块整齐分段（段长标准差仅 {p_std:.1f} < 28，缺乏大长段与短段落差）+{pen:.1f}%")
        if mid_block > 0.65:
            pen = min(12.0, (mid_block - 0.65) * 35.0)
            score += pen
            findings.append(f"中等段（65-125字）扎堆占比 {mid_block:.0%} > 65%（典型AI三句一段）+{pen:.1f}%")

    # 8. 2026-12-19 新增：对称翻案/对比句式高频检测（不是A而是B / 不在A在B / 从A变成B / 而不是）
    pat_contrast = re.compile(
        r"(?:不在[^，。；！？\n]{1,14}[，,]\s*在|而不是|而不只是|不再是[^，。；！？\n]{1,16}[，,]?\s*而是|从[^，。；！？\n]{1,12}变成|其实是[^，。；！？\n]{1,14}[，,]\s*不是)"
    )
    n_contrast = len(pat_contrast.findall(full_text))
    if n_contrast > 1:
        pen = (n_contrast - 1) * 4.5
        score += pen
        findings.append(f"AI 高敏对称翻案/对比句式（不在…在…/而不是/从…变成…）命中 {n_contrast} 处（上限 1）+{pen:.1f}%")

    # 9. 2026-12-19 新增：专栏提词器段首检测
    pat_col_lead = re.compile(
        r"^(?:这两天|别把这事当成|真正被冲击|举个具体例子|再看国内|底子也够厚|合规是另一道坎|换个角度看|还有一层|别被参数带偏|对创业者来说|先说最实际的|普通用户这边|换句话讲|回到国内|从行业来看|客观来看)"
    )
    col_leads = [p[:10] for p in paras if pat_col_lead.search(p)]
    if col_leads:
        pen = len(col_leads) * 3.0
        score += pen
        findings.append(f"AI 专栏提词器段首 {len(col_leads)} 处（{', '.join(col_leads[:5])}）+{pen:.1f}%")

    est_rate = round(min(99.0, score), 2)
    passed = est_rate < 5.0
    return {
        "slug": article_dir.name,
        "cjk": cjk_count,
        "paragraphs": len(paras),
        "avg_para_len": round(avg_para_len, 1),
        "one_sent_ratio": round(one_sent_ratio, 3),
        "sent_cv": round(cv, 3),
        "estimated_ai_rate": est_rate,
        "threshold": 5.0,
        "status": "PASS" if passed else "BLOCK",
        "findings": findings,
    }


def resolve_dirs(target: Path) -> list[Path]:
    if (target / "article.md").exists():
        return [target]
    return [p for p in sorted(target.iterdir()) if p.is_dir() and (p / "article.md").exists()]


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    as_json = "--json" in sys.argv
    if not args:
        print("用法：python .aws-article/check_ai_rate.py <批次目录或单篇目录> [--json]")
        return 2
    target = Path(args[0])
    if not target.is_absolute():
        target = BASE / target
    if not target.exists():
        print(f"BLOCK: 目录不存在 {target}")
        return 2

    dirs = resolve_dirs(target)
    if not dirs:
        print(f"BLOCK: 未找到 article.md 于 {target}")
        return 2

    results = [analyze_article(d) for d in dirs]
    blocks = [r for r in results if r["status"] != "PASS"]

    if as_json:
        print(json.dumps({"results": results, "block_count": len(blocks)}, ensure_ascii=False, indent=2))
    else:
        for r in results:
            tag = "PASS" if r["status"] == "PASS" else "BLOCK"
            print(
                f"== {r['slug']}: {tag} | 估算 AI 率 {r['estimated_ai_rate']:.2f}%（要求 <5.0%）"
                f" | 段数 {r['paragraphs']} / 均段长 {r['avg_para_len']} / 单句段 {r['one_sent_ratio']:.0%} / 句长CV {r['sent_cv']:.2f}"
            )
            for f in r["findings"]:
                print(f"   - {f}")
        print("=" * 60)
        if blocks:
            print(f"结果：BLOCK（{len(blocks)}/{len(results)} 篇 AI 率 >= 5%）——必须按手写原创重写后再入箱")
        else:
            print(f"结果：ALL PASS（{len(results)}/{len(results)} 篇估算 AI 率均 < 5.0%）")
    return 2 if blocks else 0


if __name__ == "__main__":
    sys.exit(main())
