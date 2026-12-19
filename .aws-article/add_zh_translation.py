# -*- coding: utf-8 -*-
"""英文截图加中文逐句对照：原图保留在上方，下方逐句「英文原文 / 中文翻译」交替，标明据原文翻译。

用法：
  python add_zh_translation.py <原图> <输出图> <对照JSON>
对照JSON格式（list）：
  [{"en":"英文原句","zh":"中文翻译"}, ...]
设计原则：
  - 上方原图 100% 保留（官方原件证据链完整，不裁不改）。
  - 下方白底逐句对照：英文行灰色小字，中文行黑色大字，一一对应，读者一眼看懂。
  - 顶部标注「据官网原文翻译 · 非官方中文版」，避免冒充官方中文原件。
"""
import json, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from render_office_text import wrap

FONT = "C:/Windows/Fonts/msyh.ttc"
FONT_B = "C:/Windows/Fonts/msyhbd.ttc"


def wrap_px(draw, text, font, max_w):
    return [
        line
        for paragraph in text.split("\n")
        for line in wrap(draw, paragraph, font, max_w)
    ]


def main(src, dst, spec):
    im = Image.open(src).convert("RGB")
    pairs = json.loads(Path(spec).read_text(encoding="utf-8"))
    W = max(im.width, 1100)
    pad = 36
    f_en = ImageFont.truetype(FONT, 24)
    f_zh = ImageFont.truetype(FONT_B, 34)
    f_hd = ImageFont.truetype(FONT_B, 28)
    f_tag = ImageFont.truetype(FONT, 22)

    # 先估算对照区高度
    tmp = Image.new("RGB", (W, 100)); d = ImageDraw.Draw(tmp)
    blocks = []
    for p in pairs:
        en_lines = wrap_px(d, p["en"], f_en, W - 2 * pad)
        zh_lines = wrap_px(d, p["zh"], f_zh, W - 2 * pad)
        blocks.append((en_lines, zh_lines))
    h = 78  # 顶部标注
    for en_lines, zh_lines in blocks:
        h += len(en_lines) * 34 + 6 + len(zh_lines) * 48 + 26
    h -= 26  # 末组后只保留行高，不叠加组间距

    # 上方原图等比缩放宽度到 W
    if im.width != W:
        im = im.resize((W, int(im.height * W / im.width)), Image.LANCZOS)
    out = Image.new("RGB", (W, im.height + h), "white")
    out.paste(im, (0, 0))
    d = ImageDraw.Draw(out)

    y = im.height
    d.rectangle([0, y, W, y + 66], fill=(232, 240, 250))
    d.text((pad, y + 12), "据官网原文逐句翻译 · 非官方中文版（上方为未经修改的英文原件）", font=f_tag, fill=(30, 70, 130))
    y += 78

    for (en_lines, zh_lines), p in zip(blocks, pairs):
        for ln in en_lines:
            d.text((pad, y), ln, font=f_en, fill=(110, 110, 110)); y += 34
        y += 6
        for ln in zh_lines:
            d.text((pad, y), ln, font=f_zh, fill=(17, 17, 17)); y += 48
        y += 26

    out.save(dst, "JPEG", quality=92)
    print(f"OK {dst} {out.size} pairs={len(pairs)}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
