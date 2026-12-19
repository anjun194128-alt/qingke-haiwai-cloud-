# -*- coding: utf-8 -*-
"""账号1 倾刻海外：版式一致性门禁（BLOCK 级）。

用法：
    python .aws-article/check_layout_account1.py daily-five-20261213
    python .aws-article/check_layout_account1.py daily-five-20261213 --json

检查每篇 article.html：
 1. 模板标记残留 [[O]] / [[Y]] / [[/O]] / [[/Y]]  -> BLOCK
 2. 容器左右内边距 padding:0 8px  -> BLOCK（历史标准是 padding:0，靠微信默认留白）
 3. 正文段落字号非 17px / 行高非 2.0 / 非左对齐 -> BLOCK（16px/1.85/justify 是 12-11、12-12 的偏离版）
 4. 图注 #7a8c7a / 12px -> WARN（历史标准 #777 13px）
 5. 全文一篇 17px 正文段都没有 -> BLOCK
"""
import re, sys, json
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

MARKER = re.compile(r'\[\[\s*/?[A-Za-z]{1,3}\s*\]\]')
P_STYLE = re.compile(r'<p style="([^"]*)"')
CANON = "font-size:17px;line-height:2.0;text-align:left"


def check_one(f: Path) -> tuple[list[str], list[str]]:
    html = f.read_text(encoding="utf-8", errors="ignore")
    blocks, warns = [], []
    n_mk = len(MARKER.findall(html))
    if n_mk:
        blocks.append(f"模板标记残留 {n_mk} 处")
    if "padding:0 8px" in html:
        blocks.append("section 写了左右内边距 padding:0 8px")
    # 只揪偏离签名：16px 正文字号、两端对齐 justify（引语块的 margin:0 段落不算正文）
    bad = [s for s in P_STYLE.findall(html) if ("font-size:16px" in s or "text-align:justify" in s)]
    if bad:
        blocks.append(f"正文段落仍是 16px / 两端对齐 {len(bad)} 段（示例：{bad[0][:70]}）")
    if not any(CANON in html for _ in [0]):
        blocks.append("全文没有一处 17px/2.0/左对齐 的正文样式")
    if "color:#7a8c7a" in html:
        warns.append("图注用了 #7a8c7a（标准是 #777 / 13px）")
    n_e = len(re.findall(r'<img\b[^>]*class="[^"]*we-emoji[^"]*"[^>]*/?>', html, re.I))
    if n_e:
        blocks.append(f"正文含 emoji 表情图 {n_e} 个（2026-12-13 用户令：不要表情包）")
    return blocks, warns


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    as_json = "--json" in sys.argv
    if not args:
        print("用法：check_layout_account1.py <批次目录> [--json]")
        return 2
    batch = Path(args[0])
    if not batch.is_absolute():
        batch = BASE / batch
    if not batch.is_dir():
        print(f"[ERR] 批次目录不存在：{batch}")
        return 2

    results, total_block = [], 0
    for f in sorted(batch.glob("*/article.html")):
        blocks, warns = check_one(f)
        total_block += len(blocks)
        results.append({"file": str(f.relative_to(batch)), "blocks": blocks, "warns": warns})
        if not as_json:
            flag = "BLOCK" if blocks else "PASS "
            print(f"{flag} {f.parent.name}")
            for b in blocks:
                print(f"        ✗ {b}")
            for w in warns:
                print(f"        ! {w}")
    if as_json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print(f"\n{len(results)} 篇 | BLOCK 项 {total_block}")
    return 0 if total_block == 0 else 1


if __name__ == "__main__":
    sys.exit(main())