# -*- coding: utf-8 -*-
"""配图查重 + 废图检测门禁（2026-11-25 用户令，永久有效，账号1）

起因（daily-three-20261125 事故）：
  - 同一来源 URL 在一篇内被占用 2~4 格（Suno 首页 ×4、Apple Music 同页 ×3），
    跨篇出现 md5 逐字节完全相同的同一张废图（anthropic IMG4 == dell IMG7）。
  - 裁切坐标出错产出「90% 黑块 + 顶部一条图表带」的碎裁废图，
    check_image_blank 只查白空白查不出，机检全绿放行入箱。

本门禁四类检查（任一 BLOCK 即不得出预览、不得入箱）：
  1. md5 精确重复：篇内 + 跨篇，逐字节相同即 BLOCK。
  2. 感知哈希重复：16x16 差分哈希 dHash，篇内距离 <=DUP_INTRA、跨篇距离 <=DUP_CROSS 即 BLOCK
     （同一页反复截图 / 同一张图换格式都会命中；与 cloud/real_images.py 选图去重的
     dHash<=28 口径一致，避免 aHash 对同亮度不同构图图片误杀）。
  3. 废图检测：
     a. 近黑占比 >= BLACK_FRAC（抓整幅黑块/黑底碎裁）；
     b. 全图灰度标准差 < UNIFORM_STD（近乎纯色无内容）；
     c. 内容带残缺：连续 >=STRIP_FRAC 的行几乎无墨迹而仅剩一条窄内容带
        （抓「顶部 30px 图表带 + 下方全黑」式碎裁）；
     d. 有效信息区过小：墨迹占比 < INK_MIN2 且近黑近白合计 >= 0.85。
  4. 来源 URL 重复占用：一篇内同一 URL 占用 >=URL_MAX_INTRA 格即 BLOCK；
     跨篇同 URL 各自占用 >=2 也 BLOCK（不同主题文章不得共用同一页面截图凑数）。

用法：
    python .aws-article/check_image_dup_quality.py daily-three-YYYYMMDD
    python .aws-article/check_image_dup_quality.py <文章目录> [...]

退出码 0 = ALL PASS，1 = 存在 BLOCK，2 = 环境错误。
扫描对象为各篇 imgs/final/IMG*.jpg（正文 12 图）；GIF/px-01/封面不在本门禁范围。
"""
from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

try:
    import numpy as np
    from PIL import Image
except ImportError:
    print("需要 numpy / pillow")
    raise SystemExit(2)

DUP_INTRA = 28      # 篇内 dHash(16x16) 距离阈值，与选图引擎 real_images.py 一致
DUP_CROSS = 24      # 跨篇 dHash(16x16) 距离阈值（跨篇更严，防不同主题复用同图）
BLACK_LEVEL = 24    # 近黑像素阈值（0-255）
BLACK_FRAC = 0.55   # 近黑占比判废
UNIFORM_STD = 7.0   # 灰度标准差判废（近乎纯色）
INK_LEVEL = 210     # 墨迹亮度阈值
INK_MIN2 = 0.004    # 有效墨迹占比下限（废图 d）
DEAD_FRAC = 0.85    # 近黑+近白合计占比上限
STRIP_FRAC = 0.80   # 连续无墨迹行占比（内容带残缺）
STRIP_TOL = 0.995   # 行内近黑近白占比视为该行无内容
URL_MAX_INTRA = 2   # 一篇内同一 URL 最大占用格数


def ahash(path: Path) -> str:
    """16x16 均值哈希（保留供历史对照，不作主判据）。"""
    with Image.open(path) as im:
        g = im.convert("L").resize((16, 16))
        px = list(g.get_flattened_data()) if hasattr(g, "get_flattened_data") else list(g.getdata())
    avg = sum(px) / len(px)
    return "".join("1" if v > avg else "0" for v in px)


def dhash(path: Path, size: int = 16) -> str:
    """16x16 差分哈希：对整体明暗分布不敏感，仅对构图/结构相似敏感，与 cloud/real_images.py 同口径。"""
    with Image.open(path) as im:
        g = im.convert("L").resize((size + 1, size))
        px = list(g.get_flattened_data()) if hasattr(g, "get_flattened_data") else list(g.getdata())
    w = size + 1
    return "".join(
        "1" if px[y * w + x + 1] > px[y * w + x] else "0"
        for y in range(size) for x in range(size)
    )


def hamming(a: str, b: str) -> int:
    return sum(1 for x, y in zip(a, b) if x != y)


def quality_blocks(path: Path) -> list[str]:
    """单图废图检测，返回 BLOCK 项列表。"""
    issues: list[str] = []
    with Image.open(path) as im:
        a = np.asarray(im.convert("L")).astype(np.int16)
    h, w = a.shape
    dark = a <= BLACK_LEVEL
    white = a >= 250
    ink = a < INK_LEVEL
    dark_f, white_f, ink_f = dark.mean(), white.mean(), ink.mean()

    if dark_f >= BLACK_FRAC:
        issues.append(f"近黑占比 {dark_f:.1%}（≥{BLACK_FRAC:.0%}，碎裁黑块废图）")
    if a.std() < UNIFORM_STD:
        issues.append(f"全图近乎纯色（灰度标准差 {a.std():.1f} < {UNIFORM_STD}）")
    if ink_f < INK_MIN2 and (dark_f + white_f) >= DEAD_FRAC:
        issues.append(f"有效墨迹 {ink_f:.2%} 过小、近黑+近白 {(dark_f + white_f):.0%}")
    # 内容带残缺：行级无内容占比过高，仅剩窄内容带
    row_dead = ((dark | white).mean(axis=1) >= STRIP_TOL)
    if row_dead.mean() >= STRIP_FRAC and ink_f > 0.005:
        issues.append(f"内容带残缺：{row_dead.mean():.0%} 行无墨迹，仅剩窄内容带（疑似裁切坐标错误）")
    return issues


def load_urls(slug_dir: Path) -> dict[str, str]:
    """读 image-sources.json 返回 IMGn -> url。"""
    f = slug_dir / "image-sources.json"
    if not f.exists():
        return {}
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[WARN] {f.name} 解析失败：{e}")
        return {}
    out = {}
    items = d.get("images", []) if isinstance(d, dict) else d
    if not isinstance(items, list):
        return out
    for it in items:
        if not isinstance(it, dict):
            continue
        img = it.get("img") or it.get("id") or it.get("slot")
        url = it.get("url") or it.get("source_page")
        if img and url:
            out[img] = str(url).rstrip("/")
    return out


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    roots = []
    for a in argv[1:]:
        p = Path(a)
        if not p.exists():
            print(f"[ERR] 目录不存在：{p}")
            return 2
        if (p / "imgs").exists():
            roots.append(p)
        else:
            roots.extend(sorted(x for x in p.iterdir() if x.is_dir() and (x / "imgs").exists()))
    if not roots:
        print("[ERR] 未找到含 imgs/ 的文章目录")
        return 2

    fails: list[str] = []
    md5_map: dict[str, list[str]] = defaultdict(list)
    hash_map: list[tuple[str, str, str]] = []  # (key, slug, hash)

    for slug_dir in roots:
        slug = slug_dir.name
        finals = sorted((slug_dir / "imgs" / "final").glob("IMG*.jpg"))
        if not finals:
            finals = sorted((slug_dir / "imgs").glob("IMG*.jpg"))
        print(f"\n== {slug}（{len(finals)} 张正文图）")
        for f in finals:
            # 1 质量检测
            for it in quality_blocks(f):
                fails.append(f"{slug}/{f.name} 废图：{it}")
                print(f"  [BLOCK] {f.name} 废图：{it}")
            # 2 md5
            data = f.read_bytes()
            md5 = hashlib.md5(data).hexdigest()
            md5_map[md5].append(f"{slug}/{f.name}")
            # 3 感知哈希（dHash，与选图引擎同口径）
            hash_map.append((f"{slug}/{f.name}", slug, dhash(f)))

        # 4 URL 占用
        urls = load_urls(slug_dir)
        cnt = Counter(urls.get(f.stem, f"missing:{f.stem}") for f in finals)
        for u, n in cnt.items():
            if not u.startswith("missing:") and n > URL_MAX_INTRA:
                fails.append(f"{slug} 同一 URL 占用 {n} 格（>{URL_MAX_INTRA}）：{u}")
                print(f"  [BLOCK] 同一 URL 占用 {n} 格：{u}")

    # md5 跨篇/篇内
    for md5, keys in sorted(md5_map.items()):
        if len(keys) > 1:
            fails.append(f"md5 逐字节相同：{', '.join(keys)}")
            print(f"\n[BLOCK] md5 重复：{', '.join(keys)}")

    # 感知哈希重复
    seen_pairs = set()
    for i in range(len(hash_map)):
        for j in range(i + 1, len(hash_map)):
            k1, s1, h1 = hash_map[i]
            k2, s2, h2 = hash_map[j]
            if k1 == k2:
                continue
            d = hamming(h1, h2)
            th = DUP_INTRA if s1 == s2 else DUP_CROSS
            if d <= th:
                pair = tuple(sorted([k1, k2]))
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                scope = "篇内" if s1 == s2 else "跨篇"
                fails.append(f"{scope}感知重复（距离{d}）：{k1} ≈ {k2}")
                print(f"\n[BLOCK] {scope}感知重复（距离{d}）：{k1} ≈ {k2}")

    print("\n" + "=" * 60)
    if fails:
        print(f"RESULT: BLOCK（{len(fails)} 项）")
        for x in fails:
            print(f"  - {x}")
        return 1
    print("RESULT: ALL PASS（查重 + 废图 + URL 占用）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
