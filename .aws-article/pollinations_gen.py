# -*- coding: utf-8 -*-
"""
pollinations_gen.py — 账号1「倾刻海外」云端 AI 生图通道（Pollinations API 优先 + 免费通道自动降级）

用途：
  - 封面直出：默认 tongyi-mai/z-image-turbo，2.35:1（1536x654）原生带中文字直出，零裁窗
  - 四格漫画底稿：默认 black-forest-labs/flux.1-schnell，1024x1024 无文字 2x2 底稿
  - 密钥来源：优先读环境变量 POLLINATIONS_API_KEY（适配 GitHub Actions Secrets），
              本地运行自动回退读取仓库根目录 aws.env 中的 POLLINATIONS_API_KEY
  - 自动降级：若主模型报错或 Key 过期/配额不足（401/402/403/429/5xx），自动切换备选模型与免费公共端点

用法：
  python .aws-article/pollinations_gen.py --mode cover --prompt-file prompt.txt --out cover.png --width 1536 --height 654
  python .aws-article/pollinations_gen.py --mode comic --prompt "..." --out comic_base.png --width 1024 --height 1024
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import random
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).resolve().parent.parent

CF_IMAGE_MODELS = [
    "@cf/leonardo/lucid-origin",             # 支持自定义 width/height
    "@cf/black-forest-labs/flux-1-schnell",  # 仅默认 1024x1024
]
CF_TEXT_MODEL = "@cf/openai/gpt-oss-120b"
FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/msyh.ttc",
]

COVER_MODELS = [
    "tongyi-mai/z-image-turbo",
    "openmoss/moss-image",
    "black-forest-labs/flux.2-flex",
]

COMIC_MODELS = [
    "black-forest-labs/flux.1-schnell",
    "tongyi-mai/z-image-turbo",
    "black-forest-labs/flux.2-klein-4b",
]


def load_api_key() -> str:
    k = os.environ.get("POLLINATIONS_API_KEY", "").strip()
    if k:
        return k
    env_path = BASE_DIR / "aws.env"
    if env_path.exists():
        for ln in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = ln.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            ek, ev = s.split("=", 1)
            if ek.strip() == "POLLINATIONS_API_KEY":
                return ev.strip().strip('"').strip("'")
    return ""


def fetch_image(url: str, headers: dict[str, str], timeout: int) -> bytes:
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        data = resp.read()
        if len(data) < 2048:
            raise RuntimeError(f"response too small ({len(data)} bytes, ctype={ctype})")
        if "image" not in ctype and not (
            data[:8].startswith(b"\x89PNG")
            or data[:3] == b"\xff\xd8\xff"
            or data[:4] == b"RIFF"
        ):
            snippet = data[:200].decode("utf-8", errors="replace")
            raise RuntimeError(f"non-image response (ctype={ctype}): {snippet}")
        return data


def build_attempts(
    prompt: str,
    width: int,
    height: int,
    seed: int,
    models: list[str],
    api_key: str,
) -> list[tuple[str, str, dict[str, str]]]:
    encoded = urllib.parse.quote(prompt, safe="")
    attempts: list[tuple[str, str, dict[str, str]]] = []
    base_params = {
        "width": str(width),
        "height": str(height),
        "seed": str(seed),
        "nologo": "true",
        "enhance": "false",
    }

    if api_key:
        auth_headers = {
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "qingke-cloud/1.0",
            "Accept": "image/*",
        }
        for m in models:
            qs = urllib.parse.urlencode({**base_params, "model": m, "private": "true"})
            attempts.append((f"pollinations:{m}", f"https://gen.pollinations.ai/image/{encoded}?{qs}", auth_headers))

    # 免费公共兜底通道（Key 过期或缺失时自动回退）
    pub_headers = {"User-Agent": "qingke-cloud/1.0", "Accept": "image/*"}
    for m in ("flux", "zimage"):
        qs = urllib.parse.urlencode({**base_params, "model": m})
        attempts.append((f"pollinations-free:{m}", f"https://image.pollinations.ai/prompt/{encoded}?{qs}", pub_headers))

    return attempts


def _cf_post(url: str, body: dict, token: str, timeout: int = 180) -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _cf_translate(prompt: str, empty_left: bool, token: str, account: str) -> str:
    """Workers AI 生图模型对中文遵循度差，先翻译成精准英文无字提示词。"""
    if not re.search(r"[\u4e00-\u9fff]", prompt):
        return prompt
    rule = (
        "Translate the following Chinese image-generation prompt into ONE concise, vivid English prompt "
        "for a text-to-image model. Output ONLY the English prompt, no quotes, no explanation. "
        "Preserve the exact subject, composition, colors, lighting and cinematic style. "
        "CRITICAL: Describe ONLY the visual scene; DO NOT include any text, letters, words, captions, "
        "numbers, logos, watermarks or typography. "
    )
    if empty_left:
        rule += ("Keep the left two thirds dark and empty for later text overlay; place the main subject "
                 "in the right third. ")
    else:
        rule += "Center the main subjects and fill the entire frame edge to edge with no empty split blocks. "
    msgs = [
        {"role": "system", "content": rule},
        {"role": "user", "content": prompt},
    ]
    txt = ""
    try:
        url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{CF_TEXT_MODEL}"
        obj = _cf_post(url, {"messages": msgs, "max_tokens": 600, "temperature": 0.3}, token, timeout=90)
        res = obj.get("result") or {}
        try:
            txt = res["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            txt = res.get("response") or ""
    except Exception:  # noqa: BLE001
        # Workers AI 文本额度耗尽时依次降级 Gemini → 智谱 glm-4-flash，避免提示词翻译连带生图失败
        gkey = os.environ.get("GEMINI_API_KEY", "").strip()
        if gkey:
            try:
                gurl = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key=" + gkey
                gobj = _cf_post(gurl, {
                    "contents": [{"role": "user", "parts": [{"text": rule + "\n\n" + prompt}]}],
                    "generationConfig": {"temperature": 0.3, "maxOutputTokens": 600},
                }, "", timeout=60)
                cands = gobj.get("candidates") or []
                parts = ((cands[0].get("content") or {}).get("parts")) or [] if cands else []
                txt = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict) and not p.get("thought"))
            except Exception:  # noqa: BLE001
                txt = ""
        if not txt.strip():
            zkey = os.environ.get("ZHIPU_API_KEY", "").strip()
            if zkey:
                try:
                    zobj = _cf_post(
                        "https://open.bigmodel.cn/api/paas/v4/chat/completions",
                        {"model": "glm-4-flash", "messages": msgs, "max_tokens": 600, "temperature": 0.3},
                        zkey,
                        timeout=60,
                    )
                    txt = zobj["choices"][0]["message"]["content"] or ""
                except Exception:  # noqa: BLE001
                    txt = ""
    txt = str(txt).strip().strip('"').replace("\n", " ")
    if len(txt) < 10 or re.search(r"[\u4e00-\u9fff]", txt):
        raise RuntimeError("英文提示词翻译失败: " + txt[:100])
    return txt[:1200]


def _overlay_cover_text(im: Image.Image, line1: str, line2: str) -> Image.Image:
    """无字底图上叠加两行封面大字，保证一字不差。"""
    fpath = next((p for p in FONT_CANDIDATES if pathlib.Path(p).is_file()), None)
    if not fpath:
        raise RuntimeError("未找到中文字体（云端需 apt install fonts-noto-cjk）")
    im = im.convert("RGB")
    w, h = im.size
    d = ImageDraw.Draw(im)
    x0, x1 = int(w * 0.05), int(w * 0.65)
    y0, y1 = int(h * 0.12), int(h * 0.88)
    box_w, box_h = x1 - x0, y1 - y0
    size = int(min(box_w / max(len(line1), len(line2), 1) * 0.98, box_h / 2.5))
    size = max(28, min(size, 150))
    f = ImageFont.truetype(fpath, size)
    for idx, line in enumerate((line1, line2)):
        if not line:
            continue
        tw = d.textlength(line, font=f)
        x = x0 + (box_w - tw) / 2
        y = y0 + (idx + 0.5) * (box_h / 2) - size * 0.62
        d.text((x + 3, y + 3), line, font=f, fill=(18, 16, 12))
        d.text((x, y), line, font=f, fill=(248, 236, 205) if idx == 0 else (240, 208, 140))
    return im


def _fetch_workers_ai(en: str, w: int, h: int, mode: str, line1: str, line2: str,
                      token: str, account: str, timeout: int) -> tuple[bytes, str]:
    """Cloudflare Workers AI 免费生图主通道，返回 (图片字节, 通道标签)。"""
    base = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/"
    errors = []
    for model in CF_IMAGE_MODELS:
        body = {"prompt": en}
        if "lucid-origin" in model:
            body.update({"width": w, "height": h})
        try:
            obj = _cf_post(base + model, body, token, timeout=timeout)
            if not obj.get("success"):
                errors.append(f"{model}:{str(obj.get('errors'))[:100]}")
                continue
            res = obj.get("result") or {}
            raw = res.get("image") if isinstance(res, dict) else None
            if not raw:
                errors.append(f"{model}:no image")
                continue
            data = base64.b64decode(str(raw).split(",")[-1])
            im = Image.open(io.BytesIO(data))
            if im.size != (w, h):
                im = im.resize((w, h), Image.LANCZOS)
            if mode == "cover" and (line1 or line2):
                im = _overlay_cover_text(im, line1, line2)
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            return buf.getvalue(), "workers-ai:" + model
        except Exception as e:  # noqa: BLE001
            errors.append(f"{model}:{type(e).__name__}:{str(e)[:80]}")
    raise RuntimeError("Workers AI 生图失败: " + " | ".join(errors[-4:]))


GEMINI_IMAGE_MODELS = [
    "gemini-3.1-flash-lite-image",
    "gemini-3.1-flash-image",
    "gemini-2.5-flash-image",
]


def _aspect_ratio(w: int, h: int) -> str:
    choices = {"21:9": 21 / 9, "16:9": 16 / 9, "4:3": 4 / 3, "1:1": 1.0, "3:4": 3 / 4, "9:16": 9 / 16}
    return min(choices, key=lambda k: abs(choices[k] - w / max(h, 1)))


def _fetch_gemini_image(en: str, w: int, h: int, mode: str, line1: str, line2: str,
                        timeout: int) -> tuple[bytes, str]:
    """Gemini 原生生图备用通道（复用 GEMINI_API_KEY），返回 (图片字节, 通道标签)。"""
    gkey = os.environ.get("GEMINI_API_KEY", "").strip()
    if not gkey:
        raise RuntimeError("缺少 GEMINI_API_KEY")
    body = {
        "contents": [{"role": "user", "parts": [{"text": en}]}],
        "generationConfig": {
            "responseModalities": ["TEXT", "IMAGE"],
            "imageConfig": {"aspectRatio": _aspect_ratio(w, h)},
        },
    }
    errors = []
    for model in GEMINI_IMAGE_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gkey}"
        try:
            obj = _cf_post(url, body, "", timeout=min(timeout, 180))
            cands = obj.get("candidates") or []
            parts = ((cands[0].get("content") or {}).get("parts")) or [] if cands else []
            raw = next((p.get("inlineData", {}).get("data") for p in parts
                        if isinstance(p, dict) and (p.get("inlineData") or {}).get("data")), None)
            if not raw:
                errors.append(f"{model}:no image")
                continue
            im = Image.open(io.BytesIO(base64.b64decode(raw)))
            if im.size != (w, h):
                im = im.resize((w, h), Image.LANCZOS)
            if mode == "cover" and (line1 or line2):
                im = _overlay_cover_text(im, line1, line2)
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            data = buf.getvalue()
            if len(data) < 2048:
                errors.append(f"{model}:too small")
                continue
            return data, "gemini:" + model
        except Exception as e:  # noqa: BLE001
            errors.append(f"{model}:{type(e).__name__}:{str(e)[:80]}")
    raise RuntimeError("Gemini 生图失败: " + " | ".join(errors[-4:]))


MODELSCOPE_IMAGE_MODELS = [
    "Qwen/Qwen-Image-2.1",
    "Qwen/Qwen-Image",
]


def _ms_size(w: int, h: int) -> str:
    """魔搭文生图尺寸按 16 像素对齐，取回后统一 resize 到目标尺寸。"""
    ww = max(512, min(2048, int(round(w / 16) * 16)))
    hh = max(512, min(2048, int(round(h / 16) * 16)))
    return f"{ww}x{hh}"


def _ms_post(url: str, body: dict, token: str, extra_headers: dict[str, str] | None = None,
             timeout: int = 120) -> dict:
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _ms_get(url: str, token: str, extra_headers: dict[str, str] | None = None,
            timeout: int = 60) -> dict:
    headers = {"Authorization": "Bearer " + token}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_modelscope_image(en: str, w: int, h: int, mode: str, line1: str, line2: str,
                            timeout: int) -> tuple[bytes, str]:
    """魔搭 API-Inference 文生图备用通道（1 魔粒/次，异步任务模式），返回 (图片字节, 通道标签)。"""
    key = os.environ.get("MODELSCOPE_API_KEY", "").strip()
    if not key:
        raise RuntimeError("缺少 MODELSCOPE_API_KEY")
    base = "https://api-inference.modelscope.cn"
    size = _ms_size(w, h)
    errors = []
    for model in MODELSCOPE_IMAGE_MODELS:
        try:
            obj = _ms_post(
                base + "/v1/images/generations",
                {"model": model, "prompt": en, "size": size},
                key, {"X-ModelScope-Async-Mode": "true"}, timeout=60,
            )
            url = None
            tid = obj.get("task_id")
            if tid:
                deadline = time.time() + min(timeout, 300)
                while time.time() < deadline:
                    so = _ms_get(
                        f"{base}/v1/tasks/{tid}", key,
                        {"X-ModelScope-Task-Type": "image_generation"}, timeout=60,
                    )
                    status = str(so.get("task_status") or "").upper()
                    if status in ("SUCCEED", "SUCCESS", "COMPLETED"):
                        imgs = so.get("output_images") or []
                        url = imgs[0] if imgs else None
                        break
                    if status in ("FAILED", "CANCELLED", "ERROR"):
                        errors.append(f"{model}:task{status}:{str(so)[:120]}")
                        break
                    time.sleep(3)
            else:
                imgs = obj.get("images") or (obj.get("data") or [])
                if imgs:
                    first = imgs[0]
                    url = first.get("url") if isinstance(first, dict) else first
                    if isinstance(first, dict) and first.get("b64_json"):
                        url = "data:image/png;base64," + first["b64_json"]
            if not url:
                errors.append(f"{model}:no image url")
                continue
            if str(url).startswith("data:"):
                data = base64.b64decode(str(url).split(",", 1)[-1])
                im = Image.open(io.BytesIO(data))
                im.load()
            elif str(url).startswith("http"):
                data = fetch_image(str(url), {}, 90)
                im = Image.open(io.BytesIO(data))
            else:
                data = base64.b64decode(str(url))
                im = Image.open(io.BytesIO(data))
                im.load()
            if im.size != (w, h):
                im = im.resize((w, h), Image.LANCZOS)
            if mode == "cover" and (line1 or line2):
                im = _overlay_cover_text(im, line1, line2)
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            out = buf.getvalue()
            if len(out) < 2048:
                errors.append(f"{model}:too small")
                continue
            return out, "modelscope:" + model
        except Exception as e:  # noqa: BLE001
            errors.append(f"{model}:{type(e).__name__}:{str(e)[:80]}")
    raise RuntimeError("魔搭生图失败: " + " | ".join(errors[-4:]))


ZHIPU_IMAGE_MODELS = ["cogview-3-flash"]


def _zhipu_size(w: int, h: int) -> str:
    ratio = w / max(h, 1)
    if ratio >= 1.8:
        return "1440x720"
    if ratio >= 1.3:
        return "1344x768"
    if ratio <= 0.8:
        return "768x1344"
    return "1024x1024"


def _fetch_zhipu_image(en: str, w: int, h: int, mode: str, line1: str, line2: str,
                       timeout: int) -> tuple[bytes, str]:
    """智谱 BigModel 免费文生图备用通道（cogview-3-flash），自动裁底边去水印并叠加封面文字。"""
    zkey = os.environ.get("ZHIPU_API_KEY", "").strip()
    if not zkey:
        raise RuntimeError("缺少 ZHIPU_API_KEY")
    size = _zhipu_size(w, h)
    errors = []
    for model in ZHIPU_IMAGE_MODELS:
        try:
            obj = _cf_post(
                "https://open.bigmodel.cn/api/paas/v4/images/generations",
                {"model": model, "prompt": en, "size": size},
                zkey,
                timeout=min(timeout, 90),
            )
            items = obj.get("data") or []
            url = items[0].get("url") if items and isinstance(items[0], dict) else None
            if not url:
                errors.append(f"{model}:no url")
                continue
            raw = fetch_image(url, {}, 60)
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            iw, ih = im.size
            im = im.crop((0, 0, iw, int(ih * 0.91))).resize((w, h), Image.LANCZOS)
            if mode == "cover" and (line1 or line2):
                im = _overlay_cover_text(im, line1, line2)
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            out = buf.getvalue()
            if len(out) < 2048:
                errors.append(f"{model}:too small")
                continue
            return out, "zhipu:" + model
        except Exception as e:  # noqa: BLE001
            errors.append(f"{model}:{type(e).__name__}:{str(e)[:80]}")
    raise RuntimeError("智谱生图失败: " + " | ".join(errors[-4:]))


def main() -> int:
    ap = argparse.ArgumentParser(description="Cloudflare Workers AI 主通道 + Pollinations 降级的云端 AI 生图（封面 / 四格漫画）")
    ap.add_argument("--mode", choices=["cover", "comic"], default="cover")
    ap.add_argument("--prompt", default="")
    ap.add_argument("--prompt-file", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--width", type=int, default=0)
    ap.add_argument("--height", type=int, default=0)
    ap.add_argument("--model", default="")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--overlay-line1", default="")
    ap.add_argument("--overlay-line2", default="")
    args = ap.parse_args()

    prompt = args.prompt.strip()
    if args.prompt_file:
        prompt = Path(args.prompt_file).read_text(encoding="utf-8").strip()
    if not prompt:
        print("FAIL: empty prompt", flush=True)
        return 2

    width = args.width or (1536 if args.mode == "cover" else 1024)
    height = args.height or (654 if args.mode == "cover" else 1024)
    seed = args.seed or random.randint(1, 2**31 - 1)

    models = list(COVER_MODELS if args.mode == "cover" else COMIC_MODELS)
    if args.model:
        models = [args.model] + [m for m in models if m != args.model]

    api_key = load_api_key()
    attempts = build_attempts(prompt, width, height, seed, models, api_key)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    errors: list[str] = []

    cf_token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    cf_account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    try:
        en = _cf_translate(prompt, empty_left=(args.mode == "cover"), token=cf_token, account=cf_account)
    except Exception as e:  # noqa: BLE001
        errors.append(f"translate: {e}")
        en = prompt

    # 0. 主通道：Cloudflare Workers AI 免费生图（失败自动降级 Gemini / Pollinations）
    if cf_token and cf_account:
        try:
            data, label = _fetch_workers_ai(
                en, width, height, args.mode,
                args.overlay_line1, args.overlay_line2,
                cf_token, cf_account, args.timeout,
            )
            im = Image.open(io.BytesIO(data))
            im.load()
            ext = out_path.suffix.lower()
            if ext in (".jpg", ".jpeg"):
                im.convert("RGB").save(out_path, format="JPEG", quality=95)
            else:
                im.save(out_path, format="PNG")
            print(
                f"OK {out_path} channel={label} size={im.width}x{im.height} seed={seed} bytes={out_path.stat().st_size} elapsed={time.time() - t0:.1f}s",
                flush=True,
            )
            return 0
        except Exception as e:  # noqa: BLE001
            errors.append(f"workers-ai: {e}")

    # 0.3 备用通道：魔搭文生图（1 魔粒/次，绑定阿里云后每日 250 魔粒）
    if os.environ.get("MODELSCOPE_API_KEY", "").strip():
        try:
            data, label = _fetch_modelscope_image(
                en, width, height, args.mode,
                args.overlay_line1, args.overlay_line2, args.timeout,
            )
            im = Image.open(io.BytesIO(data))
            im.load()
            ext = out_path.suffix.lower()
            if ext in (".jpg", ".jpeg"):
                im.convert("RGB").save(out_path, format="JPEG", quality=95)
            else:
                im.save(out_path, format="PNG")
            print(
                f"OK {out_path} channel={label} size={im.width}x{im.height} seed={seed} bytes={out_path.stat().st_size} elapsed={time.time() - t0:.1f}s",
                flush=True,
            )
            return 0
        except Exception as e:  # noqa: BLE001
            errors.append(f"modelscope: {e}")

    # 0.4 备用通道：智谱 BigModel 免费文生图（cogview-3-flash，前面额度耗尽时自动接力）
    if os.environ.get("ZHIPU_API_KEY", "").strip():
        try:
            data, label = _fetch_zhipu_image(
                en, width, height, args.mode,
                args.overlay_line1, args.overlay_line2, args.timeout,
            )
            im = Image.open(io.BytesIO(data))
            im.load()
            ext = out_path.suffix.lower()
            if ext in (".jpg", ".jpeg"):
                im.convert("RGB").save(out_path, format="JPEG", quality=95)
            else:
                im.save(out_path, format="PNG")
            print(
                f"OK {out_path} channel={label} size={im.width}x{im.height} seed={seed} bytes={out_path.stat().st_size} elapsed={time.time() - t0:.1f}s",
                flush=True,
            )
            return 0
        except Exception as e:  # noqa: BLE001
            errors.append(f"zhipu-image: {e}")

    # 0.5 备用通道：Gemini 原生生图（复用已有 GEMINI_API_KEY，Workers AI 额度耗尽时接力）
    if os.environ.get("GEMINI_API_KEY", "").strip():
        try:
            data, label = _fetch_gemini_image(
                en, width, height, args.mode,
                args.overlay_line1, args.overlay_line2, args.timeout,
            )
            im = Image.open(io.BytesIO(data))
            im.load()
            ext = out_path.suffix.lower()
            if ext in (".jpg", ".jpeg"):
                im.convert("RGB").save(out_path, format="JPEG", quality=95)
            else:
                im.save(out_path, format="PNG")
            print(
                f"OK {out_path} channel={label} size={im.width}x{im.height} seed={seed} bytes={out_path.stat().st_size} elapsed={time.time() - t0:.1f}s",
                flush=True,
            )
            return 0
        except Exception as e:  # noqa: BLE001
            errors.append(f"gemini-image: {e}")

    for label, url, headers in attempts:
        try:
            raw = fetch_image(url, headers, args.timeout)
            im = Image.open(io.BytesIO(raw))
            im.load()
            ext = out_path.suffix.lower()
            if ext in (".jpg", ".jpeg"):
                im.convert("RGB").save(out_path, format="JPEG", quality=95)
            else:
                im.save(out_path, format="PNG")
            print(
                f"OK {out_path} channel={label} size={im.width}x{im.height} seed={seed} bytes={out_path.stat().st_size} elapsed={time.time() - t0:.1f}s",
                flush=True,
            )
            return 0
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", errors="replace")[:180]
            except Exception:
                pass
            errors.append(f"{label}: HTTP {e.code} {body}")
        except Exception as e:
            errors.append(f"{label}: {e}")

    print("FAIL all cloud image channels exhausted:", flush=True)
    for err in errors:
        print("  -", err, flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
