# -*- coding: utf-8 -*-
"""配图零空白门禁（2026-10-03 用户严令，永久有效，两账号通用）

检查正文配图（imgs/ 下非 GIF 文件）是否存在：
  1. 边缘白边：从四边向内连续近白（>=240 且该行/列占比>=0.97）超过容差
  2. 内部空白带：15% 高度/宽度的滑动窗内，每行/每列几乎无墨迹
     （<0.5% 像素低于 210）且近白占比 >=0.90——抓截图半渲染、官方图自带
     留白/雾化渐变；白底文字报道页因有文字不被误判
  3. 几乎空白图：全图墨迹 <0.5% 且近白 >=90%

用法：
    python .aws-article/check_image_blank.py daily-three-YYYYMMDD[-afternoon]
    python .aws-article/check_image_blank.py <文章目录>

退出码 0 = ALL PASS，1 = 存在 BLOCK。
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    import numpy as np
    from PIL import Image
except ImportError:
    print("需要 numpy / pillow")
    raise SystemExit(2)

NEAR_WHITE = 240          # 近白像素阈值（0-255）
INK_LEVEL = 210           # 低于该亮度视为「墨迹」
INK_MIN = 0.005           # 行/列墨迹占比下限，低于此视为该行/列无内容
EDGE_FRAC = 0.97          # 行/列判定为空白的近白占比
EDGE_TOL_PX = 8           # 边缘白边像素容差
EDGE_TOL_RATIO = 0.03     # 边缘白边比例容差
BAND_RATIO = 0.15         # 内部空白带窗口比例
BAND_STEP = 0.05          # 滑动步长
BAND_FRAC = 0.90          # 空白窗内每行/列近白占比下限


def blocks(img_path: Path) -> list[str]:
    """返回该图的 BLOCK 项列表，空列表=通过。"""
    with Image.open(img_path) as im:
        a = np.asarray(im.convert("RGB"))
    h, w, _ = a.shape
    near_white = (a >= NEAR_WHITE).all(axis=2)
    ink = (a < INK_LEVEL).any(axis=2)
    issues: list[str] = []

    # 1 几乎空白图（连墨迹都几乎没有）
    if ink.mean() < INK_MIN and near_white.mean() >= 0.90:
        issues.append(f"几乎空白：墨迹 {ink.mean():.2%}、近白 {near_white.mean():.1%}")
        return issues

    white = near_white
    row_is_blank = white.mean(axis=1) >= EDGE_FRAC
    col_is_blank = white.mean(axis=0) >= EDGE_FRAC

    def run_len(mask) -> int:
        n = 0
        for v in mask:
            if v:
                n += 1
            else:
                break
        return n

    for name, n, tol_dim in (("顶部", run_len(row_is_blank), h),
                             ("底部", run_len(row_is_blank[::-1]), h),
                             ("左侧", run_len(col_is_blank), w),
                             ("右侧", run_len(col_is_blank[::-1]), w)):
        tol = max(EDGE_TOL_PX, tol_dim * EDGE_TOL_RATIO)
        if n > tol:
            issues.append(f"{name}白边 {n}px（容差 {tol:.0f}px）")

    # 2 内部空白带：窗内每行/列几乎无墨迹且近白占优
    row_blank = (ink.mean(axis=1) < INK_MIN) & (white.mean(axis=1) >= BAND_FRAC)
    col_blank = (ink.mean(axis=0) < INK_MIN) & (white.mean(axis=0) >= BAND_FRAC)
    win_h = max(1, int(h * BAND_RATIO))
    step_h = max(1, int(h * BAND_STEP))
    for i in range(0, h - win_h + 1, step_h):
        if row_blank[i:i + win_h].all():
            issues.append(f"横向空白带 y={i}..{i + win_h} / {h}")
            break
    win_w = max(1, int(w * BAND_RATIO))
    step_w = max(1, int(w * BAND_STEP))
    for j in range(0, w - win_w + 1, step_w):
        if col_blank[j:j + win_w].all():
            issues.append(f"纵向空白带 x={j}..{j + win_w} / {w}")
            break

    return issues


def article_dirs(target: Path) -> list[Path]:
    if (target / "article.html").exists():
        return [target]
    return sorted(p for p in target.iterdir() if (p / "imgs").is_dir())


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    ok = True
    for target in map(Path, sys.argv[1:]):
        dirs = article_dirs(target)
        if not dirs:
            print(f"[FAIL] {target} 下未找到文章目录")
            ok = False
            continue
        for art in dirs:
            imgs = art / "imgs"
            checked = 0
            local_bad = 0
            # 只处理图片文件：imgs/ 根目录常同时存放来源索引 .txt / .json 等辅助文件，
            # 传给 PIL 会抛 UnidentifiedImageError，导致整批门禁假失败。
            IMG_SUFFIX = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
            for f in sorted(x for x in imgs.iterdir() if x.is_file()):
                if f.suffix.lower() in {".gif"} or f.suffix.lower() not in IMG_SUFFIX:
                    continue
                checked += 1
                issues = blocks(f)
                if issues:
                    local_bad += 1
                    ok = False
                    print(f"  [BLOCK] {art.name}/{f.name}: " + "；".join(issues))
            print(f"== {art.name}: 检查 {checked} 张，空白问题 {local_bad} 张")
    print("=" * 50)
    print("结果：" + ("ALL PASS（配图零空白）" if ok else "FAIL：存在空白/白边，须裁边或换源重拍后重跑"))
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
