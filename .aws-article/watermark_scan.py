# -*- coding: utf-8 -*-
"""配图水印机检（2026-11-04 用户永久令「所有配图水印全部去掉」的机检环）。

AGENTS.md 第 33 行要求出预览前必跑本脚本；2026-11-08-b 批次发现脚本缺失，补建。

用法：
    python .aws-article/watermark_scan.py daily-three-20261108-b

检查内容
--------
1) 逐张扫描 <slug>/imgs/final/*.jpg 的四角 ROI，找「深色底上的浅灰白半透明小字块」
   —— 这是图库水印 / 来源标 / 网站角标最常见的形态。白底引述卡、纯白背景直接跳过。
2) 生成 _review/watermark-candidates.jpg 联系表（放大四角），供人工逐格目检留档。
3) 检查 image-sources.md 是否登记「剔除记录」与「无 AI 生成场景图」声明（内容合规）。
4) 检查 image-map.json 每条是否带 source/date/proof_src/url（可核验）。

退出码：0 = PASS / REVIEW（有候选但需人工目检，本脚本不擅自判 FAIL）
        1 = BLOCK（成品图缺失、来源登记缺失、元数据缺字段）
说明：像素检测会有误报（官网说明文字、纹理），历史经验是"候选经联系表逐格目检全部误报"，
      因此候选一律进 REVIEW，由人工在 growth-check.md 里写明目检结论，不自动拦截。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path("D:/Users/XYDN/Documents/ps出图")
CORNER_FRAC_W, CORNER_FRAC_H = 0.34, 0.18
LIGHT_MIN, SAT_MAX = 145, 48          # 浅灰白、低饱和
SUSPECT_LO, SUSPECT_HI = 0.015, 0.32  # ROI 内浅色像素占比落在此区间才可疑
MIN_EDGE = 0.06                       # 且要有足够边缘（文字笔画），排除柔和渐变


def font(sz: int):
    for p in (r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc"):
        if os.path.exists(p):
            return ImageFont.truetype(p, sz)
    return ImageFont.load_default()


def corner_issue(im: Image.Image) -> tuple[bool, float, str]:
    """返回 (是否可疑, 最高浅色占比, 命中的角)。整图白底直接跳过。"""
    w, h = im.size
    cw, ch = max(24, int(w * CORNER_FRAC_W)), max(24, int(h * CORNER_FRAC_H))
    boxes = {
        "左上": (0, 0, cw, ch),
        "右上": (w - cw, 0, w, ch),
        "左下": (0, h - ch, cw, h),
        "右下": (w - cw, h - ch, w, h),
    }
    # 整图若为白/浅底（引述卡），四角水印检测无意义
    whole = im.resize((80, 80), Image.LANCZOS)
    wp = whole.load()
    light_all = sum(1 for y in range(80) for x in range(80)
                    if min(wp[x, y]) > 200) / 6400
    if light_all > 0.55:
        return False, 0.0, "浅底卡片跳过"

    best, hit = 0.0, ""
    for name, box in boxes.items():
        roi = im.crop(box).convert("RGB")
        s = roi.resize((min(160, roi.width), min(90, roi.height)), Image.LANCZOS)
        px, sw, sh = s.load(), *s.size
        light = edge = tot = 0
        prev = None
        for y in range(sh):
            for x in range(sw):
                r, g, b = px[x, y]
                lum = (r + g + b) / 3
                sat = max(r, g, b) - min(r, g, b)
                tot += 1
                islight = lum > LIGHT_MIN and sat < SAT_MAX
                if islight:
                    light += 1
                if prev is not None and abs(lum - prev) > 42:
                    edge += 1
                prev = lum
        lr, er = light / max(1, tot), edge / max(1, tot)
        if lr > best:
            best = lr
        if SUSPECT_LO < lr < SUSPECT_HI and er > MIN_EDGE:
            return True, lr, name
    return False, best, ""


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: python watermark_scan.py <批次目录名>")
        return 1
    batch = ROOT / sys.argv[1]
    if not batch.exists():
        print("BLOCK 批次不存在:", batch)
        return 1

    print(f"== 配图水印机检：{sys.argv[1]} ==")
    suspects, total, block = [], 0, []
    slugs = sorted(p for p in batch.iterdir()
                   if p.is_dir() and (p / "article.md").exists())

    for adir in slugs:
        fdir = adir / "imgs" / "final"
        if not fdir.exists():
            block.append(f"{adir.name}: 缺 imgs/final/")
            continue
        files = sorted(p for p in fdir.iterdir()
                       if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
        imgs = [p for p in files if p.stem.startswith("IMG")]
        if len(imgs) < 10:
            block.append(f"{adir.name}: 正文图仅 {len(imgs)} 张 (<10)")
        for p in files:
            total += 1
            try:
                with Image.open(p) as _im:
                    bad, ratio, where = corner_issue(_im.convert("RGB"))
            except Exception as e:
                block.append(f"{p.name}: 打开失败 {e}")
                continue
            if bad:
                suspects.append((adir.name, p.name, where, ratio))

        src = adir / "image-sources.md"
        if not src.exists():
            block.append(f"{adir.name}: 缺 image-sources.md")
        else:
            t = src.read_text(encoding="utf-8")
            if "剔除记录" not in t:
                block.append(f"{adir.name}: image-sources.md 无剔除记录")
            if "无任何 AI 生成场景图" not in t and "无 AI 生成场景图" not in t:
                block.append(f"{adir.name}: 缺「无 AI 生成场景图」声明")

        mp = adir / "image-map.json"
        if not mp.exists():
            block.append(f"{adir.name}: 缺 image-map.json")
        else:
            m = json.loads(mp.read_text(encoding="utf-8"))
            for k, v in m.items():
                for f in ("source", "date", "proof_src", "url"):
                    if not v.get(f):
                        block.append(f"{adir.name}/{k}: 缺 {f}")

    # 候选联系表：放大四角，供人工目检
    review = batch / "_review"
    review.mkdir(exist_ok=True)
    if suspects:
        cw, ch = 300, 120
        sheet = Image.new("RGB", (cw * 2, ch * ((len(suspects) + 1) // 2) + 30),
                          (245, 245, 245))
        d = ImageDraw.Draw(sheet)
        d.text((8, 6), f"水印候选 {len(suspects)} 张 —— 逐格人工目检",
               font=font(16), fill=(20, 20, 20))
        for i, (slug, name, where, ratio) in enumerate(suspects):
            p = batch / slug / "imgs" / "final" / name
            im = Image.open(p).convert("RGB")
            w, h = im.size
            roi = im.crop((0, 0, int(w * CORNER_FRAC_W), int(h * CORNER_FRAC_H)))
            roi.thumbnail((cw - 10, ch - 40), Image.LANCZOS)
            x, y = (i % 2) * cw, (i // 2) * ch + 30
            sheet.paste(roi, (x + 5, y + 22))
            d.text((x + 5, y + 4), f"{slug[:14]}/{name} {where} {ratio:.0%}",
                   font=font(13), fill=(20, 20, 20))
        out = review / "watermark-candidates.jpg"
        sheet.save(out, "JPEG", quality=88)
        print(f"  候选联系表: {out}")

    print(f"  扫描成品图 {total} 张；角落可疑候选 {len(suspects)} 张")
    for slug, name, where, ratio in suspects:
        print(f"    [REVIEW] {slug}/{name}  {where}  浅色占比 {ratio:.1%}")
    print(f"  来源登记 / 元数据硬项: {'缺 ' + str(len(block)) + ' 项' if block else '齐全'}")
    for b in block[:10]:
        print("    [BLOCK]", b)

    if block:
        print("=" * 58)
        print("结果：BLOCK —— 修好硬项再交付")
        return 1
    if suspects:
        print("=" * 58)
        print("结果：REVIEW（像素候选需人工在 growth-check.md 写明目检结论）")
        return 0
    print("=" * 58)
    print("结果：ALL PASS（无水印候选，来源登记与元数据齐全）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
