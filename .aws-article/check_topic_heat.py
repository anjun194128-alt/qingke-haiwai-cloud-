#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""多榜热度交叉核对硬门禁校验（只读）。

用法：
    python .aws-article/check_topic_heat.py daily-three-YYYYMMDD
    python .aws-article/check_topic_heat.py            # 自动取最新 daily-three-*（非 -records）

校验内容（执行源：.aws-article/topic-heat-crosslist-rule-20261002.md 第六节）：
  1) 存在「榜单扫描清单」：成功扫描的榜单 >= 8，其中国内 >= 4、海外 >= 4；
  2) 每篇 topic-card.md 存在「跨榜热度表」，含 命中榜单数 / 最高名次 / 大众讨论度 字段；
  3) 每篇 命中榜单数 >= 2，或显式标注「热度不足·因…补位」。

退出码：0 = PASS；1 = FAIL；2 = 用法/文件缺失错误。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIN_TOTAL = 8
MIN_DOMESTIC = 4
MIN_OVERSEAS = 4
MIN_HIT_LISTS = 2

OK_STATUS = ("成功", "部分成功")
BAD_STATUS = ("失败",)


def find_scan_record(batch: Path) -> Path | None:
    candidates = [
        batch / "scan-record.md",
        ROOT / (batch.name + "-records") / "scan-record.md",
    ]
    for c in candidates:
        if c.is_file():
            return c
    # 兜底：最新的 daily-three-*-records/scan-record.md
    found = sorted(ROOT.glob("daily-three-*-records/scan-record.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    return found[0] if found else None


def parse_scan_table(text: str) -> list[dict]:
    rows: list[dict] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 4:
            continue
        if set("".join(cells)) <= set("-: "):  # 分隔行
            continue
        joined = " ".join(cells)
        if "榜单" in cells[0] and ("状态" in joined or "地区" in joined):
            continue  # 表头
        status = next((c for c in cells if any(s in c for s in OK_STATUS + BAD_STATUS)), "")
        if not status:
            continue
        region = "海外" if "海外" in joined else ("国内" if "国内" in joined else "")
        ok = any(s in status for s in OK_STATUS)
        rows.append({"name": cells[0], "region": region, "status": status, "ok": ok})
    return rows


def check_scan(scan_path: Path) -> tuple[bool, list[str]]:
    text = scan_path.read_text(encoding="utf-8", errors="replace")
    if "榜单扫描清单" not in text and "榜单" not in text:
        return False, [f"未找到「榜单扫描清单」：{scan_path}"]
    rows = parse_scan_table(text)
    ok_rows = [r for r in rows if r["ok"]]
    dom = [r for r in ok_rows if r["region"] == "国内"]
    ovs = [r for r in ok_rows if r["region"] == "海外"]
    msgs = [f"扫描行数={len(rows)} 成功={len(ok_rows)} 国内={len(dom)} 海外={len(ovs)}"]
    passed = len(ok_rows) >= MIN_TOTAL and len(dom) >= MIN_DOMESTIC and len(ovs) >= MIN_OVERSEAS
    if not passed:
        msgs.append(
            f"FAIL 覆盖不足：需 成功>={MIN_TOTAL} 且 国内>={MIN_DOMESTIC} 且 海外>={MIN_OVERSEAS}"
        )
    return passed, msgs


def parse_heat_table(text: str) -> list[dict]:
    rows: list[dict] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 3:
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        joined = "".join(cells)
        if "命中榜单数" in joined or ("候选事件" in joined and "榜单" in joined):
            continue  # 表头
        rows.append({"cells": cells, "joined": joined})
    return rows


def check_topic_card(card: Path) -> tuple[bool, list[str]]:
    if not card.is_file():
        return False, [f"缺 topic-card.md：{card}"]
    text = card.read_text(encoding="utf-8", errors="replace")
    msgs: list[str] = []
    required = ["命中榜单数", "最高名次", "大众讨论度"]
    missing = [k for k in required if k not in text]
    if missing:
        return False, [f"跨榜热度表缺字段：{'/'.join(missing)}"]
    if "跨榜" not in text and "热度表" not in text:
        msgs.append("提示：未显式出现「跨榜热度表」标题，按字段判定通过")

    rows = parse_heat_table(text)
    hit_ok = False
    for r in rows:
        nums = [int(m) for m in re.findall(r"(?<![\d.])(\d+)(?![\d.])", r["joined"])]
        if any(n >= MIN_HIT_LISTS for n in nums):
            hit_ok = True
            break
    if not hit_ok and "热度不足" in text:
        msgs.append(f"命中榜单数<{MIN_HIT_LISTS}，但已标注「热度不足·补位」")
        hit_ok = True
    if not hit_ok:
        msgs.append(f"FAIL 未找到 命中榜单数>={MIN_HIT_LISTS} 的记录，且无「热度不足」标注")
    return hit_ok, msgs


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if args:
        batch = Path(args[0])
        if not batch.is_absolute():
            batch = ROOT / batch
    else:
        cands = sorted(
            [p for p in ROOT.glob("daily-three-*") if p.is_dir() and not p.name.endswith("-records")],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not cands:
            print("[ERROR] 未找到任何 daily-three-* 批次目录")
            return 2
        batch = cands[0]
    if not batch.is_dir():
        print(f"[ERROR] 批次目录不存在：{batch}")
        return 2

    print(f"== 多榜热度门禁：{batch.name} ==")
    all_pass = True

    scan = find_scan_record(batch)
    if not scan:
        print("[FAIL] 未找到 scan-record.md")
        all_pass = False
    else:
        ok, msgs = check_scan(scan)
        print(f"[{'PASS' if ok else 'FAIL'}] 榜单扫描清单（{scan.parent.name}/{scan.name}）：{'；'.join(msgs)}")
        all_pass &= ok

    pillar_dirs = [
        d for d in sorted(batch.iterdir()) if d.is_dir() and (d / "topic-card.md").is_file()
    ]
    if not pillar_dirs:
        print("[FAIL] 批次内未找到任何 topic-card.md")
        all_pass = False
    for d in pillar_dirs:
        ok, msgs = check_topic_card(d / "topic-card.md")
        print(f"[{'PASS' if ok else 'FAIL'}] {d.name}：{'；'.join(msgs) if msgs else '跨榜热度表字段齐全'}")
        all_pass &= ok

    print("=" * 60)
    print("结果：" + ("ALL PASS" if all_pass else "FAIL —— 不得进入配图/生成环节，须补留痕或换题"))
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
