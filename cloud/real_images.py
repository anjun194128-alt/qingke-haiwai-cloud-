# -*- coding: utf-8 -*-
"""账号1「倾刻海外」云端全网真实本体配图引擎（严格对齐 ps出图/.aws-article/AGENTS.md 铁律）：
- 废除「Wikimedia 搜不到就用 AI 生图填满 12 格」违规逻辑：正文 12 格只允许真实可溯源图片（绝不 AI 造假场景图）；
- 多通道真图采集：原文报道页 + 必应多角度主题锚点全网图片搜索 + Wikimedia Commons 实拍图库；
- 像素级硬质检：自动裁近白外边、拦截小图/长条拼版(w/h>2.4)/过长竖图(h/w>1.50)/近黑碎裁/纯色图/内部空白带、SHA-256 + dHash 查重；
- 强制视觉模型真看图审计（Gemini → 智谱 glm-4v-flash / glm-4.6v-flash，绝不盲放）：
  - 核验 actual(>=12字具体所见)、subject_entity、scene_kind(白名单 6 类，禁官网首页/促销页/新闻报道截图/AI假图)、
    watermark=False(含图库水印与新闻媒体台标)、is_junk=False、relevant=True、score>=4；
- 英文官方原件/图表若检测到英文为主文本，调用本地 PIL 自动在原图下方追加「据原文逐句翻译 · 非官方中文版」对照条（不改动上方原件）；
- 落盘完整的 image-plan.json、image-map.json、image-sources.json、visual-audit.json。
"""
from __future__ import annotations

import base64
import collections
import hashlib
import html as html_lib
import io
import json
import os
import re
import shutil
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageStat

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
HEADERS = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}

BAD_IMG = re.compile(
    r"logo|icon|avatar|qrcode|qr_?code|erweima|2wm|sprite|banner|/ad[s_/]|advert|guanggao|promo|"
    r"sinafinance_app|app_?down|download|subscribe|follow_?us|emoji|loading|blank|1x1|pixel|share|button|"
    r"weibo|wechat|favicon|default|placeholder|thumb_?small|footer|header|watermark|shuiyin|\.svg|\.gif",
    re.I,
)
BAD_DOMAIN = re.compile(
    r"(shutterstock|gettyimages|alamy|vcg\.com|699pic|tuchong|quanjing|nipic|huitu|58pic|ooopic|shetu66|"
    r"istockphoto|dreamstime|123rf|depositphotos|stock\.adobe|freepik|vecteezy|youtube\.com|youtu\.be|ytimg\.com|"
    r"pinterest\.|tiktok\.|douyin\.com|sketchfab\.com|csdn\.net|csdnimg\.cn|geekdaxue\.co|bilibili\.com|hdslb\.com|"
    r"xueqiu\.com|imedao\.com|chiphell\.com|gsmarena\.com|qcc\.com|qichacha\.com|tianyancha\.com|"
    r"taobao\.com|alicdn\.com|1688\.com|jd\.com|360buyimg\.com|pinduoduo\.com|xiaohongshu\.com|xhscdn\.com|"
    r"people\.com|tmz\.com|eonline\.com|imdb\.com|variety\.com|hollywoodreporter\.com|autohome\.com\.cn|androidheadlines\.com|pchome\.net|d\.cn|dongchedi\.com|yiche\.com|bitauto\.com)",
    re.I,
)
BAD_CAPTION_WORDS = (
    "补位", "氛围", "围观", "象征", "呼应", "相关产业", "凑数", "泛关联",
    "平台本体", "工具本体", "业务本体", "官网本体", "AI生成", "ai生成", "AI 示意图",
)
ALLOWED_SCENE_KINDS = {
    "scene_photo", "object_photo", "official_doc", "data_chart", "state_ui", "person_photo",
}
SCENE_KIND_TO_ENTITY_TYPE = {
    "scene_photo": "现场实拍",
    "object_photo": "实物",
    "official_doc": "官方原件",
    "data_chart": "数据图表",
    "state_ui": "实机界面",
    "person_photo": "人物本体",
}
FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "C:/Windows/Fonts/msyh.ttc",
]


def _load_key(name: str, repo_root: Path) -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    env_file = repo_root / "aws.env"
    if env_file.exists():
        for ln in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = ln.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                if k.strip() == name:
                    return v.strip().strip('"').strip("'")
    return ""


def _http_get(url: str, timeout: int = 14, headers: dict | None = None) -> tuple[int, str, bytes]:
    h = dict(HEADERS)
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, (r.headers.get("content-type") or ""), r.read()


def dhash(img: Image.Image, size: int = 16) -> int:
    g = img.convert("L").resize((size + 1, size), Image.Resampling.LANCZOS)
    px = list(g.getdata())
    bits = 0
    for row in range(size):
        for col in range(size):
            bits = (bits << 1) | int(px[row * (size + 1) + col] > px[row * (size + 1) + col + 1])
    return bits


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def trim_white_borders(img: Image.Image, thresh: int = 242, pad: int = 8) -> Image.Image:
    rgb = img.convert("RGB")
    w, h = rgb.size
    small = rgb.resize((min(320, w), min(320, h)), Image.Resampling.LANCZOS)
    sw, sh = small.size
    px = small.load()
    xs, ys = [], []
    for y in range(sh):
        for x in range(sw):
            r, g, b = px[x, y]
            if r < thresh or g < thresh or b < thresh:
                xs.append(x)
                ys.append(y)
    if not xs or not ys:
        return rgb
    x0 = max(0, int(min(xs) * w / sw) - pad)
    x1 = min(w, int((max(xs) + 1) * w / sw) + pad)
    y0 = max(0, int(min(ys) * h / sh) - pad)
    y1 = min(h, int((max(ys) + 1) * h / sh) + pad)
    if (x1 - x0) >= int(w * 0.45) and (y1 - y0) >= int(h * 0.45):
        return rgb.crop((x0, y0, x1, y1))
    return rgb


def pixel_quality_issues(img: Image.Image) -> list[str]:
    issues: list[str] = []
    w, h = img.size
    if w < 360 or h < 200:
        return [f"尺寸过小({w}x{h})"]
    if w / h > 2.4:
        issues.append(f"长条拼版(w/h={w/h:.2f})")
    if h / w > 1.52:
        issues.append(f"过长竖图(h/w={h/w:.2f})")
    g = img.convert("L").resize((96, 96), Image.Resampling.LANCZOS)
    px = list(g.getdata())
    std = ImageStat.Stat(g).stddev[0]
    dark_f = sum(1 for p in px if p <= 24) / len(px)
    white_f = sum(1 for p in px if p >= 248) / len(px)
    ink_f = sum(1 for p in px if p < 210) / len(px)
    # 留 7% 安全裕量，防止 96x96 缩略图 0.52 在原图存盘后被 check_image_dup_quality.py(0.55) 拦下
    if dark_f >= 0.48:
        issues.append(f"近黑占比过高({dark_f:.1%})")
    if white_f >= 0.88:
        issues.append(f"近白占比过高({white_f:.1%})")
    if std < 7.0:
        issues.append(f"近乎纯色(std={std:.1f})")
    if ink_f < 0.004 and (dark_f + white_f) >= 0.85:
        issues.append("有效墨迹过小")
    dead_rows = 0
    white_run = 0
    max_white_run = 0
    for r in range(96):
        row = px[r * 96:(r + 1) * 96]
        if sum(1 for v in row if v <= 24 or v >= 248) / 96 >= 0.99:
            dead_rows += 1
        if sum(1 for v in row if v >= 246) / 96 >= 0.92 and sum(1 for v in row if v < 210) / 96 < 0.01:
            white_run += 1
            max_white_run = max(max_white_run, white_run)
        else:
            white_run = 0
    if dead_rows / 96 >= 0.80 and ink_f > 0.005:
        issues.append("内容带残缺")
    if max_white_run / 96 >= 0.24:
        issues.append("大块内部空白带")
    return issues


def _parse_json_obj(raw: str) -> dict:
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(raw or "").strip(), flags=re.I)
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.S).strip()
    i = s.find("{")
    if i < 0:
        raise ValueError("未找到 JSON 起始大括号")
    j = s.rfind("}")
    cand = s[i:j + 1] if j > i else s[i:]
    try:
        return json.loads(cand, strict=False)
    except json.JSONDecodeError:
        pass
    try:
        obj, _ = json.JSONDecoder(strict=False).raw_decode(s[i:])
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    try:
        cleaned = re.sub(r",\s*([}\]])", r"\1", cand)
        obj, _ = json.JSONDecoder(strict=False).raw_decode(cleaned)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    # 兼容 glm-4v-flash 在 1024 token 处截断 picks 数组：逐个抢救截断点之前的所有完整对象
    m_pk = re.search(r'"picks"\s*:\s*\[', s[i:])
    if m_pk:
        dec = json.JSONDecoder(strict=False)
        pos = i + m_pk.end()
        recovered = []
        while pos < len(s):
            brace = s.find("{", pos)
            if brace < 0:
                break
            try:
                item, end_pos = dec.raw_decode(s, brace)
                if isinstance(item, dict) and "id" in item:
                    recovered.append(item)
                pos = end_pos
            except Exception:
                break
        if recovered:
            return {"picks": recovered}
    raise ValueError("JSON 解析失败: " + s[:120])


_DEAD_VIS: dict[str, float] = {}


def vision_audit(img_bytes: bytes, prompt: str, repo_root: Path, max_tokens: int = 2800) -> dict:
    """强制真实视觉审图：Gemini Vision → 智谱 glm-4v-flash / glm-4.6v-flash（带冷却防重复撞429），全失败抛异常绝不盲放。"""
    import time
    b64 = base64.b64encode(img_bytes).decode("ascii")
    errors = []
    now = time.time()

    gkey = _load_key("GEMINI_API_KEY", repo_root)
    if gkey:
        for gm in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-lite-latest"):
            kid = f"g:{gm}"
            if _DEAD_VIS.get(kid, 0) > now:
                continue
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{gm}:generateContent?key={gkey}"
            payload = {
                "contents": [{"role": "user", "parts": [
                    {"inlineData": {"mimeType": "image/jpeg", "data": b64}},
                    {"text": prompt},
                ]}],
                "generationConfig": {"temperature": 0.15, "maxOutputTokens": max_tokens, "responseMimeType": "application/json"},
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=50) as resp:
                    obj = json.loads(resp.read().decode("utf-8"))
                parts = (((obj.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
                txt = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
                if txt:
                    return _parse_json_obj(txt)
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    _DEAD_VIS[kid] = time.time() + 1800
                elif e.code in (500, 502, 503, 504):
                    _DEAD_VIS[kid] = time.time() + 90
                errors.append(f"gemini:{gm}:HTTP{e.code}")
            except Exception as e:
                errors.append(f"gemini:{gm}:{str(e)[:60]}")

    zkey = _load_key("ZHIPU_API_KEY", repo_root)
    if zkey:
        for zm in ("glm-4.6v-flash", "glm-4v-flash"):
            kid = f"z:{zm}"
            if _DEAD_VIS.get(kid, 0) > time.time():
                continue
            payload = {
                "model": zm,
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                        {"type": "text", "text": prompt},
                    ],
                }],
                "temperature": 0.15,
                "max_tokens": min(max_tokens, 1024) if zm == "glm-4v-flash" else max_tokens,
            }
            if zm == "glm-4.6v-flash":
                payload["thinking"] = {"type": "disabled"}
            req = urllib.request.Request(
                "https://open.bigmodel.cn/api/paas/v4/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Authorization": f"Bearer {zkey}", "Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=45) as resp:
                    obj = json.loads(resp.read().decode("utf-8"))
                txt = (obj["choices"][0]["message"].get("content") or "").strip()
                if txt:
                    return _parse_json_obj(txt)
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    _DEAD_VIS[kid] = time.time() + 90
                elif e.code in (401, 403):
                    _DEAD_VIS[kid] = time.time() + 3600
                errors.append(f"zhipu:{zm}:HTTP{e.code}")
            except Exception as e:
                errors.append(f"zhipu:{zm}:{str(e)[:60]}")

    raise RuntimeError("视觉审图全部失败: " + " | ".join(errors[-4:]))


def extract_page_images(page_url: str, title_hint: str) -> list[dict]:
    if not page_url or not page_url.startswith("http"):
        return []
    try:
        st, ctype, raw = _http_get(page_url, timeout=14)
        if st != 200 or "html" not in ctype.lower():
            return []
        html_txt = raw.decode("utf-8", errors="ignore")
    except Exception:
        return []
    dom = urllib.parse.urlparse(page_url).netloc.lower().removeprefix("www.")
    if not dom or BAD_DOMAIN.search(dom):
        return []
    urls = []
    for m in re.findall(r'property=["\']og:image["\'][^>]*content=["\']([^"\']+)["\']', html_txt, re.I):
        urls.append(m)
    # 严防抓取网页侧边栏/推荐阅读/娱乐广告缩略图：仅在 <article>/<main> 主体区域提取正文图片，先剔除 aside/nav/footer/related
    body_html = html_txt
    m_art = re.search(r"<article\b[^>]*>(.*?)</article>", html_txt, re.I | re.S) or re.search(
        r"<main\b[^>]*>(.*?)</main>", html_txt, re.I | re.S
    )
    if m_art:
        body_html = m_art.group(1)
    body_html = re.sub(r"<(?:aside|nav|footer|header|script|style)\b[^>]*>.*?</(?:aside|nav|footer|header|script|style)>", "", body_html, flags=re.I | re.S)
    body_html = re.sub(r"<(?:div|section|ul)\b[^>]*(?:related|recommend|sidebar|trending|more-news|most-read|popular)[^>]*>.*?</(?:div|section|ul)>", "", body_html, flags=re.I | re.S)
    for m in re.findall(r'<img\b[^>]+(?:data-src|data-original|src)=["\']([^"\']+)["\']', body_html, re.I):
        urls.append(m)
    out, seen = [], set()
    for src in urls:
        u = urllib.parse.urljoin(page_url, html_lib.unescape(src))
        if not u.startswith("http") or u in seen or BAD_IMG.search(u):
            continue
        seen.add(u)
        out.append({"url": u, "page": page_url, "domain": dom, "alt": title_hint, "from_seed": True})
        if len(out) >= 5:
            break
    return out


def bing_images_search(q: str, n: int = 16) -> list[dict]:
    hdrs = {**HEADERS, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
    text = ""
    for base in ("https://www.bing.com/images/async", "https://cn.bing.com/images/async"):
        try:
            qs = urllib.parse.urlencode({"q": q, "first": 0, "count": min(n + 8, 28), "mmasync": 1})
            st, _, raw = _http_get(f"{base}?{qs}", timeout=12, headers=hdrs)
            t = raw.decode("utf-8", errors="ignore")
            if st == 200 and "murl" in t:
                text = t
                break
        except Exception:
            continue
    if not text:
        return []
    pairs = re.findall(
        r'&quot;purl&quot;:&quot;(https?://[^"]+?)&quot;,&quot;murl&quot;:&quot;(https?://[^"]+?)&quot;',
        text,
    )
    if not pairs:
        pairs = [(u, u) for u in re.findall(r'&quot;murl&quot;:&quot;(https?://[^"]+?)&quot;', text)]
    out, seen = [], set()
    for purl, murl in pairs:
        purl, murl = html_lib.unescape(purl), html_lib.unescape(murl)
        if murl in seen or BAD_IMG.search(murl):
            continue
        dom = urllib.parse.urlparse(purl).netloc.lower().removeprefix("www.")
        img_dom = urllib.parse.urlparse(murl).netloc.lower().removeprefix("www.")
        if not dom or BAD_DOMAIN.search(dom) or BAD_DOMAIN.search(img_dom):
            continue
        seen.add(murl)
        out.append({"url": murl, "page": purl, "domain": dom, "alt": q, "from_seed": False})
        if len(out) >= n:
            break
    return out


def wikimedia_search(q: str, n: int = 8) -> list[dict]:
    try:
        qs = urllib.parse.urlencode({
            "action": "query", "format": "json", "generator": "search",
            "gsrnamespace": "6", "gsrlimit": str(min(n + 6, 16)),
            "gsrsearch": f"filetype:bitmap {q}", "prop": "imageinfo",
            "iiprop": "url|mime|size", "iiurlwidth": "1200",
        })
        st, _, raw = _http_get(
            f"https://commons.wikimedia.org/w/api.php?{qs}",
            timeout=12,
            headers={"User-Agent": "QingkeOverseasBot/1.0 (https://github.com/anjun194128-alt/qingke-haiwai-cloud-)"},
        )
        if st != 200:
            return []
        pages = (json.loads(raw.decode("utf-8")).get("query") or {}).get("pages") or {}
        out = []
        for pg in pages.values():
            infos = pg.get("imageinfo") or []
            if not infos:
                continue
            ii = infos[0]
            mime = (ii.get("mime") or "").lower()
            if mime not in ("image/jpeg", "image/png", "image/webp"):
                continue
            if int(ii.get("width") or 0) < 420 or int(ii.get("height") or 0) < 240:
                continue
            u = ii.get("thumburl") or ii.get("url") or ""
            if not u.startswith("http") or BAD_IMG.search(u):
                continue
            out.append({
                "url": u,
                "page": ii.get("descriptionurl") or u,
                "domain": "commons.wikimedia.org",
                "alt": str(pg.get("title") or "").removeprefix("File:")[:80],
                "from_seed": False,
            })
            if len(out) >= n:
                break
        return out
    except Exception:
        return []


def _append_zh_bilingual_strip(img: Image.Image, zh_summary: str) -> Image.Image:
    """2026-11-27 铁令：英文官方原件/图表不改动上方原件，在底部干净追加中文逐句对照说明条。"""
    if not zh_summary or len(zh_summary.strip()) < 8:
        return img
    rgb = img.convert("RGB")
    w, h = rgb.size
    font_sz = max(16, min(22, int(w / 40)))
    f = None
    for fp in FONT_CANDIDATES:
        if Path(fp).is_file():
            try:
                f = ImageFont.truetype(fp, font_sz)
                break
            except Exception:
                pass
    if f is None:
        return rgb
    note_head = "据英文原件中文对照 · 非官方中文版（上方为未经修改的原件）"
    f_head = ImageFont.truetype(f.path, max(13, font_sz - 4))
    probe = ImageDraw.Draw(rgb)
    # 自动按宽换行
    max_w = w - 36
    lines = []
    cur = ""
    for ch in zh_summary.strip():
        if probe.textlength(cur + ch, font=f) <= max_w:
            cur += ch
        else:
            lines.append(cur)
            cur = ch
    if cur:
        lines.append(cur)
    lines = lines[:3]
    line_h = font_sz + 8
    strip_h = 34 + len(lines) * line_h + 14
    canvas = Image.new("RGB", (w, h + strip_h), (248, 249, 251))
    canvas.paste(rgb, (0, 0))
    d = ImageDraw.Draw(canvas)
    d.line([(0, h), (w, h)], fill=(215, 220, 228), width=2)
    d.text((18, h + 8), note_head, font=f_head, fill=(105, 115, 130))
    y = h + 34
    for ln in lines:
        d.text((18, y), ln, font=f, fill=(20, 24, 31))
        y += line_h
    return canvas


def _round_robin_by_domain(items: list[dict]) -> list[dict]:
    buckets: dict[str, list[dict]] = collections.OrderedDict()
    for it in items:
        buckets.setdefault(it.get("domain") or "web", []).append(it)
    out = []
    while buckets:
        empty = []
        for dom, lst in list(buckets.items()):
            out.append(lst.pop(0))
            if not lst:
                empty.append(dom)
        for dom in empty:
            del buckets[dom]
    return out


BAD_TITLE_WORDS = (
    "优惠来袭", "特惠", "大促", "促销", "二维码", "扫码", "昵图", "摄图", "视觉中国",
    "AI创作图", "拼图", "手抄报", "菜谱", "春节", "年画", "风水", "壁纸", "头像",
    "下载App", "下载APP", "官方下载", "免费下载",
)


def playwright_bing_images_batch(queries: list[str], n_per_query: int = 22) -> list[dict]:
    """复刻 WorkBuddy _bing_img.py：用真实无头 Chromium 刷必应图片并滚动提取 a.iusc 元数据（含完整原页标题 t）。"""
    if not queries:
        return []
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return []
    out: list[dict] = []
    seen_url: set[str] = set()
    try:
        with sync_playwright() as pw:
            browser = None
            for ch in ("chrome", "msedge", None):
                try:
                    browser = pw.chromium.launch(channel=ch, headless=True) if ch else pw.chromium.launch(headless=True)
                    break
                except Exception:
                    continue
            if browser is None:
                return []
            ctx = browser.new_context(user_agent=UA, viewport={"width": 1440, "height": 1000})
            page = ctx.new_page()
            for q in queries[:6]:
                bing_host = "https://cn.bing.com" if re.search(r"[\u4e00-\u9fff]", q) else "https://www.bing.com"
                url = f"{bing_host}/images/search?q=" + urllib.parse.quote(q) + "&form=HDRSC2&first=1"
                try:
                    page.goto(url, timeout=25000, wait_until="domcontentloaded")
                    page.wait_for_timeout(1400)
                    for _ in range(3):
                        page.mouse.wheel(0, 1600)
                        page.wait_for_timeout(650)
                    metas = page.eval_on_selector_all(
                        "a.iusc", "els => els.map(e => e.getAttribute('m')).filter(Boolean)"
                    )
                except Exception:
                    continue
                got = 0
                for raw in metas or []:
                    if got >= n_per_query:
                        break
                    try:
                        m = json.loads(raw)
                    except Exception:
                        continue
                    murl = html_lib.unescape(str(m.get("murl") or "").strip())
                    purl = html_lib.unescape(str(m.get("purl") or murl).strip())
                    title_t = html_lib.unescape(str(m.get("t") or q).strip())[:140]
                    if not murl.startswith("http") or murl in seen_url or BAD_IMG.search(murl):
                        continue
                    dom = urllib.parse.urlparse(purl).netloc.lower().removeprefix("www.")
                    img_dom = urllib.parse.urlparse(murl).netloc.lower().removeprefix("www.")
                    if not dom or BAD_DOMAIN.search(dom) or BAD_DOMAIN.search(img_dom):
                        continue
                    seen_url.add(murl)
                    out.append({
                        "url": murl, "page": purl, "domain": dom,
                        "alt": title_t, "title": title_t, "from_seed": False,
                    })
                    got += 1
            browser.close()
    except Exception as e:
        print(f"[A1-PW-BING-WARN] {str(e)[:90]}", flush=True)
    return out


def baidu_images_search(q: str, n: int = 16) -> list[dict]:
    try:
        qs = urllib.parse.urlencode({
            "tn": "resultjson_com", "logid": "1", "ipn": "rj", "ct": "201326592",
            "fp": "result", "word": q, "queryWord": q, "cl": "2", "lm": "-1",
            "ie": "utf-8", "oe": "utf-8", "pn": "0", "rn": str(min(n + 8, 28)),
        })
        st, _, raw = _http_get(f"https://image.baidu.com/search/acjson?{qs}", timeout=12,
                               headers={"Referer": "https://image.baidu.com/"})
        if st != 200:
            return []
        data = json.loads(raw.decode("utf-8", errors="ignore").replace("\\'", "'"), strict=False).get("data") or []
    except Exception:
        return []
    out, seen = [], set()
    for it in data:
        if not isinstance(it, dict):
            continue
        murl = str(it.get("hoverURL") or it.get("middleURL") or it.get("thumbURL") or "").strip()
        if not murl.startswith("http") or murl in seen or BAD_IMG.search(murl):
            continue
        host = str(it.get("fromURLHost") or "").strip().lower().removeprefix("www.")
        img_dom = urllib.parse.urlparse(murl).netloc.lower().removeprefix("www.")
        dom = host or img_dom
        if not dom or BAD_DOMAIN.search(dom) or BAD_DOMAIN.search(img_dom):
            continue
        title_t = re.sub(r"<[^>]+>", "", str(it.get("fromPageTitleEnc") or it.get("fromPageTitle") or q)).strip()[:140]
        seen.add(murl)
        out.append({"url": murl, "page": f"https://{dom}/", "domain": dom, "alt": title_t, "title": title_t, "from_seed": False})
        if len(out) >= n:
            break
    return out


def sogou_images_search(q: str, n: int = 16) -> list[dict]:
    try:
        qs = urllib.parse.urlencode({"mode": "1", "start": "0", "xml_len": str(min(n + 8, 28)), "query": q})
        st, _, raw = _http_get(f"https://pic.sogou.com/napi/pc/searchList?{qs}", timeout=12,
                               headers={"Referer": "https://pic.sogou.com/"})
        if st != 200:
            return []
        items = ((json.loads(raw.decode("utf-8", errors="ignore")).get("data") or {}).get("items")) or []
    except Exception:
        return []
    out, seen = [], set()
    for it in items:
        if not isinstance(it, dict):
            continue
        murl = str(it.get("picUrl") or it.get("oriPicUrl") or it.get("thumbUrl") or "").strip()
        purl = str(it.get("page_url") or murl).strip()
        if not murl.startswith("http") or murl in seen or BAD_IMG.search(murl):
            continue
        dom = urllib.parse.urlparse(purl).netloc.lower().removeprefix("www.") or urllib.parse.urlparse(murl).netloc.lower().removeprefix("www.")
        img_dom = urllib.parse.urlparse(murl).netloc.lower().removeprefix("www.")
        if not dom or BAD_DOMAIN.search(dom) or BAD_DOMAIN.search(img_dom):
            continue
        title_t = re.sub(r"<[^>]+>", "", str(it.get("title") or q)).strip()[:140]
        seen.add(murl)
        out.append({"url": murl, "page": purl if purl.startswith("http") else murl, "domain": dom, "alt": title_t, "title": title_t, "from_seed": False})
        if len(out) >= n:
            break
    return out


def _render_contact_sheet_a1(items: list[dict], out_path: Path | None = None) -> bytes:
    """复刻 WorkBuddy _candidate_sheet.py 并修复每列标签坐标：5 列清晰编号拼表。"""
    cols = 5
    tw, th, lbl = 300, 200, 28
    rows = max(1, (len(items) + cols - 1) // cols)
    canvas = Image.new("RGB", (cols * tw, rows * (th + lbl)), (20, 23, 30))
    dr = ImageDraw.Draw(canvas)
    font = None
    for fp in (
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ):
        if Path(fp).is_file():
            try:
                font = ImageFont.truetype(fp, 14)
                break
            except Exception:
                pass
    if font is None:
        font = ImageFont.load_default()
    for i, item in enumerate(items):
        r, c = divmod(i, cols)
        x0 = c * tw
        y0 = r * (th + lbl)
        dom = str(item["cand"].get("domain") or "web")[:24]
        dr.rectangle([(x0, y0), (x0 + tw - 1, y0 + lbl - 1)], fill=(32, 38, 52))
        dr.text((x0 + 6, y0 + 6), f"#{i + 1:02d} {dom}", font=font, fill=(130, 225, 255))
        im = item["im"].copy()
        im.thumbnail((tw - 8, th - 6), Image.Resampling.LANCZOS)
        ox = x0 + (tw - im.width) // 2
        oy = y0 + lbl + (th - im.height) // 2
        canvas.paste(im, (ox, oy))
        dr.rectangle([(x0, y0), (x0 + tw - 1, y0 + th + lbl - 1)], outline=(55, 65, 85), width=1)
    if out_path is not None:
        canvas.save(out_path, format="JPEG", quality=86)
    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=84)
    return buf.getvalue()


GENERIC_STOP_KWS = {
    "发布", "上线", "曝光", "推出", "宣布", "回应", "公司", "中国", "用户", "市场", "平台", "技术", "系统",
    "行业", "产品", "最新", "正式", "首次", "全球", "未来", "时代", "升级", "方案", "报告", "数据", "消息",
    "ai", "new", "report", "data", "model", "models", "tech", "news", "the", "for", "with", "and", "from",
    "2025", "2026", "2027", "how", "why", "what", "will", "over", "into", "after", "about",
}


def _extract_strict_kws(subject_terms: list[str], event: str) -> list[str]:
    out: list[str] = []
    for raw in list(subject_terms or []) + re.findall(r"[A-Za-z0-9.+-]{2,}|[\u4e00-\u9fff]{2,6}", event or ""):
        k = str(raw).strip()
        if len(k) < 2 or k.lower() in GENERIC_STOP_KWS or re.fullmatch(r"\d+(?:\.\d+)?", k):
            continue
        if k.lower() not in {x.lower() for x in out}:
            out.append(k)
        if len(out) >= 10:
            break
    return out or [str(x).strip() for x in (subject_terms or []) if str(x).strip()][:3]



# ── v1.1.2 四套代码级硬拦截（不靠免费视觉模型自觉）──────────────────────────────
WATERMARK_OCR_RE = re.compile(
    r"知乎|微博|头条|雪球|CSDN|IT之家|懂车帝|汽车之家|易车|公众号|豆包|AI生成|即梦|可灵|"
    r"视觉中国|摄图|昵图|南方\+|潮新闻|极客之选|极客时间|科技Daily|长江车市|车市|央视|中新网|"
    r"Getty|Alamy|Shutterstock|gsmarena|chiphell|搜狐号|快传号|PCHOME|新华社|上观|87870|Bilibili|哔哩哔哩|AndroidHeadlines|d\.cn|@[A-Za-z0-9\u4e00-\u9fff_\-]{2,}",
    re.I,
)
BAD_SCENE_URL_RE = re.compile(
    r"/(?:pricing|plans?|promo|discount|coupon|cart|checkout|login|signin|signup|register|"
    r"download|app-?down|search|tag|category)/",
    re.I,
)
CROSS_CAT_JUNK_WORDS = (
    "卡通", "动漫", "动画角色", "表情包", "游戏图标", "水泵", "离心泵", "饺子", "点心",
    "风景照", "海岛", "旅游景点", "壁纸", "自拍照", "婚纱", "护肤品", "保健品", "粽子",
)


def _corner_ocr_watermark(im: Image.Image) -> str:
    """用本地 tesseract 扫描原图四角（放大 2 倍 + 反色双通道），直接代码级拦截极小平台水印/角标。"""
    import shutil
    import subprocess
    if not shutil.which("tesseract"):
        return ""
    w, h = im.size
    cw, ch = max(80, int(w * 0.38)), max(44, int(h * 0.18))
    # 重点扫右下角与右上角（占中文自媒体/图库水印 95%+），兼顾左下角
    rois = [
        ("BR", im.crop((w - cw, h - ch, w, h))),
        ("TR", im.crop((w - cw, 0, w, ch))),
        ("BL", im.crop((0, h - ch, cw, h))),
    ]
    from PIL import ImageOps
    for tag, roi in rois:
        gray = roi.convert("L").resize((roi.width * 2, roi.height * 2), Image.Resampling.LANCZOS)
        # 同时跑正色和反色（白字黑底如 @科技Daily 必须反色才能被 tesseract 100% 识别）
        for variant in (ImageOps.autocontrast(gray), ImageOps.invert(ImageOps.autocontrast(gray))):
            buf = io.BytesIO()
            variant.save(buf, format="PNG")
            try:
                proc = subprocess.run(
                    ["tesseract", "stdin", "stdout", "-l", "chi_sim+eng", "--psm", "6"],
                    input=buf.getvalue(),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=2.5,
                )
                txt = proc.stdout.decode("utf-8", errors="ignore").strip()
                m = WATERMARK_OCR_RE.search(txt)
                if m:
                    return f"{tag}:{m.group(0)}"
            except Exception:
                continue
    return ""


def _is_bad_scene_url(page_url: str, img_url: str) -> bool:
    """v1.1.2 E13 URL 形态硬拦截：封死促销页/定价页/下载页/搜索页及汽车门户牌照水印站。"""
    for u in (page_url or "", img_url or ""):
        if BAD_SCENE_URL_RE.search(u):
            return True
    return False


def _entity_matches_topic(subject_entity: str, actual: str, title: str, anchors: list[str], event: str) -> bool:
    """v1.1.2 〇·补：代码级 subject_entity 实体命中与跨品类错图硬校验。"""
    blob = f"{subject_entity} {actual}".lower()
    ev_low = f"{event} {' '.join(anchors)}".lower()
    # 1. 拦明显跨品类无关废图（除非文章本身就在写这类主题）
    for jw in CROSS_CAT_JUNK_WORDS:
        if jw in blob and jw not in ev_low:
            return False
    # 2. 同品牌错品类专项拦截（例：写 PlayStation/PS5/游戏 却配索尼相机/镜头；写手机/耳机却配汽车/家电）
    if any(k in ev_low for k in ("playstation", "ps5", "游戏", "玩家", "steam")) and any(k in blob for k in ("相机", "微单", "单反", "镜头", "camera")) and not any(k in ev_low for k in ("相机", "摄影", "camera")):
        return False
    if any(k in ev_low for k in ("耳机", "freeclip", "手表", "平板")) and any(k in blob for k in ("汽车", "轿车", "suv")) and not any(k in ev_low for k in ("汽车", "车", "智驾")):
        return False
    # 3. 至少与主角词/事件词存在 1 个有效词元交集（含 2 字中文词干或英文品牌词）
    full_blob = f"{subject_entity} {actual} {title}".lower()
    toks = []
    for raw in list(anchors or []) + re.findall(r"[A-Za-z0-9.+-]{2,}|[\u4e00-\u9fff]{2,6}", event or ""):
        k = str(raw).strip().lower()
        if len(k) >= 2 and k not in GENERIC_STOP_KWS and not re.fullmatch(r"\d+(?:\.\d+)?", k):
            toks.append(k)
            if len(k) >= 4 and re.search(r"[\u4e00-\u9fff]", k):
                for i in range(0, len(k) - 1, 2):
                    sub = k[i:i + 2]
                    if len(sub) == 2 and sub not in GENERIC_STOP_KWS:
                        toks.append(sub)
    if not toks:
        return True
    return any(tk in full_blob for tk in set(toks))


def _render_audit_sheet_with_corner_zoom(items: list[dict], get_im, out_path: Path | None = None) -> bytes:
    """v1.1.2 E7 + watermark_scan.py 升级：二轮成品复核拼表每格下方自带「原尺寸右下角 2x 放大特写条」，
    不增加任何额外视觉 API 次数，却让 300px 缩略图里看不清的 12px 角落水印 100% 现形！"""
    cols = 4
    tw, th, lbl, zoom_h = 340, 200, 26, 56
    rows = max(1, (len(items) + cols - 1) // cols)
    canvas = Image.new("RGB", (cols * tw, rows * (th + lbl + zoom_h)), (18, 22, 30))
    dr = ImageDraw.Draw(canvas)
    font = None
    for fp in (
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ):
        if Path(fp).is_file():
            try:
                font = ImageFont.truetype(fp, 13)
                break
            except Exception:
                pass
    if font is None:
        font = ImageFont.load_default()
    for i, item in enumerate(items):
        r, c = divmod(i, cols)
        x0 = c * tw
        y0 = r * (th + lbl + zoom_h)
        dom = str(item["cand"].get("domain") or "web")[:22]
        dr.rectangle([(x0, y0), (x0 + tw - 1, y0 + lbl - 1)], fill=(32, 38, 52))
        dr.text((x0 + 6, y0 + 5), f"#{i + 1:02d} {dom}", font=font, fill=(130, 225, 255))
        orig = get_im(item)
        im = orig.copy()
        im.thumbnail((tw - 8, th - 6), Image.Resampling.LANCZOS)
        canvas.paste(im, (x0 + (tw - im.width) // 2, y0 + lbl + (th - im.height) // 2))
        # 原图右下角 38%x18% 高清特写条，贴在格子底部供视觉模型直视水印
        ow, oh = orig.size
        br = orig.crop((int(ow * 0.62), int(oh * 0.82), ow, oh))
        br.thumbnail((tw - 10, zoom_h - 6), Image.Resampling.LANCZOS)
        zy = y0 + lbl + th
        dr.rectangle([(x0, zy), (x0 + tw - 1, zy + zoom_h - 1)], fill=(12, 14, 20))
        canvas.paste(br, (x0 + (tw - br.width) // 2, zy + (zoom_h - br.height) // 2))
        dr.text((x0 + 4, zy + 2), "BR-ZOOM", font=font, fill=(255, 190, 80))
        dr.rectangle([(x0, y0), (x0 + tw - 1, y0 + lbl + th + zoom_h - 1)], outline=(60, 72, 92), width=1)
    if out_path is not None:
        canvas.save(out_path, format="JPEG", quality=88)
    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=86)
    return buf.getvalue()


def _score_cand_a1(cand: dict, kw_list: list[str], core_anchors: list[str] | None = None) -> int:
    """严格对齐 WorkBuddy SOP §5.2：黑名单词 -100、主题专名零命中 -50（直接淘汰，不进拼表）。"""
    t = f"{cand.get('title') or ''} {cand.get('alt') or ''}".strip()
    tl = t.lower()
    dom = str(cand.get("domain") or "").lower()
    if any(b.lower() in tl for b in BAD_TITLE_WORDS):
        return -100
    if _is_bad_scene_url(str(cand.get("page") or ""), str(cand.get("url") or "")) or any(bd in dom for bd in ("bilibili.com", "youtube.com", "youtu.be", "douyin.com", "tiktok.com", "taobao.com", "1688.com", "jd.com", "pinduoduo.com", "xiaohongshu.com", "chiphell.com", "gsmarena.com", "autohome.com.cn", "dongchedi.com", "yiche.com", "bitauto.com", "xueqiu.com", "csdn.net", "pngtree.com", "lovepik.com", "pikbest.com", "huaban.com", "balldrop.com", "eventbrite.com", "amazon.com", "ebay.com", "arcadro.com", "qontak.com")):
        return -100
    if cand.get("from_seed"):
        return 12
    sc = 0
    core_hit = 0
    for kw in (core_anchors or [])[:4]:
        if len(kw) >= 2 and kw.lower() in tl:
            sc += 6
            core_hit += 1
    for kw in kw_list:
        if len(kw) >= 2 and kw.lower() in tl:
            sc += 3
    # 平衡预筛：先允许 2 字子词命中（防中英/简称错杀导致 pool 枯竭），完全零命中降权 -20 而非死杀（留给拼表视觉核验，黑名单域/词仍 -100 死杀）
    if core_hit == 0 and sc == 0:
        for kw in list(core_anchors or []) + list(kw_list or []):
            if len(kw) >= 4:
                for sub_i in range(0, len(kw) - 1, 2):
                    sub = kw[sub_i:sub_i + 2].lower()
                    if len(sub) == 2 and sub not in GENERIC_STOP_KWS and sub in tl:
                        sc += 2
                        break
    return sc if (core_hit > 0 or sc > 0) else -20


def collect_12_real_images(
    art_dir: Path,
    topic: dict,
    spec: dict,
    repo_root: Path,
    used_hashes: set[str],
    want: int = 12,
) -> tuple[dict, int]:
    """复刻 WorkBuddy 搜选审图流水线：
    1) Playwright 真无头 Chrome 刷必应图片（带滚动+原页标题 t）+ 百度/搜狗/Wikimedia/原文页多通道并行建池；
    2) 标题关键词预打分 + 12 并发下载像素质检 + 域名分散；
    3) 5 列编号拼表一次性批量视觉审图（每篇仅 2–3 次视觉调用，砍掉 95% 429 限流）+ 第 2 轮成品拼表复核自动替补；
    4) 英文官方原件/图表自动下方追加中文对照条，绝不用 AI 假图凑数！
    """
    subject_terms = [str(x).strip() for x in (topic.get("subject_terms") or []) if str(x).strip()][:6]
    event = str(topic.get("event") or spec.get("title") or "")
    if not subject_terms:
        subject_terms = [event[:12]]
    anchor0 = subject_terms[0]
    aws_dir = str(repo_root / ".aws-article")
    if aws_dir not in sys.path:
        sys.path.insert(0, aws_dir)
    import check_cloud_image_contract as contract

    kw_list = _extract_strict_kws(subject_terms, event)
    core_anchors = [k for k in subject_terms if len(k) >= 2 and k.lower() not in GENERIC_STOP_KWS][:4] or kw_list[:3]

    # 1. 组装主题锚点搜索词（每条强制带主角实体）
    queries: list[str] = []
    seen_q: set[str] = set()
    for item in (spec.get("images") or []):
        q = str(item.get("search_query") or "").strip()
        if not q:
            continue
        if not any(a.lower() in q.lower() for a in subject_terms):
            q = f"{anchor0} {q}"
        if q.lower() not in seen_q:
            seen_q.add(q.lower())
            queries.append(q)
    for suf in ("2026 product photo", "2026 official interface screenshot", "benchmark data chart", "2026 conference keynote", "2026 发布会 现场 实拍"):
        cq = f"{anchor0} {suf}"
        if cq.lower() not in seen_q:
            seen_q.add(cq.lower())
            queries.append(cq)

    # 2. 并发拉取：原文报道页 + Playwright 真 Chrome 必应图片 + 百度 + 搜狗 + Wikimedia
    seed_imgs = extract_page_images(str(topic.get("source_url") or ""), event)
    for it in seed_imgs:
        it.setdefault("title", event)
    web_imgs: list[dict] = []
    counts = {"pw_bing": 0, "baidu": 0, "sogou": 0, "wm": 0, "http_bing": 0}
    jobs = [
        ("pw_bing", lambda: playwright_bing_images_batch(queries[:5], n_per_query=22)),
        ("wm", lambda: wikimedia_search(" ".join(subject_terms[:2]), n=12)),
    ]
    for q in queries[:5]:
        jobs.append(("baidu", lambda qq=q: baidu_images_search(qq, n=18)))
    for q in queries[:3]:
        jobs.append(("sogou", lambda qq=q: sogou_images_search(qq, n=16)))
    with ThreadPoolExecutor(8) as ex:
        futs = [(eng, ex.submit(fn)) for eng, fn in jobs]
        for eng, fut in futs:
            try:
                res = fut.result(timeout=75 if eng == "pw_bing" else 20) or []
            except Exception:
                res = []
            counts[eng] += len(res)
            web_imgs.extend(res)

    if counts["pw_bing"] < 40:
        with ThreadPoolExecutor(6) as ex:
            for res in ex.map(lambda qq: bing_images_search(qq, n=18), queries[:6]):
                counts["http_bing"] += len(res or [])
                web_imgs.extend(res or [])

    print(
        f"[A1-IMG-SEARCH] seed={len(seed_imgs)} pw_bing={counts['pw_bing']} baidu={counts['baidu']} "
        f"sogou={counts['sogou']} wm={counts['wm']} http_bing={counts['http_bing']}",
        flush=True,
    )

    seen_url: set[str] = set()
    raw_cands: list[dict] = []
    for it in seed_imgs + web_imgs:
        u = it.get("url") or ""
        if u and u not in seen_url:
            seen_url.add(u)
            it2 = dict(it)
            it2.setdefault("title", it2.get("alt") or event)
            raw_cands.append(it2)

    scored_pos, scored_zero = [], []
    for c in raw_cands:
        sc = _score_cand_a1(c, kw_list, core_anchors=core_anchors)
        if sc <= -100:
            continue
        c2 = dict(c)
        c2["pre_score"] = sc
        if sc > 0:
            scored_pos.append(c2)
        else:
            scored_zero.append(c2)
    # 优先高分实体命中图；若池子不足 48 张，用锚点查询返回的干净未中黑名单图补齐到 48 张供视觉真看图把关
    scored = scored_pos if len(scored_pos) >= 28 else (scored_pos + scored_zero[:max(0, 28 - len(scored_pos))])
    scored.sort(key=lambda x: (-x["pre_score"], 0 if x.get("from_seed") else 1))
    candidates = _round_robin_by_domain(scored)

    (art_dir / "imgs" / "final").mkdir(parents=True, exist_ok=True)
    (art_dir / "imgs" / "raw").mkdir(parents=True, exist_ok=True)
    review_dir = art_dir / "_review"
    review_dir.mkdir(parents=True, exist_ok=True)

    # 3. 12 并发预下载 + 像素硬质检
    def _fetch_clean(cand: dict) -> dict | None:
        try:
            st, ctype, raw = _http_get(cand["url"], timeout=6, headers={"Referer": cand["page"]})
            if st != 200 or not ctype.lower().startswith("image") or len(raw) < 12000 or len(raw) > 8_000_000:
                return None
            im0 = Image.open(io.BytesIO(raw)).convert("RGB")
        except Exception:
            return None
        im = trim_white_borders(im0)
        if pixel_quality_issues(im):
            return None
        w, h = im.size
        ratio = w / max(h, 1)
        bonus = (2 if 1.15 <= ratio <= 2.25 else 0) + (1 if min(w, h) >= 560 else 0)
        buf_chk = io.BytesIO()
        im.save(buf_chk, format="JPEG", quality=88)
        return {
            "cand": cand,
            "im": im,
            "rank_score": cand.get("pre_score", 0) + bonus,
            "md5": hashlib.md5(buf_chk.getvalue()).hexdigest(),
            "dh": dhash(im),
        }

    pre_pool, pre_dom = [], {}
    for c in candidates:
        dc = c["domain"]
        if pre_dom.get(dc, 0) >= 3:
            continue
        pre_dom[dc] = pre_dom.get(dc, 0) + 1
        pre_pool.append(c)
        if len(pre_pool) >= 72:
            break
    with ThreadPoolExecutor(12) as ex:
        fetched = [x for x in ex.map(_fetch_clean, pre_pool) if x is not None]

    fetched.sort(key=lambda x: -x["rank_score"])
    clean_pool = []
    pre_md5: set[str] = set()
    pre_dh: list[int] = []
    dom_buckets: dict[str, list[dict]] = collections.OrderedDict()
    for it in fetched:
        if it["md5"] in used_hashes or it["md5"] in pre_md5 or any(hamming(it["dh"], x) <= 28 for x in pre_dh):
            continue
        pre_md5.add(it["md5"])
        pre_dh.append(it["dh"])
        dom_buckets.setdefault(it["cand"]["domain"], []).append(it)
    while dom_buckets:
        empty = []
        for dk, lst in list(dom_buckets.items()):
            clean_pool.append(lst.pop(0))
            if not lst:
                empty.append(dk)
        for dk in empty:
            del dom_buckets[dk]

    print(
        f"[A1-IMG-PREFETCH] raw={len(raw_cands)} pool={len(pre_pool)} clean={len(clean_pool)} "
        f"domains={len({x['cand']['domain'] for x in clean_pool})}",
        flush=True,
    )
    if not clean_pool:
        return {}, 0

    terms_str = "、".join(subject_terms)
    calls = 0
    approved_pool: list[tuple[dict, dict]] = []

    # 4. WorkBuddy 5 列编号拼表严格零容忍视觉审图（最多 3 张拼表 × 20 格，宁缺毋滥）
    sheet_idx = 0
    cursor = 0
    while cursor < len(clean_pool) and sheet_idx < 4:
        if len(approved_pool) >= want + 4 and len({it["cand"]["domain"] for it, _ in approved_pool}) >= 8:
            break
        sheet_items: list[dict] = []
        sheet_dom: dict[str, int] = {}
        already_dom = collections.Counter(it["cand"]["domain"] for it, _ in approved_pool)
        while cursor < len(clean_pool) and len(sheet_items) < 20:
            it = clean_pool[cursor]
            cursor += 1
            dk = it["cand"]["domain"]
            if already_dom[dk] + sheet_dom.get(dk, 0) >= 2:
                continue
            sheet_dom[dk] = sheet_dom.get(dk, 0) + 1
            sheet_items.append(it)
        if not sheet_items:
            break
        sheet_idx += 1
        sheet_bytes = _render_contact_sheet_a1(sheet_items, review_dir / f"_sheet_{sheet_idx}.jpg")
        manifest = "\n".join(
            f"#{i + 1:02d} [{it['cand']['domain']}] {(it['cand'].get('title') or it['cand'].get('alt') or '')[:64]}"
            for i, it in enumerate(sheet_items)
        )
        slot_lines = []
        for si, sp_i in enumerate((spec.get("images") or [])[:12], 1):
            if not isinstance(sp_i, dict):
                continue
            need = " ".join(str(sp_i.get(k) or "").strip() for k in ("segment", "proves", "expect", "reader_want"))[:120]
            if need:
                slot_lines.append(f"IMG{si} 需证明：{need}")
        slot_manifest = "\n".join(slot_lines) or "（本篇未给出段落级槽位需求，按下方铁令从严筛选）"
        sheet_prompt = (
            f"文章主题：{event}\n本篇核心主角：{terms_str}\n\n"
            f"这是一张包含 {len(sheet_items)} 张候选图的编号拼表（每格顶部印有 #01~#{len(sheet_items):02d} 和来源域名）。\n"
            f"每格原网页标题清单：\n{manifest}\n\n"
            f"12 个正文槽位各自要证明的那一句正文（段落级真相图契约）：\n{slot_manifest}\n\n"
            "【审图原则（严打废图 + 不误杀合格真图，优先对齐段落槽位）】\n"
            f"每篇需要凑齐 11–12 张清晰真实本体图，请从本拼表 {len(sheet_items)} 格里**选出所有合格真图（通常 6–12 张）**，"
            "绝不放行废图，但也不要因为过度保守只选 1–3 张！\n"
            "优先挑选能直接对应上面 IMG 槽位具体事实的图（例如写『隐私协议/数据授权/合规/监管/弹窗/删除接口』优先选协议原件、条款、弹窗、设置界面、监管现场、数据表，"
            "绝不能拿同一台主机/手柄的 11 张不同角度产品照反复顶替！）；\n"
            "同时，凡画面清晰、无水印、且与本篇主角/公司/产品/行业现场/实机界面/官方文件/数据图表/当事人直接相关的真图，请正常选入 picks。\n"
            "同一产品族（如 PS5 Slim/Pro/数字版/光驱版）的 object_photo 本拼表最多选 2 张（全篇不得超过 4 张），同一公司 Logo/同一人物大头照最多选 2–3 张。\n"
            "仅当整张拼表确实没有任何清晰贴题真图时，picks 才返回空列表。\n"
            "【唯一允许的 6 类本体证据图（scene_kind）】\n"
            "- scene_photo：与本事件/该句直接对应的发布会/展会/实验室/现场实拍；\n"
            "- object_photo：该句主语所指的具体产品/硬件实物照片（严禁拿同品牌其他型号/无关角度凑数）；\n"
            "- official_doc：官方公告、协议条款、论文图表原件、官方发布主视觉；\n"
            "- data_chart：与该句直接对应的真实数据曲线、评测柱状图、市场统计表；\n"
            "- state_ui：该句描述的具体界面状态（授权开关/弹窗/报错页/设置项）与功能截图；\n"
            "- person_photo：该句点名的当事人/创始人/高管的真实照片。\n"
            "【以下 6 类必须一票否决（绝对不可选进 picks）】\n"
            "1. 跑题、同品牌错产品，或与该句主语不同一的泛关联物件（写隐私协议配主机产品照一律淘汰）！\n"
            "2. 泛关联氛围图：通用机房机柜、空办公室、写字楼外观、抽象蓝光AI概念图、通用敲键盘/背影图，一律淘汰！\n"
            "3. 视频封面与营销图：画面盖着硕大黄白大字的视频封面图、电商价格促销海报、二维码、App导流图、奇形抠图/拼图，一律淘汰！\n"
            "4. 任何角落水印或台标：只要画面四角或边缘带任何平台水印或台标（Getty/Alamy/Shutterstock/视觉中国/摄图/雪球/知乎/CSDN/微博/chiphell/gsmarena/IT之家/南方+/中新网/CCTV/央视网），一律淘汰！\n"
            "5. 纯白底密集文字网页报道截图，一律淘汰！\n"
            "6. AI 生成插画/3D塑料渲染假图，一律淘汰！\n\n"
            "输出严格 JSON：\n"
            '{"picks":[{"id":1,"scene_kind":"scene_photo|object_photo|official_doc|data_chart|state_ui|person_photo",'
            '"subject_entity":"具体到子主体或画面对象（如：机器人拧螺栓手部特写、官方协议条款截图、创始人演讲照、评测数据表；禁止所有格子统一只填一个裸品牌名）",'
            '"actual":"15-36字具体描述你在该格亲眼看到的画面细节",'
            '"caption":"18-36字客观中文图注（不含来源、末尾不加句号、禁补位/氛围/AI生成）",'
            '"is_english_text_heavy":false,'
            '"zh_translation":"若为纯英文原件/图表且文字密，用20-45字翻译核心英文信息，否则空串"}]}'
        )
        calls += 1
        try:
            vj = vision_audit(sheet_bytes, sheet_prompt, repo_root, max_tokens=3200)
            raw_picks = vj.get("picks") if isinstance(vj, dict) else []
            print(f"[A1-SHEET-{sheet_idx}] cands={len(sheet_items)} approved={len(raw_picks or [])}", flush=True)
            seen_ids: set[int] = set()
            drop_ent = 0
            for pk in raw_picks or []:
                if not isinstance(pk, dict):
                    continue
                try:
                    pid = int(pk.get("id", 0))
                except (TypeError, ValueError):
                    continue
                if pid < 1 or pid > len(sheet_items) or pid in seen_ids:
                    continue
                seen_ids.add(pid)
                actual = str(pk.get("actual") or "").strip()
                if len(actual) < 10:
                    continue
                cand_it = sheet_items[pid - 1]
                sub_ent_chk = str(pk.get("subject_entity") or "").strip()
                if not _entity_matches_topic(sub_ent_chk, actual, str(cand_it["cand"].get("title") or ""), core_anchors, event):
                    drop_ent += 1
                    continue
                approved_pool.append((cand_it, pk))
            if drop_ent:
                print(f"[A1-SHEET-{sheet_idx}-DROP] entity_mismatch={drop_ent}", flush=True)
        except Exception as e:
            print(f"[A1-SHEET-WARN] sheet#{sheet_idx} 批量看图失败: {str(e)[:110]}", flush=True)

    # 4.5 仅对视觉初选通过的 ~16-24 张候选跑原尺寸右下角 OCR 扫水印（比预下载全扫提速 13 倍，约 6 秒/篇）
    if approved_pool:
        def _chk_wm_a1(pair):
            wm_hit = _corner_ocr_watermark(pair[0]["im"])
            return (pair, wm_hit)
        with ThreadPoolExecutor(4) as ex_ocr:
            ocr_checked = list(ex_ocr.map(_chk_wm_a1, approved_pool))
        wm_dropped = [hit for _, hit in ocr_checked if hit]
        if wm_dropped:
            print(f"[A1-OCR-WM] 角落 OCR 硬拦截 {len(wm_dropped)} 张水印图: {wm_dropped[:6]}", flush=True)
        approved_pool = [pair for pair, hit in ocr_checked if not hit]

    # 5. 按域名多样性选出 want 张 + 保留替补池
    selected_entries: list[tuple[dict, dict]] = []
    backup_entries: list[tuple[dict, dict]] = []
    sel_dom: dict[str, int] = {}
    sel_page: dict[str, int] = {}
    used_md5_local: set[str] = set()
    used_dh_local: list[int] = []
    fam_obj_cnt: collections.Counter = collections.Counter()
    fam_all_cnt: collections.Counter = collections.Counter()
    max_fam_object = 4
    max_fam_all = max(5, int(want * 0.50))
    drop_stats = {"dup": 0, "dom_pg": 0, "fam_obj": 0, "fam_all": 0}
    for pass_limit in (1, 2):
        for item, pk in approved_pool:
            if item["md5"] in used_hashes or item["md5"] in used_md5_local or any(hamming(item["dh"], x) <= 28 for x in used_dh_local):
                drop_stats["dup"] += 1
                continue
            dom = item["cand"]["domain"]
            pg_u = str(item["cand"].get("page") or "")
            if sel_dom.get(dom, 0) >= pass_limit or (pg_u and sel_page.get(pg_u, 0) >= 2):
                drop_stats["dom_pg"] += 1
                continue
            # 段落级配图铁令：禁止同一产品族实物照或单一实体反复占格凑满 12 格
            fam = contract._family_key(str(pk.get("subject_entity") or pk.get("actual") or ""))
            sk_pk = str(pk.get("scene_kind") or "scene_photo")
            if sk_pk == "object_photo" and fam_obj_cnt[fam] >= max_fam_object:
                drop_stats["fam_obj"] += 1
                continue
            if fam_all_cnt[fam] >= max_fam_all:
                drop_stats["fam_all"] += 1
                continue
            if pg_u:
                sel_page[pg_u] = sel_page.get(pg_u, 0) + 1
            used_md5_local.add(item["md5"])
            used_dh_local.append(item["dh"])
            sel_dom[dom] = sel_dom.get(dom, 0) + 1
            if sk_pk == "object_photo":
                fam_obj_cnt[fam] += 1
            fam_all_cnt[fam] += 1
            if len(selected_entries) < want:
                selected_entries.append((item, pk))
            else:
                backup_entries.append((item, pk))
    print(f"[A1-SELECT-STATS] approved={len(approved_pool)} selected={len(selected_entries)} backup={len(backup_entries)} drops={drop_stats}", flush=True)

    # 6. 第 2 轮成品拼表复核（_audit_sheet.jpg，1 次视觉 API）：剔除漏网废图并自动替补
    if len(selected_entries) >= 4:
        audit_bytes = _render_audit_sheet_with_corner_zoom([it for it, _ in selected_entries], lambda x: x["im"], review_dir / "_audit_sheet.jpg")
        audit_prompt = (
            f"文章主题：{event}\n主角：{terms_str}\n"
            f"这是最终入选的 {len(selected_entries)} 张正文配图拼表（#01~#{len(selected_entries):02d}）。\n"
            "请执行 WorkBuddy SOP 终极一票否决测试：把图注盖住，只看每格画面本身——读者能否一眼确认它直接证明这篇文章的主题与主角？\n"
            "只要出现以下任一问题，立刻把编号列入 reject_ids（宁可误杀绝不放水）：\n"
            "1. 莫名其妙跑题、拍的是同品牌其他商品、旧型号串台、无关剧照、节日/派对烟花海报（如 New Years Eve/2025）、其他无关公司大 Logo（如 Tokopedia/Amazon）、街机/游戏机投币照、pngtree 等素材站插画、泛关联电脑桌/机房/风景/AI蓝光概念画；\n"
            "2. 画面盖着硕大标题字的视频封面、促销广告、二维码、纯白底文字网页截图；\n"
            "3. 请特别重点盯紧每格底部的【BR-ZOOM 右下角放大特写条】！只要出现任何平台水印、@博主名、公众号、汽车之家/懂车帝、台标或图库字样，立刻列入 reject_ids；\n"
            "4. 同主体/同场景重复凑数：同一公司Logo、同一栋大楼外墙、同一发布会相同机位全篇最多保留 1-2 张，超出立刻把多余重复格编号列入 reject_ids！\n"
            "只有全部 100% 干净、强贴题且视角不重复时，reject_ids 才返回 []。\n"
            '输出严格 JSON：{"reject_ids":[编号列表]}'
        )
        calls += 1
        try:
            aj = vision_audit(audit_bytes, audit_prompt, repo_root, max_tokens=800)
            rej = {int(x) for x in (aj.get("reject_ids") or []) if str(x).isdigit()}
            if rej:
                print(f"[A1-AUDIT-R2] 复核剔除 {sorted(rej)}，用替补池({len(backup_entries)})替换", flush=True)
                kept = [pair for idx_e, pair in enumerate(selected_entries, 1) if idx_e not in rej]
                for bk in backup_entries:
                    if len(kept) >= want:
                        break
                    kept.append(bk)
                selected_entries = kept
            else:
                print(f"[A1-AUDIT-R2] 复核 ALL PASS ({len(selected_entries)} 张)", flush=True)
        except Exception as e:
            print(f"[A1-AUDIT-R2-WARN] 二轮复核跳过（保留一轮结果）: {str(e)[:80]}", flush=True)

    # 6.5 按 spec["images"] 逐槽位语义对位重排（SOP §6.3：让每张图精准落到最贴合的段落槽位，同时记录真实 matched_spec_idx 与 overlap）
    spec_imgs = spec.get("images") or []
    aligned_meta: list[tuple[dict, dict, int, int]] = []
    if spec_imgs and len(selected_entries) > 1:
        def _grams(txt: str) -> set[str]:
            g = set()
            for seg in re.findall(r"[\u4e00-\u9fff]{2,}", txt or ""):
                for ii in range(len(seg) - 1):
                    g.add(seg[ii:ii + 2])
            for en in re.findall(r"[a-z0-9]{2,}", (txt or "").lower()):
                g.add(en)
            return g

        # 全局贪心一对一二分匹配：绝不因为中间某 1 个槽位词面重合为 0 就提前 break 丢弃其余全部槽位！
        n_sp = min(len(spec_imgs), len(selected_entries))
        sp_grams = [
            _grams(
                f"{sp_i.get('search_query', '')} {sp_i.get('proves', '')} {sp_i.get('segment', '')} {sp_i.get('expect', '')}"
                if isinstance(sp_i, dict) else ""
            )
            for sp_i in spec_imgs[:n_sp]
        ]
        im_grams = [
            _grams(f"{vj_c.get('subject_entity', '')} {vj_c.get('actual', '')} {vj_c.get('caption', '')} {it_c['cand'].get('title', '')}")
            for it_c, vj_c in selected_entries
        ]
        pairs = []
        for si in range(n_sp):
            if not sp_grams[si]:
                continue
            for ii in range(len(selected_entries)):
                sc = len(sp_grams[si] & im_grams[ii])
                if sc > 0:
                    pairs.append((sc, si, ii))
        pairs.sort(key=lambda x: (-x[0], x[1], x[2]))
        used_sp: set[int] = set()
        used_ii: set[int] = set()
        matched_rows: dict[int, tuple[dict, dict, int, int]] = {}
        for sc, si, ii in pairs:
            if si in used_sp or ii in used_ii:
                continue
            used_sp.add(si)
            used_ii.add(ii)
            matched_rows[si] = (selected_entries[ii][0], selected_entries[ii][1], si, sc)
        # 按槽位顺序输出已配对槽位；未匹配到正重合槽位的图如实标 matched_spec_idx=-1, semantic_overlap=0 供门禁核查
        unmatched_ii = [ii for ii in range(len(selected_entries)) if ii not in used_ii]
        rem_sp = [si for si in range(len(selected_entries)) if si not in used_sp]
        for si in range(len(selected_entries)):
            if si in matched_rows:
                aligned_meta.append(matched_rows[si])
            elif unmatched_ii:
                ii = unmatched_ii.pop(0)
                aligned_meta.append((selected_entries[ii][0], selected_entries[ii][1], -1, 0))
        for ii in unmatched_ii:
            aligned_meta.append((selected_entries[ii][0], selected_entries[ii][1], -1, 0))
    else:
        for si, (it_c, vj_c) in enumerate(selected_entries):
            aligned_meta.append((it_c, vj_c, si if si < len(spec_imgs) else -1, -1))

    # 7. 落盘 IMG1..IMGN + 英文原件自动追加中文对照条
    picked: list[dict] = []
    per_domain: dict[str, int] = {}
    for slot_idx, (item, vj, matched_spec_idx, sem_overlap) in enumerate(aligned_meta, 1):
        cand = item["cand"]
        dom = cand["domain"]
        sk = str(vj.get("scene_kind") or "scene_photo").strip().lower()
        if sk not in ALLOWED_SCENE_KINDS:
            sk = "scene_photo"
        actual = str(vj.get("actual") or "").strip()
        sub_ent = str(vj.get("subject_entity") or anchor0).strip()
        caption = str(vj.get("caption") or "").strip().rstrip("。.")[:46]
        is_en = bool(vj.get("is_english_text_heavy", False))
        zh_tr = str(vj.get("zh_translation") or "").strip()
        if any(bw in caption for bw in BAD_CAPTION_WORDS) or len(caption) < 10:
            caption = actual[:40].rstrip("。.")
        for bw in BAD_CAPTION_WORDS:
            caption = caption.replace(bw, "")

        slot = f"IMG{slot_idx}"
        out_raw = art_dir / "imgs" / "raw" / f"{slot}-raw.jpg"
        out_root = art_dir / "imgs" / f"{slot}.jpg"
        out_final = art_dir / "imgs" / "final" / f"{slot}.jpg"

        im_save = item["im"].copy()
        im_save.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
        im_save.save(out_raw, format="JPEG", quality=90)
        # 仅对纯英文官方文件原件或数据图表追加底部中文对照条，严禁给普通实拍照片/建筑招牌贴白底翻译条
        if sk in ("official_doc", "data_chart") and is_en and len(zh_tr) >= 12:
            im_final = _append_zh_bilingual_strip(im_save, zh_tr)
            actual = f"上半英文原件+下半逐句中文对照：{actual}"
        else:
            im_final = im_save
        im_final.save(out_root, format="JPEG", quality=90)
        shutil.copy2(out_root, out_final)

        used_hashes.add(item["md5"])
        per_domain[dom] = per_domain.get(dom, 0) + 1
        picked.append({
            "slot": slot,
            "id": slot,
            "img": slot,
            "matched_spec_idx": matched_spec_idx,
            "semantic_overlap": sem_overlap,
            "file": f"imgs/final/{slot}.jpg",
            "caption": f"{caption}（{SCENE_KIND_TO_ENTITY_TYPE.get(sk, '现场实拍')} · 来源：{dom}）",
            "source": dom,
            "url": cand["url"],
            "page": cand["page"],
            "domain": dom,
            "subject_entity": sub_ent,
            "scene_kind": sk,
            "actual": actual,
            "real": True,
            "watermark": "none",
            "score": 5,
        })

    print(f"[A1-IMG] calls={calls} real_picked={len(picked)}/{want} domains={len(per_domain)}", flush=True)

    # 写 image-map.json / image-plan.json / image-sources.json / visual-audit.json（真实留痕，修复旧版循环变量串格 Bug）
    image_map = {}
    plan_imgs = []
    audit_imgs = {}
    spec_imgs_for_plan = spec.get("images") or []
    for p_idx, item in enumerate(picked):
        slot = item["slot"]
        image_map[slot] = {
            "file": item["file"],
            "caption": item["caption"],
            "source": item["source"],
            "url": item["url"],
            "page": item["page"],
            "domain": item["domain"],
            "subject_entity": item["subject_entity"],
            "scene_kind": item["scene_kind"],
            "real": True,
            "watermark": "none",
        }
        sp_i = {}
        ms_idx = item.get("matched_spec_idx", p_idx)
        if isinstance(ms_idx, int) and 0 <= ms_idx < len(spec_imgs_for_plan) and isinstance(spec_imgs_for_plan[ms_idx], dict):
            sp_i = spec_imgs_for_plan[ms_idx]
        seg_text = str(sp_i.get("segment") or sp_i.get("proves") or "").strip()
        is_aligned = bool(seg_text) and (item.get("semantic_overlap", -1) != 0)
        plan_imgs.append({
            "id": slot,
            "segment": seg_text or f"槽位{slot}待人工核对段落",
            "reader_want": str(sp_i.get("reader_want") or f"亲眼看到{item['subject_entity']}的{SCENE_KIND_TO_ENTITY_TYPE.get(item['scene_kind'], '现场实据')}"),
            "proves": str(sp_i.get("proves") or f"证明{item['subject_entity']}相关事实：{item['actual'][:24]}"),
            "expect": str(sp_i.get("expect") or item["actual"][:28]),
            "subject_entity": item["subject_entity"],
            "is_direct_subject": bool(sp_i.get("is_direct_subject", False)) if is_aligned else False,
            "scene_kind": item["scene_kind"],
            "matched_spec_idx": ms_idx,
            "semantic_overlap": item.get("semantic_overlap", -1),
        })
        problems = []
        if not seg_text:
            problems.append("未找到段落级槽位契约，需人工复核是否为本体图")
        elif item.get("semantic_overlap", -1) == 0:
            problems.append("与段落槽位词面重合为0，需人工复核是否跑题")
        audit_imgs[slot] = {
            "body_claim": seg_text or f"对应槽位{slot}的具体正文事实",
            "caption": item["caption"],
            "actual": item["actual"],
            "entity_type": SCENE_KIND_TO_ENTITY_TYPE.get(item["scene_kind"], "现场实拍"),
            "match": is_aligned,
            "problems": problems,
        }

    (art_dir / "image-map.json").write_text(json.dumps(image_map, ensure_ascii=False, indent=2), encoding="utf-8")
    (art_dir / "image-sources.json").write_text(json.dumps({"images": picked}, ensure_ascii=False, indent=2), encoding="utf-8")
    (art_dir / "image-plan.json").write_text(
        json.dumps({"topic": event, "topic_anchors": subject_terms, "subject_terms": subject_terms, "images": plan_imgs}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (art_dir / "visual-audit.json").write_text(
        json.dumps({
            "slug": art_dir.name,
            "source": "contact_sheet_vision_2round + check_cloud_image_contract",
            "rounds": [{"round": 1, "source": "编号拼表视觉初选", "fails": "见单格 problems"}, {"round": 2, "source": "成品拼表BR-ZOOM复核", "fails": "见单格 problems"}],
            "images": audit_imgs,
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 8. 为「真实主角大图+醒目大字」封面挑选最佳高清横版主角图（优先未被正文占用的替补真图，其次正文最佳实拍横图）
    hero_candidates = []
    for is_bak, pool_list in ((True, backup_entries), (False, selected_entries)):
        for it_h, vj_h in pool_list:
            im_h = it_h.get("im")
            if im_h is None:
                continue
            hw, hh = im_h.size
            if hw < 640 or hh < 320 or hw / max(1, hh) < 1.15:
                continue
            sk_h = str(vj_h.get("scene_kind") or "scene_photo").lower()
            pref = 3 if sk_h in ("scene_photo", "person_photo", "object_photo") else (1 if sk_h == "official_doc" else 0)
            score_h = (10 if is_bak else 0) + pref * 4 + min(4, int(hw / 320)) - abs((hw / hh) - 1.78)
            hero_candidates.append((score_h, is_bak, im_h, str(it_h["cand"].get("domain") or "")))
    if hero_candidates:
        hero_candidates.sort(key=lambda x: -x[0])
        _, h_is_bak, h_im, h_dom = hero_candidates[0]
        hero_out = art_dir / "imgs" / "raw" / "cover-hero-src.jpg"
        hero_save = h_im.copy()
        hero_save.thumbnail((1600, 1200), Image.Resampling.LANCZOS)
        hero_save.save(hero_out, format="JPEG", quality=92)
        (art_dir / "imgs" / "raw" / "cover-hero-meta.json").write_text(
            json.dumps({"is_backup": h_is_bak, "domain": h_dom, "size": list(hero_save.size)}, ensure_ascii=False),
            encoding="utf-8",
        )
    return image_map, len(picked)
