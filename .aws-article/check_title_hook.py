# -*- coding: utf-8 -*-
"""标题与封面钩子点击力机检（2026-10-02，只读）。

用法：
    python .aws-article/check_title_hook.py daily-three-20261002

检查项（执行源：.aws-article/title-hook-clickability-rule-20261002.md）：
  1. article.yaml 钩子字段齐全：cover_hook_line1 / cover_hook_line2 / hook_techniques
  2. 标题命中 >=1 类强钩子信号（数字/悬念/反差/身份损益/冲突/时间/内幕）
  3. 标题与钩子无禁用词（空泛大词、无来源极限词）
  4. 封面两行各 5-11 字、合计 <=20、两行重复度 <0.6
  5. 封面钩子与正式标题重复度 <0.6
  6. topic-card.md 候选标题 >=15 条且 >=6 条带「式N」手法标签
  7. hook_techniques >=2 个不同手法（式N 格式）
  8. 正式标题含 >=1 个普通人利益视角词（2026-10-22 第三轮强化）
  9. topic-card 候选中普通人视角变体 >=3 条（2026-10-22 第三轮强化）

退出码：0=PASS，1=FAIL。
"""
from __future__ import annotations

import difflib
import re
import sys
from pathlib import Path

import yaml

try:
    ROOT = Path(__file__).resolve().parent.parent
except NameError:
    ROOT = Path.cwd()

HOOK_SIGNALS = {
    "数字金额": r"[0-9０-９]+(\.[0-9]+)?\s*(?:亿|万|千|%|％|倍|秒|毫秒|美元|元|天|年|支|款|(?:TB|GB|MB|KB|T|B|G)(?![A-Za-z0-9]))|(?:两|三|四|五|六|七|八|九|十|百|千|万)万?美元",
    "悬念": r"(居然|竟然|背后|真相|秘密|藏着|没想到|结果| revealed| exposes)",
    "反差": r"(不是|却|反而|居然|最缺|最高境界|偏偏|没想到)",
    "身份损益": r"(你|你的|钱包|工资|工作|账号|岗位|老板|打工人|普通人|创业|涨价|账单)",
    "冲突": r"(疯|狂|撕|禁|断供|封|告|崩|暴涨|暴跌|断货|抢|押注|下场|转向|连夜)",
    "时间紧迫": r"(刚刚|三天内|24小时|还剩|今晚|明天|突然|开始当)",
    "内幕": r"(招股书|内部|邮件|文件|判决书|财报|备案|披露|曝光)",
}
BANNED_WORDS = [
    "重塑", "赋能", "新纪元", "重磅", "震撼", "值得关注", "深度解析",
    "未来已来", "史上最强", "全球唯一", "彻底改变", "全面升级", "颠覆认知",
    "速看", "必看", "震惊", "惊呆",
]
TECH_PAT = re.compile(r"式\s*(?:[1-9]|1[0-2])\b")
CJK_EQ = re.compile(r"[\u4e00-\u9fff0-9A-Za-z%.]")

# 2026-10-22 第三轮强化：普通人利益视角（执行源 title-hook-clickability-rule-20261002.md 对应节）
BENEFIT_PAT = re.compile(
    r"(你|你们|手机|钱包|工资|饭碗|失业|副业|账号|密码|隐私|个人数据|账单|存款"
    r"|话费|网费|快递|外卖|会员|免费|涨价|降价|白嫖|薅|到手|赶紧|别删|别再"
    r"|快去|小心|注意|身边|爸妈|孩子|打工人|普通人|工作"
    r"|老板|创业|开发|工程师|用户|消费者|卖家|企业|团队|工厂|成本|开源|封禁|罚款|裁员|省钱|买单|避坑|怎么选|该不该|实测|真相|月薪|年薪|薪资|溢价)"
)


def cjk_len(s: str) -> int:
    return len(CJK_EQ.findall(s or ""))


def sim(a: str, b: str) -> float:
    a = re.sub(r"[^\u4e00-\u9fff0-9A-Za-z]", "", a or "")
    b = re.sub(r"[^\u4e00-\u9fff0-9A-Za-z]", "", b or "")
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def title_signals(title: str) -> list[str]:
    hits = []
    for name, pat in HOOK_SIGNALS.items():
        if re.search(pat, title, re.IGNORECASE):
            hits.append(name)
    return hits


def check_article(d: Path) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    warns: list[str] = []
    ypath = d / "article.yaml"
    if not ypath.exists():
        return [f"{d.name}: 缺 article.yaml"], []
    data = yaml.safe_load(open(ypath, encoding="utf-8")) or {}
    title = (data.get("title") or "").strip()
    if not title:
        problems.append("标题为空")

    # 1 钩子字段
    l1 = (data.get("cover_hook_line1") or "").strip()
    l2 = (data.get("cover_hook_line2") or "").strip()
    techs = data.get("hook_techniques") or []
    if isinstance(techs, str):
        techs = [t for t in re.split(r"[、,，/ ]+", techs) if t]
    if not l1:
        problems.append("缺 cover_hook_line1")
    if not l2:
        problems.append("缺 cover_hook_line2")
    techs = [str(t).strip() for t in techs if str(t).strip()]
    if len(techs) < 2:
        problems.append(f"hook_techniques 少于2个手法（现 {len(techs)}）")
    elif len(set(t.lower() for t in techs)) < 2:
        problems.append("hook_techniques 手法重复")
    else:
        for t in techs:
            if not TECH_PAT.search(t):
                warns.append(f"手法标签「{t}」不是「式N」格式")

    # 2 标题钩子信号
    sigs = title_signals(title)
    if not sigs:
        problems.append("标题未命中任何强钩子信号（数字/悬念/反差/身份损益/冲突/时间/内幕）")

    # 2.5 普通人利益视角（2026-10-22 第三轮强化）
    if title and not BENEFIT_PAT.search(title):
        problems.append("标题无普通人利益视角词（你/你的/手机/钱包/工资/密码/免费/涨价…），没有回答普通人的「关我什么事」")

    # 3 禁用词
    for text, where in ((title, "标题"), (l1, "封面行1"), (l2, "封面行2")):
        for w in BANNED_WORDS:
            if w in text:
                problems.append(f"{where}含禁用词「{w}」")

    # 4 封面两行
    if l1:
        n = cjk_len(l1)
        if not (5 <= n <= 11):
            problems.append(f"封面行1字数 {n}（要求5-11）：{l1}")
    if l2:
        n = cjk_len(l2)
        if not (5 <= n <= 11):
            problems.append(f"封面行2字数 {n}（要求5-11）：{l2}")
    if l1 and l2:
        if cjk_len(l1) + cjk_len(l2) > 20:
            problems.append(f"封面钩子合计 {cjk_len(l1)+cjk_len(l2)} 字（要求<=20）")
        r = sim(l1, l2)
        if r >= 0.6:
            problems.append(f"封面两行重复度过高 {r:.2f}（要求<0.6）")

    # 5 钩子 vs 标题
    if title and l1 and l2:
        for line, name in ((l1, "行1"), (l2, "行2")):
            r = sim(line, title)
            if r >= 0.6:
                problems.append(f"封面{name}与标题重复度 {r:.2f}（要求<0.6，钩子应是情绪版不是标题复述）")

    # 6 topic-card 候选
    tpath = d / "topic-card.md"
    if tpath.exists():
        tc = tpath.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"候选标题[：:](.*?)(?=\n- |\n#|\Z)", tc, re.S)
        block = m.group(1) if m else tc
        cands = [ln for ln in block.splitlines() if re.match(r"\s*\d+[.、]", ln)]
        tagged = [ln for ln in cands if TECH_PAT.search(ln)]
        if len(cands) < 15:
            problems.append(f"候选标题仅 {len(cands)} 条（要求>=15）")
        if len(tagged) < 6:
            problems.append(f"候选标题中带「式N」手法标签的仅 {len(tagged)} 条（要求>=6）")
        benefit_cands = [ln for ln in cands if BENEFIT_PAT.search(ln)]
        if len(benefit_cands) < 3:
            problems.append(f"候选标题中普通人利益视角变体仅 {len(benefit_cands)} 条（要求>=3，含 你/你的/手机/钱包 等痛点钩子词）")
        if "强钩子手法" not in tc and "hook_techniques" not in tc and len(cands) >= 15:
            warns.append("topic-card 未写「强钩子手法」说明段")
    else:
        problems.append("缺 topic-card.md")

    return problems, warns


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: python check_title_hook.py <批次目录名>")
        return 2
    batch = sys.argv[1]
    bdir = ROOT / batch if not Path(batch).is_absolute() else Path(batch)
    if not bdir.exists():
        bdir = Path.cwd() / batch
    if not bdir.exists():
        print(f"[FAIL] 批次目录不存在: {batch}")
        return 1
    if (bdir / "article.yaml").exists():
        arts = [bdir]
    else:
        arts = sorted(p for p in bdir.iterdir() if p.is_dir() and (p / "article.yaml").exists())
    if not arts:
        print(f"[FAIL] 批次 {batch} 下没有任何含 article.yaml 的文章目录")
        return 1
    all_ok = True
    print(f"== 标题与封面钩子点击力机检：{batch}（{len(arts)} 篇）==")
    for d in arts:
        problems, warns = check_article(d)
        ok = not problems
        all_ok = all_ok and ok
        status = "PASS" if ok else "FAIL"
        print(f"\n[{status}] {d.name}")
        y = yaml.safe_load(open(d / "article.yaml", encoding="utf-8")) or {}
        print(f"  标题: {y.get('title')}")
        print(f"  钩子: {y.get('cover_hook_line1')} / {y.get('cover_hook_line2')}  手法: {y.get('hook_techniques')}")
        if y.get("title"):
            print(f"  标题命中信号: {title_signals(y['title']) or '无'}")
        for p in problems:
            print(f"  ✗ {p}")
        for w in warns:
            print(f"  ⚠ {w}")
    print("\n== 结果:", "ALL PASS" if all_ok else "FAIL（先改标题/钩子再进下一环节）", "==")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
