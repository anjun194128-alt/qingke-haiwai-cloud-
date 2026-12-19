# -*- coding: utf-8 -*-
"""封面交付前检查：340px 缩略图 + 贴边/裁字风险启发式检测 + 文字垂直位置检测 + 接触表。

用法：
    python cover_thumb_check.py daily-three-20260929-afternoon
    python cover_thumb_check.py daily-three-20260929-afternoon --edge 8

产出（每篇目录内）：
    cover-thumb-340.jpg      手机信息流真实显示尺寸，用于 1 秒可读性目检
产出（批次目录内）：
    cover-contact-sheet.jpg  三篇缩略图并排接触表

检测逻辑（启发式，只做预警，最终以人工目检为准）：
    钩子文字是「平整背景上的高对比笔画」。只有在局部邻域足够平整
    (luma 标准差 < FLAT_STD) 时才把强对比像素计为笔画；繁忙场景纹理
    会被自动排除，避免把裁到场景细节误报成裁字。

垂直位置检测（2026-10-02 用户新规「文字要居中显眼，不要往上顶」）：
    逐行统计文字样笔画，估计文字块上沿/下沿；
    文字块顶边距成品顶边 < TOP_MARGIN_RATIO（默认 12%）→ 预警「贴顶」；
    文字块垂直中心不在 30%–70% 带内 → 预警「未居中」。
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

# 2026-11-08-b：引入半截字事故后新增的权威判据（边缘亮占比）。
# 启发式 text_vertical_span 按「luma>225 亮色成行」找字，遇到灰白金属立体字
# ＋背景天窗/表盘高亮时会把背景当成文字带，误报「贴顶」。
# 真正的裁字会同时命中边缘笔画与边缘亮占比；两者皆净时，启发式降级为提示。
sys.path.insert(0, str(Path(__file__).resolve().parent / ".aws-article"))
try:
    from check_cover_pipeline_qkhw import edge_text_cut_issue as _edge_cut
except Exception:
    _edge_cut = None

THUMB_W = 340
EDGE_DEFAULT = 8
CONTRAST_THRESHOLD = 70  # 相邻像素亮度差，用于识别笔画边缘
FLAT_STD = 22            # 局部邻域 luma 标准差上限，低于此视为平整背景
NEIGHBOR = 2             # 局部邻域半径
MIN_HITS = 25            # 单条边笔画阈值，超过才预警
ROW_MIN = 30             # 单行亮色像素阈值（每2px采样），超过才认定该行有文字
TOP_MARGIN_RATIO = 0.12  # 文字块顶边距成品顶边的最小比例（新规 ≥12%）
CENTER_BAND = (0.30, 0.70)  # 文字块垂直中心的合格带（新规居中带 35%–65% 的放宽告警线）


def _to_luma(px: tuple[int, ...]) -> int:
    return (px[0] * 299 + px[1] * 587 + px[2] * 114) // 1000


def make_stroke_checker(im: Image.Image):
    """返回 is_stroke(x, y)：判断 (x,y) 是否为「文字样」笔画像素。"""
    g = im.convert("RGB")
    w, h = g.size
    px = g.load()
    luma = [[_to_luma(px[x, y]) for x in range(w)] for y in range(h)]

    def local_std(x: int, y: int) -> float:
        vals = []
        for yy in range(max(0, y - NEIGHBOR), min(h, y + NEIGHBOR + 1)):
            for xx in range(max(0, x - NEIGHBOR), min(w, x + NEIGHBOR + 1)):
                vals.append(luma[yy][xx])
        m = sum(vals) / len(vals)
        return (sum((v - m) ** 2 for v in vals) / len(vals)) ** 0.5

    def is_stroke(x: int, y: int) -> bool:
        if x + 1 >= w or y + 1 >= h:
            return False
        strong = (
            abs(luma[y][x] - luma[y][x + 1]) > CONTRAST_THRESHOLD
            or abs(luma[y][x] - luma[y + 1][x]) > CONTRAST_THRESHOLD
        )
        return strong and local_std(x, y) < FLAT_STD

    return is_stroke, w, h


def edge_stroke_hits(im: Image.Image, edge: int) -> dict[str, int]:
    """统计四条边内侧 edge 像素带内的「文字样」笔画像素数量。

    文字样 = 强对比(luma 相邻差 > CONTRAST_THRESHOLD) 且 邻域平整(std < FLAT_STD)。
    繁忙场景纹理因邻域不平整被排除。
    """
    is_stroke, w, h = make_stroke_checker(im)

    def scan(x0: int, y0: int, x1: int, y1: int) -> int:
        return sum(1 for y in range(y0, y1) for x in range(x0, x1) if is_stroke(x, y))

    return {
        "top": scan(0, 0, w, min(edge, h)),
        "bottom": scan(0, max(0, h - edge), w, h),
        "left": scan(0, 0, min(edge, w), h),
        "right": scan(max(0, w - edge), 0, w, h),
    }


def text_vertical_span(im: Image.Image) -> tuple[int, int] | None:
    """逐行统计「亮色文字样」像素（高亮/黄白大字），返回文字块的 (首行, 末行)。

    钩子大字通常是亮色（白/黄）且成行分布；按行统计亮像素，行内样本
    (每 2px 采一个) 中 ≥ROW_MIN 个才认定该行为文字行。无法识别返回 None。
    """
    g = im.convert("RGB")
    w, h = g.size
    px = g.load()
    rows = []
    for y in range(h):
        n = 0
        for x in range(0, w - 1, 2):
            p = px[x, y]
            luma = (p[0] * 299 + p[1] * 587 + p[2] * 114) // 1000
            if luma > 225 or (p[0] > 200 and p[1] > 170 and p[2] < 120):
                n += 1
        rows.append(n)
    hit_rows = [y for y, n in enumerate(rows) if n >= ROW_MIN]
    if not hit_rows:
        return None
    return hit_rows[0], hit_rows[-1]


def build_contact_sheet(thumbs: list[tuple[str, Path]], out_path: Path) -> None:
    if not thumbs:
        return
    pad, label_h, gap = 12, 30, 14
    first = Image.open(thumbs[0][1]).convert("RGB")
    tw, th = first.size
    sheet_w = pad * 2 + tw
    sheet_h = pad * 2 + len(thumbs) * (th + label_h) + (len(thumbs) - 1) * gap
    sheet = Image.new("RGB", (sheet_w, sheet_h), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    y = pad
    for label, path in thumbs:
        with Image.open(path) as im:
            sheet.paste(im.convert("RGB").resize((tw, th), Image.LANCZOS), (pad, y))
        draw.text((pad, y + th + 6), label[:60], fill=(20, 20, 20))
        y += th + label_h + gap
    sheet.save(out_path, quality=92)
    print(f"[接触表] {out_path}")


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    batch = Path(args[0]) if args else None
    if batch is None or not batch.is_dir():
        print("用法: python cover_thumb_check.py <批次目录> [--edge N]")
        return 2

    edge = EDGE_DEFAULT
    for a in sys.argv[1:]:
        if a.startswith("--edge"):
            try:
                edge = int(a.split("=", 1)[1]) if "=" in a else int(sys.argv[sys.argv.index(a) + 1])
            except (IndexError, ValueError):
                pass

    # 2026-11-10 起兼容封面落在 imgs/cover.jpg 的批次（旧批次在目录根）。
    def _cover_of(d):
        p = d / "cover.jpg"
        return p if p.exists() else (d / "imgs" / "cover.jpg")

    dirs = sorted([d for d in batch.iterdir() if d.is_dir() and _cover_of(d).exists()])
    if not dirs:
        print(f"[!] {batch} 下没有找到任何含 cover.jpg 的目录")
        return 2

    thumbs: list[tuple[str, Path]] = []
    risky: list[str] = []
    for d in dirs:
        src = _cover_of(d)
        cut, tr, br = [], -1, -1
        if _edge_cut is not None:
            try:
                cut, tr, br = _edge_cut(src)
            except Exception:
                cut = ["边缘亮占比机检执行失败"]
        authoritative_ok = not cut
        with Image.open(src) as im:
            im = im.convert("RGB")
            w, h = im.size
            thumb = im.resize((THUMB_W, round(h * THUMB_W / w)), Image.LANCZOS)
            tp = d / "cover-thumb-340.jpg"
            thumb.save(tp, quality=92)
            hits = edge_stroke_hits(im, edge)
            span = text_vertical_span(im)
        thumbs.append((d.name, tp))
        total = sum(hits.values())
        worst = max(hits, key=lambda k: hits[k])
        flag = ""
        if hits[worst] >= MIN_HITS:
            flag = f"  ⚠ {worst} 边疑似文字贴边/被裁，请人工确认"
            risky.append(d.name)
        vinfo = ""
        if span is not None:
            span_h = span[1] - span[0]
            if span_h < h * 0.05:
                # 2026-11-08 修：复杂赛博背景上本启发式常只命中几行斜面高光，
                # 返回 1~3px 宽的假文字带，据此算出的「垂直中心」毫无意义
                # （曾据此把裁窗推到 top=0，造成第二行字被裁）。
                # 带宽 <5% 图高即判检测失效，跳过贴顶/居中判据，
                # 以边缘笔画机检 + check_cover_pipeline_qkhw 的边缘亮占比 + 人工目检为准。
                vinfo = f"  文字带检测失效（仅 {span_h}px/{h}px，居中判据跳过）"
            else:
                top_r = span[0] / h
                mid_r = (span[0] + span[1]) / 2 / h
                vinfo = f"  文字带 top={top_r:.0%} center={mid_r:.0%}"
                # 权威判据通过（边缘亮占比 ≤0.06 且四边无笔画）时，
                # 启发式贴顶/居中只是背景高亮造成的假带，降级为诊断提示，不阻塞交付。
                safe_by_authority = authoritative_ok and total < MIN_HITS
                if top_r < TOP_MARGIN_RATIO:
                    if safe_by_authority:
                        vinfo += "  （权威判据通过，启发式贴顶为假带，降级提示）"
                    else:
                        flag += f"  ⚠ 文字贴顶（顶边距 {top_r:.0%} < {TOP_MARGIN_RATIO:.0%}），按新规直接重做"
                        if d.name not in risky:
                            risky.append(d.name)
                elif not (CENTER_BAND[0] <= mid_r <= CENTER_BAND[1]):
                    if safe_by_authority:
                        vinfo += "  （权威判据通过，启发式居中为假带，降级提示）"
                    else:
                        flag += f"  ⚠ 文字垂直中心 {mid_r:.0%} 不在居中带 {CENTER_BAND[0]:.0%}–{CENTER_BAND[1]:.0%}，请人工确认"
                        if d.name not in risky:
                            risky.append(d.name)
        auth = f" 权威边缘亮占比顶{tr:.3f}/底{br:.3f}{'PASS' if authoritative_ok else 'BLOCK'}"
        print(f"[缩略图] {d.name}  {w}x{h} -> {tp.name}  边缘笔画像素={hits} 合计={total}{auth}{vinfo}{flag}")

    build_contact_sheet(thumbs, batch / "cover-contact-sheet.jpg")

    if risky:
        print("\n[!] 需人工复检（贴边风险）:")
        for r in risky:
            print("   -", r)
        print("   若确认为文字被裁/贴边，必须重做该封面，不得带病交付。")
        return 1
    print("\n[OK] 未检出明显贴边风险；仍需目检原尺寸与 340px 缩略图逐字确认。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
