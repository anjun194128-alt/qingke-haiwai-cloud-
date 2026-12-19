# -*- coding: utf-8 -*-
"""配图逐张视觉审计 v2（2026-11-18 用户令「每一张狠狠检测，一次不行检测十次，全过才入箱」）。

取代只查表的 check_image_semantics.py（那个 semantic_verified 打勾即可过 = 假留痕）。

两种模式：
  --prepare <batch>              生成每篇「高清逐张审计图」_review/audit-<slug>.jpg，
                                 并把单张原图复制到 _review/audit-singles/<slug>/IMG1..12.jpg
                                 供逐张放大看；初始化 visual-audit.json（actual 留空）。
  --check <batch> --round N      校验 visual-audit.json：每张必须有「看图后写的具体所见」+
                                 正文对应句+本体类型+match，禁套话/禁复制图注/禁人物肖像与
                                 新闻截图冒充本体；把第 N 轮结果写入 rounds。全 PASS 返回 0。

硬规则（任一 FAIL 即 BLOCK，不得入箱）：
  V1 actual 必填且 >=12 字，不得是套话（"一致/本体与图注/目检"等空洞词命中且无具体信息）。
  V2 actual 不得等于 caption（复制图注 = 没看图）。
  V3 entity_type 不得为禁用品类：人物肖像/新闻截图/卡片/AI假图/示意图/Logo/二维码。
  V4 match 必须 true；body_claim（正文对应句）必填。
  V5 需有轮次记录，且本轮 fail_count==0；否则 BLOCK 并列出具体图。

用法：
  python image_visual_audit.py --prepare daily-three-20261118
  python image_visual_audit.py --check   daily-three-20261118 --round 1
"""
import argparse, json, re, sys, time
from pathlib import Path
from PIL import Image, ImageDraw

SLUGS = None
# 空洞套话：命中这些且缺乏具体描述 → 视为没看图
HOLLOW = ("与图注一致", "本体与图注一致", "目检联检表", "图片实际内容一致", "一致", "ok", "pass", "无", "正常")
# 禁用品类（用于事件/界面/图表本体）
BANNED_ENTITY = ("人物肖像", "肖像", "新闻截图", "卡片", "ai假图", "ai生成图", "示意图", "logo", "二维码", "报道截图", "搜索结果")
ALLOWED_ENTITY = ("现场实拍", "实物", "官方原件", "官方公告", "官方截图", "实机界面", "界面", "数据图表", "图表", "关键帧", "官方推文", "推文截图", "人物本体", "产品图", "文件原件")


def slugs_of(batch: Path):
    return [d for d in sorted(batch.iterdir())
            if d.is_dir() and (d / "article.yaml").exists() and (d / "image-map.json").exists()]


def prepare(batch: Path):
    from math import ceil
    for d in slugs_of(batch):
        fin = d / "imgs" / "final"
        imgs = [fin / f"IMG{i}.jpg" for i in range(1, 13)]
        missing = [p.name for p in imgs if not p.exists()]
        if missing:
            print(f"[WARN] {d.name} 缺图 {missing}")
        # 高清逐张审计图：2 列 x 6 行，每格 640x420，标 IMG 号
        cw, ch, cols = 660, 460, 2
        rows = 6
        sheet = Image.new("RGB", (cols * cw, rows * ch), (245, 245, 245))
        dr = ImageDraw.Draw(sheet)
        for i, p in enumerate(imgs):
            if not p.exists():
                continue
            im = Image.open(p).convert("RGB")
            im.thumbnail((cw - 24, ch - 54), Image.LANCZOS)
            x = (i % cols) * cw + (cw - im.width) // 2
            y = (i // cols) * ch + 40 + (ch - 54 - im.height) // 2
            sheet.paste(im, (x, y))
            dr.text(((i % cols) * cw + 12, (i // cols) * ch + 12), f"IMG{i+1}", fill=(200, 0, 0))
        rev = d / "_review"
        rev.mkdir(exist_ok=True)
        sheet.save(rev / f"audit-{d.name}.jpg", quality=92)
        # 单张原图供放大看
        sd = rev / "audit-singles"
        sd.mkdir(exist_ok=True)
        for p in imgs:
            if p.exists():
                Image.open(p).convert("RGB").save(sd / p.name, quality=92)
        # 初始化 visual-audit.json（保留已填的 actual）
        va = d / "visual-audit.json"
        if va.exists():
            obj = json.loads(va.read_text(encoding="utf-8"))
        else:
            obj = {"slug": d.name, "rounds": [], "images": {}}
        m = json.loads((d / "image-map.json").read_text(encoding="utf-8"))
        body = (d / "body.md").read_text(encoding="utf-8") if (d / "body.md").exists() else ""
        for i in range(1, 13):
            k = f"IMG{i}"
            if k not in obj["images"]:
                obj["images"][k] = {
                    "body_claim": "",
                    "caption": m.get(k, {}).get("caption", ""),
                    "actual": "",
                    "entity_type": "",
                    "match": False,
                    "problems": []
                }
        va.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[PREPARED] {d.name}: audit-{d.name}.jpg + 12 单张 + visual-audit.json")


def check_slug(d: Path, rnd: int):
    issues = []
    va = d / "visual-audit.json"
    if not va.exists():
        return [f"{d.name}: 缺 visual-audit.json（先 --prepare）"], 0
    obj = json.loads(va.read_text(encoding="utf-8"))
    imgs = obj.get("images", {})
    if len(imgs) < 12:
        issues.append(f"{d.name}: visual-audit 仅 {len(imgs)} 张，需 12 张")
    fails = 0
    for i in range(1, 13):
        k = f"IMG{i}"
        v = imgs.get(k, {})
        actual = str(v.get("actual", "")).strip()
        cap = str(v.get("caption", "")).strip()
        claim = str(v.get("body_claim", "")).strip()
        ent = str(v.get("entity_type", "")).strip()
        match = bool(v.get("match"))
        probs = v.get("problems", [])
        # V1 具体所见
        if len(actual) < 12:
            issues.append(f"{d.name}/{k}: actual 空或过短（{len(actual)}字）→ 未看图，BLOCK")
            fails += 1
        elif all(h in actual for h in HOLLOW[:1]) or actual.strip("。， ") in ("一致", "正常", "无"):
            issues.append(f"{d.name}/{k}: actual 是空洞套话「{actual[:20]}」→ 未真看图，BLOCK")
            fails += 1
        elif len(actual) < 12 and any(h in actual for h in HOLLOW):
            issues.append(f"{d.name}/{k}: actual 含套话且无具体信息 → BLOCK")
            fails += 1
        # V2 复制图注
        if actual and cap and re.sub(r"\W", "", actual) == re.sub(r"\W", "", cap):
            issues.append(f"{d.name}/{k}: actual 与 caption 完全相同 → 复制图注未看图，BLOCK")
            fails += 1
        # V3 禁用品类
        if any(b in ent.lower() for b in BANNED_ENTITY):
            issues.append(f"{d.name}/{k}: entity_type={ent} 属禁用品类（肖像/新闻截图/AI假图等）→ BLOCK")
            fails += 1
        if ent and not any(a in ent for a in ALLOWED_ENTITY) and not any(b in ent.lower() for b in BANNED_ENTITY):
            issues.append(f"{d.name}/{k}: entity_type={ent} 不在本体白名单 → BLOCK")
            fails += 1
        # V4 判定
        if not match:
            issues.append(f"{d.name}/{k}: match=false → 图文不符，BLOCK")
            fails += 1
        if not claim:
            issues.append(f"{d.name}/{k}: body_claim 空 → 未写明要证明哪句，BLOCK")
            fails += 1
        if probs and (not isinstance(probs, list) or any(str(p).strip() for p in probs)):
            issues.append(f"{d.name}/{k}: problems 非空但未修 → {probs}")
            fails += 1
    # V5 轮次
    r = {"round": rnd, "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "fails": fails, "pass": fails == 0}
    rounds = obj.get("rounds", [])
    rounds = [x for x in rounds if x.get("round") != rnd]
    rounds.append(r)
    obj["rounds"] = rounds
    va.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    return issues, fails


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prepare", metavar="BATCH")
    ap.add_argument("--check", metavar="BATCH")
    ap.add_argument("--round", type=int, default=1)
    a = ap.parse_args()
    if a.prepare:
        prepare(Path(a.prepare))
        return 0
    if a.check:
        batch = Path(a.check)
        if not batch.is_absolute():
            batch = (Path.cwd() / batch).resolve()
        allissues, total = [], 0
        for d in slugs_of(batch):
            iss, f = check_slug(d, a.round)
            allissues += iss
            total += f
        print("=" * 64)
        print(f"配图逐张视觉审计硬门禁 · {batch.name} · 第 {a.round} 轮")
        print("=" * 64)
        if allissues:
            for x in allissues:
                print("[BLOCK]", x)
            print(f"\n结果：第 {a.round} 轮 BLOCK {total} 处 —— 逐张看图重填/换图后进入第 {a.round+1} 轮")
            return 1
        print(f"[PASS] 第 {a.round} 轮 {len(slugs_of(batch))} 篇 × 12 图 = {len(slugs_of(batch))*12} 张逐张审计全过")
        print("结果：ALL PASS（本轮无 BLOCK，方可入箱）")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
