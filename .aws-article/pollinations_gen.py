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
import io
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

BASE_DIR = Path(__file__).resolve().parent.parent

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


def main() -> int:
    ap = argparse.ArgumentParser(description="Pollinations 云端 AI 生图（封面 / 四格漫画）")
    ap.add_argument("--mode", choices=["cover", "comic"], default="cover")
    ap.add_argument("--prompt", default="")
    ap.add_argument("--prompt-file", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--width", type=int, default=0)
    ap.add_argument("--height", type=int, default=0)
    ap.add_argument("--model", default="")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--timeout", type=int, default=180)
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
