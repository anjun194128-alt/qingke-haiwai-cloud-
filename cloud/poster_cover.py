# -*- coding: utf-8 -*-
"""2027-01-01 封面升级双轨制：「真实主角大图 + 醒目大字」高点击率封面海报（零错字、零裁字）。

Track A（默认优先）：传入真实核验通过的高清主角/现场/产品横图（bg_image_path）
  - 智能裁切至 1536×654（2.35:1），人物/主体略偏上（cy=0.38）防削头；
  - 叠加电影感左深右透暗调渐变遮罩，保留右侧真实画面主体张力，大幅提升微信推荐流 CTR；
  - 左侧放置极简品牌条 + 主题色栏目胶囊 + 两行超大纯白 Noto Sans CJK 900 标题（带重投影，零裁字）；
Track B（无合适横版真图时优雅降级）：深墨对角渐变 + 瑞士网格 + 同心圆科技海报（保持原风格稳定兜底）。
"""
from __future__ import annotations

import datetime as dt
import pathlib
import re

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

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


def _hero_photo_canvas(photo_path: pathlib.Path, accent: str) -> Image.Image:
    """将真实主角横图铺满 1536×654，略偏上裁切防削头，并叠加电影感左深右透暗调渐变遮罩。"""
    src = Image.open(photo_path).convert("RGB")
    sw, sh = src.size
    if sw < 420 or sh < 220:
        raise ValueError(f"hero photo too small: {sw}x{sh}")
    target_ratio = W / H
    src_ratio = sw / max(1, sh)
    # 主体略偏右展示（因为左侧放标题文字）：若原图较宽，稍微向左多留一点主体空间
    if src_ratio > target_ratio:
        crop_w = int(sh * target_ratio)
        x0 = max(0, min(sw - crop_w, (sw - crop_w) // 2))
        crop = src.crop((x0, 0, x0 + crop_w, sh))
    else:
        crop_h = int(sw / target_ratio)
        y0 = max(0, min(sh - crop_h, int((sh - crop_h) * 0.36)))
        crop = src.crop((0, y0, sw, y0 + crop_h))

    bg = crop.resize((W, H), Image.Resampling.LANCZOS)
    bg = ImageEnhance.Color(bg).enhance(1.06)
    bg = ImageEnhance.Contrast(bg).enhance(1.06)

    # 若原图整体偏窄，向右稍微平移主体，让左侧文字区更干净
    # 叠加左深右透水平渐变 + 轻微上下暗角
    scrim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(scrim)
    ac = _rgb(accent)
    tint = _mix((8, 11, 18), (int(ac[0] * 0.25), int(ac[1] * 0.25), int(ac[2] * 0.25)), 0.35)
    for x in range(W):
        t = x / W
        if t < 0.38:
            a = 232 - int((t / 0.38) * 18)  # 232 -> 214（确保文字区极致对比）
        elif t < 0.68:
            u = (t - 0.38) / 0.30
            a = 214 - int(u * u * 168)       # 214 -> 46（平滑过渡到真图亮区）
        else:
            u = (t - 0.68) / 0.32
            a = 46 - int(u * 20)             # 46 -> 26（右侧主角清晰通透）
        sd.line([(x, 0), (x, H)], fill=tint + (max(18, min(240, a)),))

    # 上下边缘微压暗（让品牌条和底部栏目在亮天空/白墙照片上同样清晰）
    tb_scrim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    tbd = ImageDraw.Draw(tb_scrim)
    for y in range(118):
        a = int((1.0 - y / 118) ** 1.4 * 145)
        tbd.line([(0, y), (W, y)], fill=(6, 9, 15, a))
    for y in range(H - 110, H):
        a = int(((y - (H - 110)) / 110) ** 1.3 * 165)
        tbd.line([(0, y), (W, y)], fill=(6, 9, 15, a))

    # 右上微弱主题色轮廓角标（加强品牌系列感）
    out = Image.alpha_composite(bg.convert("RGBA"), scrim)
    out = Image.alpha_composite(out, tb_scrim)
    frame = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fd = ImageDraw.Draw(frame)
    fd.rectangle([0, 0, 10, H], fill=ac + (235,))
    out = Image.alpha_composite(out, frame)
    return out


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


def _fit_title_font(lines: list[str], maxw: int = 1040, max_line_h: int = 152, target: int = 122, tracking: int = 4) -> tuple[int, ImageFont.FreeTypeFont]:
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    for s in range(target, 54, -2):
        f = _pick_font(CJK_BLACK_CANDIDATES, s)
        ok = True
        for t in lines:
            tw, t_top, t_bot = _tracked_metrics(probe, t, f, tracking)
            if tw > maxw or (t_bot - t_top) > max_line_h:
                ok = False
                break
        if ok:
            return s, f
    return 54, _pick_font(CJK_BLACK_CANDIDATES, 54)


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


def verify_poster_pixels(im: Image.Image, allow_photo_bg: bool = False) -> tuple[bool, dict]:
    """像素级防裁字与垂直居中门禁。
    - 纯色渐变海报（allow_photo_bg=False）：严格检查四周 4.5% 边距零纯白字像素 + 垂直居中 [0.40, 0.60]；
    - 真实大图海报（allow_photo_bg=True）：仅核验左侧主标题区（避开右侧明亮真图天空/反光）有清晰高亮文字且不贴死边缘。
    """
    g = im.convert("L")
    w, h = g.size
    px = g.load()
    margin_x = max(8, int(w * 0.045))
    margin_y = max(8, int(h * 0.045))

    if allow_photo_bg:
        # 仅核验左侧文字区对比度与不贴死上/下/左边缘
        edge_hits = 0
        for y in range(h):
            for x in range(int(w * 0.72)):
                if px[x, y] > 238 and (x < int(w * 0.03) or y < int(h * 0.04) or y >= h - int(h * 0.04)):
                    edge_hits += 1
        # 文字区（left 5%..68%, y 20%..84%）需同时具备高亮字像素与暗底衬像素
        hi, lo = 0, 0
        tot = 0
        for y in range(int(h * 0.20), int(h * 0.84), 2):
            for x in range(int(w * 0.04), int(w * 0.68), 2):
                v = px[x, y]
                tot += 1
                if v >= 215:
                    hi += 1
                elif v <= 75:
                    lo += 1
        hi_r = hi / max(1, tot)
        lo_r = lo / max(1, tot)
        ok = (edge_hits <= 20) and (hi_r >= 0.03) and (lo_r >= 0.25)
        return ok, {
            "mode": "hero-photo",
            "edge_hits": edge_hits,
            "bright_ratio": round(hi_r, 3),
            "dark_ratio": round(lo_r, 3),
        }

    edge_hits = 0
    for y in range(h):
        for x in range(w):
            if px[x, y] > 225:
                if x < margin_x or x >= w - margin_x or y < margin_y or y >= h - margin_y:
                    edge_hits += 1

    ys = []
    min_y, max_y = h, 0
    min_x, max_x = w, 0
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
        "mode": "dark-poster",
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
    bg_image_path: str | pathlib.Path | None = None,
) -> tuple[Image.Image, dict]:
    """渲染 1536×654 双轨封面海报，返回 (RGB Image, 元信息字典)。"""
    l1 = re.sub(r"[，。！？、：；,.!?\s]+", "", str(line1 or "")).strip()[:12]
    l2 = re.sub(r"[，。！？、：；,.!?\s]+", "", str(line2 or "")).strip()[:12]
    if not l1:
        l1 = re.sub(r"[，。！？、：；,.!?\s]+", "", topic)[:8] or "AI商业新信号"
    if not l2:
        l2 = "关键信号拆解"

    ac_hex = accent or ACCENT_PALETTE[(max(1, issue_idx) - 1) % len(ACCENT_PALETTE)]
    ac = _rgb(ac_hex)
    kicker_txt = infer_kicker(topic or (l1 + l2), kicker)
    now = dt.datetime.now(TZ8)
    date_show = date_str or now.strftime("%Y.%m.%d")
    vol_show = now.strftime("%m%d")
    num_show = f"{max(1, issue_idx):02d}"
    brand_cn, brand_en, column = BRANDS.get(account, BRANDS[2])

    use_photo = False
    hero_path_used = ""
    if bg_image_path is not None and pathlib.Path(bg_image_path).is_file():
        try:
            im = _hero_photo_canvas(pathlib.Path(bg_image_path), ac_hex)
            use_photo = True
            hero_path_used = str(bg_image_path)
        except Exception:  # noqa: BLE001
            im = _base_canvas(ac_hex)
    else:
        im = _base_canvas(ac_hex)

    d = ImageDraw.Draw(im)

    # ---------- 顶部品牌栏 ----------
    f_bcn = _pick_font(CJK_BLACK_CANDIDATES, 25)
    f_en_b = _pick_font(EN_BOLD_CANDIDATES, 13)
    f_date = _pick_font(EN_BOLD_CANDIDATES, 15)
    f_tag = _pick_font(EN_REG_CANDIDATES, 12)
    d.rectangle([92, 47, 97, 72], fill=ac + (255,))
    w_bcn = _draw_tracked(d, (112, 44), brand_cn, f_bcn, (226, 232, 240, 255) if use_photo else (172, 184, 199, 255), 2)
    _draw_tracked(d, (112 + w_bcn + 18, 55), brand_en, f_en_b, (186, 198, 214, 240) if use_photo else (150, 163, 182, 255), 3)
    dw, _, _ = _tracked_metrics(d, date_show, f_date, 3)
    _draw_tracked(d, (W - 92 - dw, 51), date_show, f_date, (215, 224, 235, 235) if use_photo else (178, 190, 205, 255), 3)
    if not use_photo:
        tag = f"DAILY  /  NO.{num_show}"
        tw, _, _ = _tracked_metrics(d, tag, f_tag, 3)
        _draw_tracked(d, (W - 92 - dw - 28 - tw, 54), tag, f_tag, (130, 143, 162, 255), 3)
        d.line([(92, 96), (W - 92, 96)], fill=(46, 53, 64, 255), width=1)

    # ---------- 主标题（真图模式收窄至左 68% 留足右侧主角画面，纯黑模式保留 1340px 宽） ----------
    track = 4
    title_maxw = 960 if use_photo else 1340
    title_target = 114 if use_photo else 128
    size, fb = _fit_title_font([l1, l2], maxw=title_maxw, max_line_h=152, target=title_target, tracking=track)
    w1, top1, bot1 = _tracked_metrics(d, l1, fb, track)
    w2, top2, bot2 = _tracked_metrics(d, l2, fb, track)

    if use_photo:
        # 真实大图模式：栏目胶囊置于两行标题上方，整体压在左中偏下黄金视觉区，右边 35%–45% 干净展示真实主角！
        fk = _pick_font(EN_BOLD_CANDIDATES, 15)
        kw, k_top, k_bot = _tracked_metrics(d, kicker_txt, fk, 3)
        pill_x0, pill_y0 = 92, 168
        pill_x1, pill_y1 = int(pill_x0 + kw + 34), pill_y0 + 36
        d.rounded_rectangle([pill_x0, pill_y0, pill_x1, pill_y1], radius=6, fill=ac + (235,))
        _draw_tracked(d, (pill_x0 + 17, pill_y0 + 18 - (k_top + k_bot) / 2), kicker_txt, fk, (10, 14, 22, 255), 3)

        slot1_mid = 296
        y1 = slot1_mid - (top1 + bot1) / 2
        slot2_mid = 432
        y2 = slot2_mid - (top2 + bot2) / 2
        bar_y = 516
    else:
        slot1_mid = 207
        y1 = slot1_mid - (top1 + bot1) / 2
        slot2_mid = 421
        y2 = slot2_mid - (top2 + bot2) / 2
        bar_y = 512

    # 严格检测文字层独立 Alpha bbox（防任何真图/长标题裁切）
    txt_mask = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    tmd = ImageDraw.Draw(txt_mask)
    _draw_tracked(tmd, (92, y1), l1, fb, (255, 255, 255, 255), track)
    _draw_tracked(tmd, (92, y2), l2, fb, (255, 255, 255, 255), track)
    t_bbox = txt_mask.getbbox()
    if not t_bbox:
        raise RuntimeError("海报封面文字层为空")
    bx0, by0, bx1, by1 = t_bbox
    if bx0 < 56 or bx1 > W - 56 or by0 < 72 or by1 > H - 72:
        raise RuntimeError(f"海报封面文字越界被裁切: bbox={t_bbox}")

    # 厚实投影 + 柔和暗衬（保证亮图之上同样清晰醒目）
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    fill_sh = (0, 0, 0, 215 if use_photo else 155)
    _draw_tracked(sd, (92, y1 + 7), l1, fb, fill_sh, track)
    _draw_tracked(sd, (92, y2 + 7), l2, fb, fill_sh, track)
    sh = sh.filter(ImageFilter.GaussianBlur(12 if use_photo else 9))
    im = Image.alpha_composite(im, sh)
    d = ImageDraw.Draw(im)

    white = (250, 251, 254, 255)
    _draw_tracked(d, (92, y1), l1, fb, white, track)
    _draw_tracked(d, (92, y2), l2, fb, white, track)

    # ---------- 装饰栏 ----------
    if not use_photo:
        d.rectangle([92, 316, 104, 328], fill=ac + (255,))
        fk = _pick_font(EN_BOLD_CANDIDATES, 14)
        kw = _draw_tracked(d, (120, 315), kicker_txt, fk, ac + (255,), 4)
        d.line([(120 + kw + 22, 323), (min(W - 92, 640), 323)], fill=(58, 66, 80, 255), width=1)

    bar_w = max(180, min(int(w2), (820 if use_photo else W - 184)))
    d.rectangle([92, bar_y, 92 + bar_w, bar_y + 8], fill=ac + (255,))
    d.rectangle([92, bar_y, 110, bar_y + 8], fill=(225, 232, 240, 240))

    # ---------- 底部栏 ----------
    if not use_photo:
        d.line([(92, 584), (W - 92, 584)], fill=(46, 53, 64, 255), width=1)
    fl = _pick_font(CJK_REG_CANDIDATES, 19)
    _draw_tracked(d, (92, 601), column, fl, (215, 224, 235, 240) if use_photo else (168, 180, 197, 255), 3)
    fr = _pick_font(EN_BOLD_CANDIDATES, 13)
    right = f"VOL.{vol_show}  /  {brand_en}"
    rw, _, _ = _tracked_metrics(d, right, fr, 3)
    _draw_tracked(d, (W - 92 - rw - 46, 606), right, fr, (205, 214, 226, 230) if use_photo else (140, 153, 172, 255), 3)
    for i in range(3):
        d.rectangle(
            [W - 92 - 30 + i * 11, 606, W - 92 - 24 + i * 11, 612],
            fill=ac + (255 if i == 2 else 110,),
        )

    out_rgb = im.convert("RGB")
    ok, metrics = verify_poster_pixels(out_rgb, allow_photo_bg=use_photo)
    metrics["text_bbox"] = list(t_bbox)
    if not ok:
        raise RuntimeError(f"海报封面像素防裁字/居中校验未通过: {metrics}")
    return out_rgb, {
        "style": "hero-photo-poster-20270101" if use_photo else "poster-system-20261225",
        "font_size": size,
        "accent": ac_hex,
        "kicker": kicker_txt,
        "line1": l1,
        "line2": l2,
        "bg_photo_used": use_photo,
        "bg_photo_path": hero_path_used,
        "pixel_check": metrics,
    }
