# -*- coding: utf-8 -*-
"""
跨账号选题冲突检查（账号1 倾刻海外  ↔  账号2 AI商业增长实验室）

用途
----
两账号是不同定位，**选题不得撞车、内容不得雷同**（用户严令 2026-09-29）。
本脚本把两个项目的全部已写文章拉到一起做事件级比对，任何一边在写新题之前
都应先跑一次，确认不与对方重叠。

用法
----
  # 全量扫描（默认）
  python check_cross_account_topics.py

  # 上线前预检一个候选标题（推荐每天选完题先跑这个）
  python check_cross_account_topics.py --title "苹果把端侧AI能力表公开了"

  # 只输出结论行
  python check_cross_account_topics.py --quiet

判定规则
----
FAIL（硬证据撞车，必须改掉其中一边的题）
  A1 标题高度相似            title_sim >= 0.50
  A2 事件首句高度相似且同期    lead_core_sim >= 0.52 + 同主体 + 相隔 <= 1 天
  A3 同期同主体 + 强事件      同主体 + 强事件组重合（收购/停训/科研/良率…）+ 相隔 <= 2 天

REVIEW（列出来逐条判断是否同一件事，不自动拦截）
  B1 同期同主体               同主体 + 相隔 <= 3 天
  B2 跨期强事件               同主体 + 强事件组重合 + 相隔 <= 7 天
  B3 首句较像                 同主体 + lead_core_sim >= 0.45

输出：有 FAIL 退出码 2；仅 REVIEW 退出码 0，但 REVIEW 非空时必须逐条判断。
本脚本**只读**，不修改任何文件。
"""

from __future__ import annotations

import argparse
import difflib
import re
import sys
from pathlib import Path

# ── 两个项目的根目录 ───────────────────────────────────────────────
ROOT1 = Path("D:/Users/XYDN/Documents/ps出图")      # 账号1 倾刻海外
ROOT2 = Path("D:/Users/XYDN/Documents/贾维斯")      # 账号2 AI商业增长实验室
GLOB1 = "daily-three-*/**/article.yaml"
GLOB2 = "today-articles-*/**/article.yaml"

# ── 核心主体词表（公司 / 产品 / 模型，命中即视为"同一主体"）──────────
SUBJECTS = [
    # 海外大厂
    "openai", "chatgpt", "gpt-6", "gpt6", "gpt-5", "astra", "anthropic", "claude",
    "谷歌", "google", "gemini", "deepmind", "微软", "microsoft", "copilot", "azure",
    "苹果", "apple", "iphone", "siri", "meta", "facebook", "亚马逊", "amazon",
    "英伟达", "nvidia", "amd", "英特尔", "intel", "高通", "qualcomm", "台积电", "tsmc",
    "三星", "samsung", "特斯拉", "tesla", "spacex", "星舰", "openai",
    # 国内大厂 / 模型
    "阿里", "阿里巴巴", "qwen", "千问", "通义", "腾讯", "微信", "wechat", "混元",
    "字节", "豆包", "doubao", "seed", "抖音", "华为", "huawei", "鸿蒙", "智界",
    "小米", "xiaomi", "美团", "meituan", "龙猫", "longcat", "百度", "文心",
    "deepseek", "深度求索", "月之暗面", "kimi", "智谱", "glm", "minimax", "阶跃",
    "蔚来", "nio", "吉利", "比亚迪", "小鹏", "理想汽车",
    # 模型 / 产品线
    "ollama", "llama", "mistral", "qwen", "gemma", "phi", "grok", "xai",
    "shopify", "elevenlabs", "world labs", "hugging face", "huggingface",
    "midjourney", "runway", "sora", "devin", "cursor", "copilot",
]

# ── 事件动作分组（同组词视为"同一类动作"，避免"发布/亮相/公布"各写各的）──
EVENT_GROUPS = {
    "面世": ["发布", "上线", "推出", "亮相", "公布", "公开", "宣布", "开卖", "开放",
             "更新", "升级", "改版", "重构", "展示", "晒出", "亮相", "首秀"],
    "价格": ["降价", "涨价", "调价", "免费", "补贴", "涨价函", "便宜"],
    "资本": ["收购", "并购", "买下", "投资", "融资", "估值", "上市", "IPO", "交割"],
    "安全": ["停训", "暂停", "下线", "封号", "封禁", "泄露", "泄密", "漏洞", "越界",
             "失控", "逃逸", "入侵", "攻击", "诈骗", "盗", "处罚", "起诉", "诉讼",
             "监管", "合规", "罚款", "白名单", "风控"],
    "人事": ["离职", "出走", "入职", "任命", "组织架构"],
    "科研": ["发现", "实验", "验证", "扫描", "测序", "论文"],
    "硬件": ["良率", "产能", "不可抗力", "量产", "封装", "制程"],
    "开源": ["开源", "闭源", "发布模型", "换模型", "权重"],
    "内容": ["预测", "识别", "生成", "克隆", "配音", "转写", "翻译", "作图", "编码"],
    "榜单": ["上榜", "登顶", "刷屏", "热榜", "榜单", "排名"],
}
# 强信号事件组：单独命中即可判为"同一件事"（事件独特，不易巧合）
STRONG_GROUPS = {"资本", "安全", "人事", "硬件", "科研"}

# 扁平化，用于兼容旧的事件词检索
EVENTS = sorted({w for ws in EVENT_GROUPS.values() for w in ws})

# 同日同事件的日期窗口（天）
DATE_WINDOW = 5

DATE_RE = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日")
DIRDATE_RE = re.compile(r"(\d{4})(\d{2})(\d{2})")
TAG_RE = re.compile(r"<[^>]+>")
LEAD_DATE_RE = re.compile(r"^\s*\d{1,2}\s*月\s*\d{1,2}\s*日[前后]?\s*[，,、]?\s*")
# 跳过：markdown 标题(#)、图片(!)、分隔线(-)、HTML/组件(<)、引用(>)、竖线表格(|)、公众号引导语
SKIP_LINE = re.compile(r"^\s*(#|!|-{2,}|\||>|<|\{|关注|【)")

# 已知的历史重叠（2026-09-29 审计发现），仅用于报告标注，不参与判定
KNOWN_HISTORY = [
    ("微软发布Copilot超级应用", "微软把Word和Excel塞进一个AI", "20260926", "同日同事件（9/25 微软改版 Copilot）"),
    ("苹果公布端侧AI天梯图", "苹果把家底亮出来了", "20260926", "同日同事件（9/25 Jamf JNUC 端侧AI 对比表）"),
    ("950个AI干21小时挖出新酶系统", "AI第一次", "2026092428", "同事件（9/23 Anthropic ART 酶），相距 4 天"),
]


def clean(s: str) -> str:
    s = TAG_RE.sub("", s)
    s = s.replace("[[Y:", "").replace("[[O:", "").replace("]]", "")
    return re.sub(r"\s+", "", s)


def dir_date(yml: Path) -> str:
    """从目录名提取批次日期（取最深的一处，即文章自身所在批次）。"""
    found = DIRDATE_RE.findall(yml.as_posix())
    for y, m, d in reversed(found):
        if 1 <= int(m) <= 12 and 1 <= int(d) <= 31:
            return f"{y}{m}{d}"
    return ""


def groups_of(text: str) -> set[str]:
    """把文本映射到事件动作分组。"""
    low = text.lower()
    return {g for g, ws in EVENT_GROUPS.items() if any(w in low for w in ws)}


def lead_core(lead: str, subjects: set[str]) -> str:
    """剥掉首句里的日期前缀与主体名，只留"做了什么"，避免模板化开头造成误判。"""
    s = LEAD_DATE_RE.sub("", lead)
    for sub in sorted(subjects, key=len, reverse=True):
        s = s.replace(sub, "")
        s = s.replace(sub.capitalize(), "")
    return s.strip(" ，,、。:：")


def load_articles(root: Path, pattern: str) -> list[dict]:
    out: dict[str, dict] = {}
    if not root.exists():
        return []
    for yml in sorted(root.glob(pattern)):
        try:
            txt = yml.read_text(encoding="utf-8-sig", errors="ignore")
        except OSError:
            continue
        m = re.search(r'^title:\s*"?(.+?)"?\s*$', txt, re.M)
        if not m:
            continue
        title = m.group(1).strip().strip('"')
        dm = re.search(r'^digest:\s*"?(.*?)"?\s*$', txt, re.M)
        digest = dm.group(1).strip().strip('"') if dm else ""

        md = yml.parent / "article.md"
        head, lead = "", ""
        if md.exists():
            body = md.read_text(encoding="utf-8-sig", errors="ignore")
            lines = []
            for ln in body.splitlines():
                ln = ln.strip()
                if not ln or SKIP_LINE.match(ln) or "BODY_START" in ln or "embed:profile" in ln:
                    continue
                cl = clean(ln)
                # 事件首句：跳过公众号引导语，取第一句真正的正文
                if not lead and len(cl) >= 12 and "关注倾刻海外" not in cl and "关注后回复" not in cl:
                    lead = re.split(r"[。！？]", cl)[0][:80]
                lines.append(cl)
                if len("".join(lines)) > 600:
                    break
            head = "".join(lines)[:600]

        decl = (title + digest).lower()
        subjects = {s for s in SUBJECTS if s in decl}

        rec = {"title": title, "digest": digest, "date": dir_date(yml), "lead": lead,
               "lead_core": lead_core(lead, subjects),
               "path": str(yml.parent.relative_to(root)), "head": head,
               "subjects": subjects,
               "grp_decl": groups_of(decl),
               "grp_head": groups_of(head)}
        out.setdefault(title, rec)      # 同名视为同一篇（多版本目录）
    return list(out.values())


def sim(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def judge(a: dict, b: dict) -> tuple[str, str, list[str]]:
    """返回 (等级, 原因, 共享主体)。等级 ∈ {'FAIL','REVIEW','ok'}

    撞车 = 同一件事被两边各写一遍。判定思路：**硬证据才判 FAIL，其余进 REVIEW 人工过一眼**。

    FAIL（必须改题）
        A1 标题高度相似            title_sim ≥ 0.50
        A2 事件首句高度相似且同期    lead_core_sim ≥ 0.52 + 同主体 + 相隔≤1天
        A3 同期同主体 + 强事件      同主体 + 强事件组重合（收购/停训/科研/良率…）+ 相隔≤2天

    REVIEW（列出来给人和模型逐条判断，不自动拦截）
        B1 同期同主体               同主体 + 相隔≤3天（同公司短期两件事，需确认不是同一件）
        B2 跨期强事件               同主体 + 强事件组重合 + 相隔≤7天
        B3 首句较像                 同主体 + lead_core_sim ≥ 0.45
    """
    t = sim(a["title"], b["title"])
    ldc = sim(a["lead_core"], b["lead_core"])
    shared_sub = a["subjects"] & b["subjects"]
    strong_a = a["grp_decl"] & STRONG_GROUPS
    strong_b = b["grp_decl"] & STRONG_GROUPS
    shared_strong = strong_a & strong_b
    shared_grp = (a["grp_decl"] | a["grp_head"]) & (b["grp_decl"] | b["grp_head"])

    day_gap = None
    if a["date"] and b["date"]:
        from datetime import date
        try:
            da = date(int(a["date"][:4]), int(a["date"][4:6]), int(a["date"][6:8]))
            db = date(int(b["date"][:4]), int(b["date"][4:6]), int(b["date"][6:8]))
            day_gap = abs((da - db).days)
        except ValueError:
            day_gap = None

    gaps = "相隔—天" if day_gap is None else f"相隔{day_gap}天"
    subs = "/".join(sorted(shared_sub))
    fails: list[str] = []
    if t >= 0.50:
        fails.append(f"A1 标题高度相似（{t:.2f}）")
    if shared_sub and ldc >= 0.52 and day_gap is not None and day_gap <= 1:
        fails.append(f"A2 事件首句高度相似且同期（{gaps} × {subs} × 首句{ldc:.2f}）")
    if shared_sub and shared_strong and day_gap is not None and day_gap <= 2:
        fails.append(f"A3 同期同主体强事件（{gaps} × {subs} × {'/'.join(sorted(shared_strong))}）")
    if fails:
        return "FAIL", "；".join(fails), sorted(shared_sub)

    reviews: list[str] = []
    if shared_sub and day_gap is not None and day_gap <= 3:
        reviews.append(f"B1 同期同主体（{gaps} × {subs}），事件是否相同需确认")
    if shared_sub and shared_strong and day_gap is not None and day_gap <= 7:
        reviews.append(f"B2 跨期强事件重合（{gaps} × {subs} × {'/'.join(sorted(shared_strong))}）")
    if shared_sub and ldc >= 0.45:
        reviews.append(f"B3 首句较像（首句{ldc:.2f} × {subs}）")
    if reviews:
        return "REVIEW", "；".join(reviews), sorted(shared_sub)
    return "ok", "", sorted(shared_sub)


def main() -> int:
    ap = argparse.ArgumentParser(description="跨账号选题冲突检查")
    ap.add_argument("--title", help="只检查一个候选标题（与两账号全部历史文章比对）")
    ap.add_argument("--digest", default="", help="候选摘要（可选，能提高判定准确度）")
    ap.add_argument("--date", default="", help="候选计划日期 YYYYMMDD（可选，用于同期判定）")
    ap.add_argument("--quiet", action="store_true", help="只输出结论")
    args = ap.parse_args()

    a1 = load_articles(ROOT1, GLOB1)
    a2 = load_articles(ROOT2, GLOB2)

    if not args.quiet:
        print("=" * 72)
        print("跨账号选题冲突检查 —— 账号1 倾刻海外  ↔  账号2 AI商业增长实验室")
        print("=" * 72)
        print(f"账号1 {len(a1)} 篇（已写）  /  账号2 {len(a2)} 篇（已写）")
        print("FAIL 硬规则：A1 标题相似≥0.50 ｜ A2 首句核心相似≥0.52+同主体+相隔≤1天")
        print("             A3 同主体+强事件（收购/停训/科研/良率…）+相隔≤2天")
        print("REVIEW 复核：B1 同期同主体≤3天 ｜ B2 跨期强事件≤7天 ｜ B3 首句相似≥0.45")
        print("-" * 72)

    if args.title:
        import datetime as _dt
        cand_date = args.date or _dt.date.today().strftime("%Y%m%d")
        decl = (args.title + args.digest).lower()
        subs = {s for s in SUBJECTS if s in decl}
        lc = clean(args.digest or args.title)
        cand = {"title": args.title, "digest": args.digest, "path": "(候选)",
                "date": cand_date, "lead": lc[:80], "lead_core": lead_core(lc[:80], subs),
                "head": clean(args.title + args.digest), "subjects": subs,
                "grp_decl": groups_of(decl), "grp_head": groups_of(decl)}
        hits = []
        for other, tag in ((a1, "账号1 倾刻海外"), (a2, "账号2 AI商业增长实验室")):
            for rec in other:
                lvl, why, _ = judge(cand, rec)
                if lvl != "ok":
                    hits.append((lvl, tag, rec["title"], why))
        if hits:
            print(f">>> 候选《{args.title}》（计划日期 {cand_date}）存在冲突，逐条看：")
            for lvl, tag, ttl, why in sorted(hits):
                print(f"  [{lvl}] {tag}《{ttl}》")
                print(f"        {why}")
            if any(h[0] == "FAIL" for h in hits):
                print(">>> 判定：FAIL —— 换题。")
                return 2
            print(">>> 判定：REVIEW —— 逐条确认是否同一件事；是则换题。")
            return 0
        print(f">>> 候选《{args.title}》未与任何已写文章冲突：CLEAR")
        return 0

    fails, reviews = [], []
    for ra in a1:
        for rb in a2:
            lvl, why, shared = judge(ra, rb)
            if lvl == "FAIL":
                fails.append((why, ra, rb))
            elif lvl == "REVIEW":
                reviews.append((why, ra, rb))

    if not args.quiet:
        print("\n-- FAIL：硬证据撞车，必须改掉其中一边的题 --")
        if fails:
            for why, ra, rb in sorted(fails, key=lambda x: x[0]):
                print(f"  ● {why}")
                print(f"    账号1《{ra['title']}》  {ra['path']}")
                print(f"    账号2《{rb['title']}》  {rb['path']}")
        else:
            print("  （无）")

        print("\n-- REVIEW：需逐条判断是否同一件事（同日同公司 / 强事件重合）--")
        if reviews:
            for why, ra, rb in sorted(reviews, key=lambda x: x[0])[:20]:
                print(f"  ○ {why}")
                print(f"    账号1《{ra['title']}》")
                print(f"    账号2《{rb['title']}》")
            if len(reviews) > 20:
                print(f"  …另有 {len(reviews) - 20} 组，详见 --quiet 之外的完整输出")
        else:
            print("  （无）")

        print("\n-- 历史已发生的重叠（2026-09-29 审计发现，仅备案，禁止重写）--")
        for h1, h2, _, note in KNOWN_HISTORY:
            print(f"  ✗ 账号1《{h1}…》 ↔ 账号2《{h2}…》  {note}")

    print("\n" + "=" * 72)
    if fails:
        print(f"结果：FAIL —— {len(fails)} 组硬撞车，必须改掉其中一边的题再开写")
        print(f"（另有 {len(reviews)} 组 REVIEW，需逐条判断）")
        return 2
    print(f"结果：无硬撞车 —— FAIL 0 组，REVIEW {len(reviews)} 组需逐条确认")
    if reviews:
        print("注意：REVIEW 非空时，必须逐条判断是否为同一件事；是则改题。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
