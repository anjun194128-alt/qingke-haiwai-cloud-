#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
段落级真相图/现场图门禁（2026-12-04 用户两次质问后立，永久最高优先）。

校验三件事：
  S1 每个 [[IMGn]] 在 image-plan.json 里必须有条目，且 segment 锚点命中正文
     （该图必须绑定它紧邻段落讲的那句话，禁凭空配图）。
  S2 proves/expect 与 segment 必须有实体关键词交集——图证明的东西必须是那句话
     本身，不能是周边物件。
  S3 泛关联物件黑名单：若 proves/expect/caption 的主体是黑名单物件（矿机/ATM/
     晶圆/DGX/总部外观/舞台照/历史听证室/官网首页/机房网线等），而正文那句话
     并没有说到该物件，判 BLOCK——这就是用户点名的「乱七八糟没用的图片」。

用法：python .aws-article/check_segment_image.py <batch_dir>
      python .aws-article/check_segment_image.py <batch_dir> --article <slug>   # 只查一篇
退出码：0=ALL PASS，3=BLOCK。
"""
import sys, json, re, io
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

# 泛关联物件黑名单：这些词出现在图的 proves/expect/caption 里、但正文那句没提 → 凑数
BLACKLIST = [
    "晶圆", "裸片", "DGX", "GB200", "机架", "机房", "机柜", "网线",
    "总部", "大楼外观", "Endeavor", "舞台", "历史照片", "黑白",
    "官网首页", "首页截图", "矿机", "ATM", "外景", "纳斯达克大屏",
    "笔记本电脑", "代码编辑器", "香港电车", "分享会", "摆拍",
]

# 停用词：不算实体交集
STOP = set("的了和与及在为是的有个这那我你他她它们我们你们他们一个一些进行通过对于以及并".strip())


def norm(s):
    return re.sub(r"\s+", "", s or "")


def cjk_grams(s, n=2):
    """抽连续汉字的 n-gram 滑窗（解决整串比对过严：'黄仁勋作答' vs '黄仁勋没有否认' 应算交集）"""
    out = set()
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", s or ""):
        for i in range(len(seg)-n+1):
            g = seg[i:i+n]
            if g not in STOP:
                out.add(g)
    return out


def overlap(a, b):
    """任一共振 2-gram 即算实体交集"""
    ga, gb = cjk_grams(a), cjk_grams(b)
    return bool(ga & gb)


def load_json(p):
    try:
        return json.loads(Path(p).read_text(encoding='utf-8'))
    except Exception:
        return {}


def check_article(batch: Path, slug: str):
    root = batch / slug
    art = root / "article.md"
    plan = load_json(root / "image-plan.json")
    imap = load_json(root / "image-map.json")
    problems = []
    if not art.exists():
        return [f"[{slug}] 缺 article.md"]
    if not plan.get("images"):
        return [f"[{slug}] 缺 image-plan.json.images"]

    text = art.read_text(encoding='utf-8')
    lines = [l for l in text.splitlines()]
    # 建立每个 IMG 标记的行号与紧邻正文（向前向后各取 2 行非空正文）
    positions = {}
    for i, ln in enumerate(lines):
        m = re.fullmatch(r"\s*\[\[IMG(\d+)\]\]\s*", ln)
        if m:
            positions["IMG" + m.group(1)] = i

    pmap = {im.get("id"): im for im in plan["images"]}
    for iid, pos in sorted(positions.items(), key=lambda kv: kv[1]):
        im = pmap.get(iid)
        if not im:
            problems.append(f"[{slug}/{iid}] image-plan 缺条目"); continue
        seg = norm(im.get("segment", ""))
        ctx = "".join(norm(l) for l in lines[max(0, pos-2):pos+3])
        proves = im.get("proves", "") or ""
        expect = im.get("expect", "") or ""
        cap = (imap.get(iid, {}).get("caption", "") or "")

        # S1 segment 锚点必须命中紧邻正文
        if seg and seg not in ctx:
            # 放宽：segment 的前 8 字命中也算
            if len(seg) >= 8 and seg[:8] not in ctx:
                problems.append(
                    f"[{slug}/{iid}] S1 segment 未命中紧邻正文：segment='{im.get('segment','')[:30]}' "
                    f"紧邻='{ctx[:60]}'")
        # S2 proves 必须与紧邻正文有实体交集
        if proves and not overlap(proves, ctx) and not overlap(seg, proves):
            problems.append(
                f"[{slug}/{iid}] S2 图证明对象与紧邻那句话无交集：proves='{proves[:30]}' "
                f"段落='{ctx[:50]}'")
        # S3 泛关联物件黑名单
        blob = proves + expect + cap
        hit = [w for w in BLACKLIST if w in blob]
        if hit:
            # 若正文那句确实提到了该物件，则放行
            mentioned = [w for w in hit if w in ctx]
            bad = [w for w in hit if w not in mentioned]
            if bad:
                problems.append(
                    f"[{slug}/{iid}] S3 泛关联物件凑数：图里有 {bad}，但紧邻正文没提——"
                    f"必换真相图/现场图。段落='{ctx[:60]}'")

    # 数量完整性
    pd = set(pmap) ; ad = set(positions)
    if pd != ad:
        problems.append(f"[{slug}] IMG 集合不一致：plan={sorted(pd)} article={sorted(ad)}")
    return problems


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print("用法: check_segment_image.py <batch_dir> [--article <slug>]")
        sys.exit(3)
    batch = Path(args[0]).resolve()
    only = None
    if "--article" in sys.argv:
        k = sys.argv.index("--article")
        if k + 1 < len(sys.argv):
            only = sys.argv[k+1]
    slugs = [only] if only else [d.name for d in sorted(batch.iterdir()) if d.is_dir() and (d/"article.md").exists()]

    allp = []
    for s in slugs:
        print(f"--- {s} ---")
        ps = check_article(batch, s)
        for p in ps:
            print("  BLOCK", p)
        if not ps:
            print("  PASS  每图 segment 命中紧邻正文、proves 有实体交集、无泛关联凑数")
        allp += ps
    print(f"\n{'BLOCK' if allp else 'ALL PASS'}  segment-image  {len(slugs)}篇  {len(allp)}问题")
    sys.exit(3 if allp else 0)


if __name__ == "__main__":
    main()
