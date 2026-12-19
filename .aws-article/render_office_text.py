# -*- coding: utf-8 -*-
"""无法直接截图的官网（如被 Cloudflare 拦截）→ 用抓到的官方原文按官网正文式排版渲染，
下半附逐句中文对照。顶部明确标注「据官网原文逐句翻译」并注明原文出处。

用法：
  python render_office_text.py <输出图> <元信息JSON>
元信息JSON:
  {
    "source_url": "...", "source_name": "...",
    "title": "...", "byline": "...", "dateline": "...",
    "paras": [{"en":"...", "zh":"..."}, ...]
  }
排版要点：白底、衬线正文、段落间距、标题层级，模仿官网正文流；不做卡片化拼贴、不加来源条。
"""
import json, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

SERIF = "C:/Windows/Fonts/times.ttf"
SERIF_B = "C:/Windows/Fonts/timesbd.ttf"
SANS = "C:/Windows/Fonts/arial.ttf"
SANS_B = "C:/Windows/Fonts/arialbd.ttf"
FONT = "C:/Windows/Fonts/msyh.ttc"
FONT_B = "C:/Windows/Fonts/msyhbd.ttc"

W = 1200
PAD = 70


def _is_cjk(ch):
    return "\u4e00" <= ch <= "\u9fff" or ch in "，。：；、！？（）《》“”‘’—…"


def wrap(draw, text, font, max_w):
    """中英混排断行：英文按词断（超宽才硬切），中文按字断（避头尾）。"""
    # 切成 token：英文单词 / 中文单字 / 空格
    tokens, buf = [], ""
    for ch in text:
        if ch == " ":
            if buf:
                tokens.append(buf); buf = ""
            tokens.append(" ")
        elif _is_cjk(ch):
            if buf:
                tokens.append(buf); buf = ""
            tokens.append(ch)
        else:
            buf += ch
    if buf:
        tokens.append(buf)

    out, cur = [], ""
    for tok in tokens:
        cand = cur + tok
        if draw.textlength(cand, font=font) <= max_w:
            cur = cand
            continue
        if tok == " ":
            if cur:
                out.append(cur.rstrip()); cur = ""
            continue
        if cur.strip():
            out.append(cur.rstrip()); cur = ""
        # 单 token 超宽：硬切
        if draw.textlength(tok, font=font) <= max_w:
            cur = tok
        else:
            for ch in tok:
                if draw.textlength(cur + ch, font=font) <= max_w:
                    cur += ch
                else:
                    out.append(cur); cur = ch
    if cur.strip():
        out.append(cur.rstrip())
    return out


def main(dst, spec_path):
    s = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    paras = s["paras"]
    CW = W - 2 * PAD

    def has_cjk(t):
        return any("\u4e00" <= ch <= "\u9fff" for ch in (t or ""))
    # 含中文的字段改用中文字体，避免 arial/times 渲染成方块
    f_title = ImageFont.truetype(FONT_B, 40) if has_cjk(s.get("title")) else ImageFont.truetype(SERIF_B, 40)
    f_meta = ImageFont.truetype(FONT, 22) if has_cjk(s.get("dateline")) else ImageFont.truetype(SANS, 22)
    f_byline = ImageFont.truetype(FONT_B, 22) if has_cjk(s.get("byline")) else ImageFont.truetype(SANS_B, 22)
    f_en = ImageFont.truetype(SERIF, 25)
    f_en_b = ImageFont.truetype(SERIF_B, 25)
    f_zh_en = ImageFont.truetype(FONT, 25)
    f_zh_en_b = ImageFont.truetype(FONT_B, 25)
    f_zh = ImageFont.truetype(FONT_B, 31)
    f_hd = ImageFont.truetype(FONT_B, 26)
    f_tag = ImageFont.truetype(FONT, 20)
    f_url = ImageFont.truetype(FONT, 19)

    tmp = Image.new("RGB", (W, 100))
    d = ImageDraw.Draw(tmp)

    # ---------- 渲染上半（先实测真实高度，再据此排下半，避免裁段/重叠） ----------
    tmp_top = Image.new("RGB", (W, 4000), "white")
    dt = ImageDraw.Draw(tmp_top)
    y = 54
    for ln in wrap(dt, s["title"], f_title, CW):
        dt.text((PAD, y), ln, font=f_title, fill=(15, 15, 15)); y += 48
    y += 10
    if s.get("byline"):
        for ln in wrap(dt, s["byline"], f_byline, CW):
            dt.text((PAD, y), ln, font=f_byline, fill=(45, 45, 45)); y += 32
    if s.get("dateline"):
        for ln in wrap(dt, s["dateline"], f_meta, CW):
            dt.text((PAD, y), ln, font=f_meta, fill=(70, 70, 70)); y += 30
    y += 16
    for p in paras:
        en_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in (p["en"] or ""))
        fnt = (f_en_b if p.get("bold") else f_en) if not en_cjk else (f_zh_en_b if p.get("bold") else f_zh_en)
        for ln in wrap(dt, p["en"], fnt, CW):
            dt.text((PAD, y), ln, font=fnt, fill=(20, 20, 20)); y += 36
        y += 26
    top_h = y + 30
    top = tmp_top.crop((0, 0, W, top_h))
    d = ImageDraw.Draw(top)
    d.line([(PAD, top_h - 20), (W - PAD, top_h - 20)], fill=(210, 210, 210), width=2)

    # ---------- 渲染下半（真实测量高度） ----------
    tmp_bot = Image.new("RGB", (W, 6000), "white")
    db = ImageDraw.Draw(tmp_bot)
    y = 0
    db.rectangle([0, 0, W, 62], fill=(232, 240, 250))
    db.text((PAD, 16), "据官网原文逐句翻译 · 非官方中文版（上方为官网英文原文）", font=f_tag, fill=(30, 70, 130))
    y = 62 + 14
    for p in paras:
        en_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in (p["en"] or ""))
        fnt_en = f_zh_en if en_cjk else f_en
        for ln in wrap(db, p["en"], fnt_en, CW):
            db.text((PAD, y), ln, font=fnt_en, fill=(112, 112, 112)); y += 32
        y += 4
        for ln in wrap(db, p["zh"], f_zh, CW):
            db.text((PAD, y), ln, font=f_zh, fill=(17, 17, 17)); y += 44
        y += 24
    y += 18
    db.text((PAD, y), f"原文出处：{s['source_name']} — {s['source_url']}", font=f_url, fill=(130, 130, 130))
    y += 30
    bot_h = y
    bot = tmp_bot.crop((0, 0, W, bot_h))

    out = Image.new("RGB", (W, top_h + bot_h), "white")
    out.paste(top, (0, 0))
    out.paste(bot, (0, top_h))
    out.save(dst, "JPEG", quality=92)
    print(f"OK {dst} {out.size} paras={len(paras)}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
