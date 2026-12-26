# -*- coding: utf-8 -*-
"""2026-12-25 封面标准终版：高端科技媒体风「标题封面海报」· 确定性排版（零错字、零裁字）。

严格复用本地定案设计系统（1536×654 → 等比缩放 900×383，绝不裁窗）：
- 深墨对角渐变 + 主题色柔光晕 + 极细 96px 瑞士网格 + 右侧同心圆水印 + 细颗粒 + 暗角；
- 顶部品牌栏 + 细分割线（亮度压到非白 <=210，防止干扰居中像素检测）；
- 两行超大纯白 Noto Sans CJK 900 粗黑体标题，逐字绘制、自动适配字号、严格检查四边留白零裁切；
- 两行之间主题色英文栏目条 + 第二行下方主题色高亮条 + 底部期号栏。
"""
from __future__ import annotations

import datetime as dt
import pathlib
import re

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1536, 654
TZ8 = dt.timezone(dt.timedelta(hours=8))

ACCENT_PALETTE = [
    "#6C9BFF",  # 科技蓝
    "#3BCBCB",  # 极光青
    "#EFB055",  # 琥珀金
    "#E77A91",  # 玫红
    "#A97BF2",  # 电光紫
    "#3ED7E8",  # 冰青
    "#35D79C",  # 翡翠绿
]

BRANDS = {
    1: ("倾刻海外", "QINGKE OVERSEAS", "海外科技商业情报"),
    2: ("AI商业增长实验室", "AI GROWTH LAB", "AI 商业增长情报"),
}

CJK_BLACK_CANDIDATES = [
    str(pathlib.Path(__file__).resolve().parent / "assets" / "NotoSansSC-900.ttf"),
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Black.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Black.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Black.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "D:/Users/XYDN/Documents/ps出图/.aws-article/NotoSansSC-900.ttf",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/msyh.ttc",
]

CJK_REG_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
]

EN_BOLD_CANDIDATES = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    *CJK_BLACK_CANDIDATES,
]

EN_REG_CANDIDATES = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/arial.ttf",
    *CJK_REG_CANDIDATES,
]


def _pick_font(candidates: list[str], size: int) -> ImageFont.FreeTypeFont:
    for p in candidates:
        if pathlib.Path(p).is_file():
            try:
                return ImageFont.truetype(p, size)
            except Exception:  # noqa: BLE001
                continue
    raise RuntimeError(f"未找到可用字体: {candidates[:4]}")


def _rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (
        int(a[0] * (1 - t) + b[0] * t),
        int(a[1] * (1 - t) + b[1] * t),
        int(a[2] * (1 - t) + b[2] * t),
    )


def _base_canvas(accent: str) -> Image.Image:
    ac = _rgb(accent)
    im = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(im)
    top = (9, 12, 19)
    bottom = _mix((9, 12, 19), (int(ac[0] * 0.30), int(ac[1] * 0.30), int(ac[2] * 0.30)), 0.55)
    for y in range(H):
        d.line([(0, y), (W, y)], fill=_mix(top, bottom, (y / H) * 0.85))

    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([W - 760, -430, W + 380, 470], fill=ac + (74,))
    gd.ellipse([W - 520, 330, W + 380, H + 330], fill=ac + (36,))
    glow = glow.filter(ImageFilter.GaussianBlur(190))
    im = Image.alpha_composite(im.convert("RGBA"), glow)

    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    for x in range(0, W, 96):
        od.line([(x, 0), (x, H)], fill=(255, 255, 255, 7))
    for y in range(0, H, 96):
        od.line([(0, y), (W, y)], fill=(255, 255, 255, 7))
    cx, cy = W - 214, 326
    for r in (128, 196, 264, 332, 400):
        od.ellipse([cx - r, cy - r, cx + r, cy + r], outline=ac + (30,), width=2)
    od.ellipse([cx - 7, cy - 7, cx + 7, cy + 7], fill=ac + (150,))
    od.polygon([(W - 300, H), (W, H - 250), (W, H)], fill=ac + (18,))
    im = Image.alpha_composite(im, ov)

    noise = Image.effect_noise((W, H), 7).convert("L")
    noise = noise.point(lambda v: 128 + (v - 128) // 12)
    nl = Image.new("RGBA", (W, H), (255, 255, 255, 0))
    nl.putalpha(noise.point(lambda v: 8 if v > 132 else 4))
    im = Image.alpha_composite(im, nl)

    vig = Image.new("L", (W, H), 0)
    vd = ImageDraw.Draw(vig)
    vd.ellipse([-260, -300, W + 260, H + 300], fill=190)
    vig = vig.filter(ImageFilter.GaussianBlur(180))
    dark = Image.new("RGBA", (W, H), (4, 6, 11, 0))
    dark.putalpha(vig.point(lambda v: max(0, 90 - v // 3)))
    im = Image.alpha_composite(im, dark)
    return im.convert("RGBA")


def _tracked_metrics(d: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, tracking: int) -> tuple[float, int, int]:
    """返回 (精确总宽度, 顶部偏移min_top, 底部偏移max_bottom)，确保绝不裁字也不压栏目条。"""
    x = 0.0
    min_top = 10**6
    max_bot = -10**6
    for i, c in enumerate(text):
        bb = d.textbbox((x, 0), c, font=f)
        min_top = min(min_top, bb[1])
        max_bot = max(max_bot, bb[3])
        x += d.textlength(c, font=f) + (tracking if i < len(text) - 1 else 0)
    if not text:
        return 0.0, 0, 0
    return x, min_top, max_bot


def _draw_tracked(d: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, f: ImageFont.FreeTypeFont, fill, tracking: int) -> float:
    x, y = xy
    for i, c in enumerate(text):
        d.text((x, y), c, font=f, fill=fill)
        x += d.textlength(c, font=f) + (tracking if i < len(text) - 1 else 0)
    return x - xy[0]


def _fit_title_font(lines: list[str], maxw: int = 1340, max_line_h: int = 152, target: int = 128, tracking: int = 4) -> tuple[int, ImageFont.FreeTypeFont]:
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    for s in range(target, 56, -2):
        f = _pick_font(CJK_BLACK_CANDIDATES, s)
        ok = True
        for t in lines:
            tw, t_top, t_bot = _tracked_metrics(probe, t, f, tracking)
            if tw > maxw or (t_bot - t_top) > max_line_h:
                ok = False
                break
        if ok:
            return s, f
    return 56, _pick_font(CJK_BLACK_CANDIDATES, 56)


def infer_kicker(topic: str, kicker: str = "") -> str:
    clean = re.sub(r"[^A-Za-z0-9 &/\-]", "", (kicker or "").upper()).strip()
    if 4 <= len(clean) <= 22:
        return clean
    t = topic.lower()
    if any(k in t for k in ("芯片", "算力", "gpu", "英伟达", "nvidia", "amd", "半导体")):
        return "CHIP & COMPUTE"
    if any(k in t for k in ("机器人", "具身", "智驾", "自动驾驶", "汽车", "硬件", "手机")):
        return "INDUSTRY AI"
    if any(k in t for k in ("开源", "模型", "gpt", "claude", "gemini", "deepseek", "qwen", "agent", "智能体")):
        return "MODEL WATCH"
    if any(k in t for k in ("安全", "隐私", "攻击", "漏洞", "版权", "封禁", "监管", "法案")):
        return "POLICY & SAFETY"
    if any(k in t for k in ("融资", "财报", "营收", "估值", "上市", "裁员", "涨价", "降价", "账单")):
        return "BUSINESS MODEL"
    return "AI GROWTH SIGNAL"


def verify_poster_pixels(im: Image.Image) -> tuple[bool, dict]:
    """像素级防裁字与垂直居中门禁：
    1) 四周 4.5% 安全边距内绝不允许出现纯白主标题像素（lum > 225）；
    2) 主标题纯白像素加权垂直中心落在 [0.40, 0.60]，顶部/底部留白充足。
    """
    g = im.convert("L")
    w, h = g.size
    px = g.load()
    margin_x = max(8, int(w * 0.045))
    margin_y = max(8, int(h * 0.045))

    edge_hits = 0
    for y in range(h):
        for x in range(w):
            if px[x, y] > 225:
                if x < margin_x or x >= w - margin_x or y < margin_y or y >= h - margin_y:
                    edge_hits += 1

    ys = []
    min_y, max_y = h, 0
    min_x, max_x = w, 0
    # 扫描主标题区域（避开顶底装饰栏，虽然品牌栏已压至 <=210）
    for y in range(int(h * 0.14), int(h * 0.86)):
        row_cnt = 0
        for x in range(int(w * 0.04), int(w * 0.96)):
            if px[x, y] > 225:
                row_cnt += 1
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
        if row_cnt > 0:
            ys.extend([y] * row_cnt)
            if y < min_y:
                min_y = y
            if y > max_y:
                max_y = y

    if not ys:
        return False, {"error": "未检测到主标题纯白像素", "edge_hits": edge_hits}

    center_ratio = (sum(ys) / len(ys)) / h
    top_margin = min_y / h
    bot_margin = (h - max_y) / h
    left_margin = min_x / w
    right_margin = (w - max_x) / w

    ok = (
        edge_hits == 0
        and 0.40 <= center_ratio <= 0.60
        and top_margin >= 0.14
        and bot_margin >= 0.14
        and left_margin >= 0.05
        and right_margin >= 0.05
    )
    return ok, {
        "edge_hits": edge_hits,
        "center_ratio": round(center_ratio, 3),
        "top_margin": round(top_margin, 3),
        "bot_margin": round(bot_margin, 3),
        "left_margin": round(left_margin, 3),
        "right_margin": round(right_margin, 3),
    }


def render_poster_cover(
    line1: str,
    line2: str,
    account: int = 2,
    issue_idx: int = 1,
    kicker: str = "",
    topic: str = "",
    accent: str | None = None,
    date_str: str | None = None,
) -> tuple[Image.Image, dict]:
    """渲染 1536×654 高端标题封面海报，返回 (RGB Image, 元信息字典)。"""
    l1 = re.sub(r"[，。！？、：；,.!?\s]+", "", str(line1 or "")).strip()[:15]
    l2 = re.sub(r"[，。！？、：；,.!?\s]+", "", str(line2 or "")).strip()[:15]
    if not l1:
        l1 = re.sub(r"[，。！？、：；,.!?\s]+", "", topic)[:8] or "AI商业新信号"
    if not l2:
        l2 = "这笔账必须算清"

    ac_hex = accent or ACCENT_PALETTE[(max(1, issue_idx) - 1) % len(ACCENT_PALETTE)]
    ac = _rgb(ac_hex)
    kicker_txt = infer_kicker(topic or (l1 + l2), kicker)
    now = dt.datetime.now(TZ8)
    date_show = date_str or now.strftime("%Y.%m.%d")
    vol_show = now.strftime("%m%d")
    num_show = f"{max(1, issue_idx):02d}"
    brand_cn, brand_en, column = BRANDS.get(account, BRANDS[2])

    im = _base_canvas(ac_hex)
    d = ImageDraw.Draw(im)

    # ---------- 顶部品牌栏（亮度严格压到 <=205 非白） ----------
    f_bcn = _pick_font(CJK_BLACK_CANDIDATES, 25)
    f_en_b = _pick_font(EN_BOLD_CANDIDATES, 13)
    f_date = _pick_font(EN_BOLD_CANDIDATES, 15)
    f_tag = _pick_font(EN_REG_CANDIDATES, 12)
    d.rectangle([92, 47, 96, 71], fill=ac + (255,))
    w_bcn = _draw_tracked(d, (112, 44), brand_cn, f_bcn, (172, 184, 199, 255), 2)
    _draw_tracked(d, (112 + w_bcn + 18, 55), brand_en, f_en_b, (150, 163, 182, 255), 3)
    dw, _, _ = _tracked_metrics(d, date_show, f_date, 3)
    _draw_tracked(d, (W - 92 - dw, 51), date_show, f_date, (178, 190, 205, 255), 3)
    tag = f"DAILY  /  NO.{num_show}"
    tw, _, _ = _tracked_metrics(d, tag, f_tag, 3)
    _draw_tracked(d, (W - 92 - dw - 28 - tw, 54), tag, f_tag, (130, 143, 162, 255), 3)
    d.line([(92, 96), (W - 92, 96)], fill=(46, 53, 64, 255), width=1)

    # ---------- 主标题（两行超大纯白字，按真实 bbox 精确定位，绝不裁字、绝不压栏） ----------
    track = 4
    size, fb = _fit_title_font([l1, l2], maxw=1340, max_line_h=152, target=128, tracking=track)
    w1, top1, bot1 = _tracked_metrics(d, l1, fb, track)
    w2, top2, bot2 = _tracked_metrics(d, l2, fb, track)
    # 槽位 1：y ∈ [116, 298]，垂直居中对齐，严格位于顶分割线(96)之下、栏目条(316)之上
    slot1_mid = 207
    y1 = slot1_mid - (top1 + bot1) / 2
    # 槽位 2：y ∈ [346, 496]，垂直居中对齐，严格位于栏目条(332)之下、高亮条(510)之上
    slot2_mid = 421
    y2 = slot2_mid - (top2 + bot2) / 2

    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    fill_sh = (0, 0, 0, 155)
    _draw_tracked(sd, (92, y1 + 6), l1, fb, fill_sh, track)
    _draw_tracked(sd, (92, y2 + 6), l2, fb, fill_sh, track)
    sh = sh.filter(ImageFilter.GaussianBlur(9))
    im = Image.alpha_composite(im, sh)
    d = ImageDraw.Draw(im)

    white = (248, 250, 253, 255)
    _draw_tracked(d, (92, y1), l1, fb, white, track)
    _draw_tracked(d, (92, y2), l2, fb, white, track)

    # ---------- 两行之间的栏目条 ----------
    d.rectangle([92, 316, 104, 328], fill=ac + (255,))
    fk = _pick_font(EN_BOLD_CANDIDATES, 14)
    kw = _draw_tracked(d, (120, 315), kicker_txt, fk, ac + (255,), 4)
    d.line([(120 + kw + 22, 323), (min(W - 92, 640), 323)], fill=(58, 66, 80, 255), width=1)

    # ---------- 第二行下方主题色高亮条 ----------
    bar_w = max(180, min(int(w2), W - 184))
    d.rectangle([92, 512, 92 + bar_w, 520], fill=ac + (255,))
    d.rectangle([92, 512, 108, 520], fill=(205, 212, 222, 235))

    # ---------- 底部栏 ----------
    d.line([(92, 584), (W - 92, 584)], fill=(46, 53, 64, 255), width=1)
    fl = _pick_font(CJK_REG_CANDIDATES, 19)
    _draw_tracked(d, (92, 601), column, fl, (168, 180, 197, 255), 3)
    fr = _pick_font(EN_BOLD_CANDIDATES, 13)
    right = f"VOL.{vol_show}  /  {brand_en}"
    rw, _, _ = _tracked_metrics(d, right, fr, 3)
    _draw_tracked(d, (W - 92 - rw - 46, 606), right, fr, (140, 153, 172, 255), 3)
    for i in range(3):
        d.rectangle(
            [W - 92 - 30 + i * 11, 606, W - 92 - 24 + i * 11, 612],
            fill=ac + (255 if i == 2 else 90,),
        )

    out_rgb = im.convert("RGB")
    ok, metrics = verify_poster_pixels(out_rgb)
    if not ok:
        raise RuntimeError(f"海报封面像素防裁字/居中校验未通过: {metrics}")
    return out_rgb, {
        "style": "poster-system-20261225",
        "font_size": size,
        "accent": ac_hex,
        "kicker": kicker_txt,
        "line1": l1,
        "line2": l2,
        "pixel_check": metrics,
    }
