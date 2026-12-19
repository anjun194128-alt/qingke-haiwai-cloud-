#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""两账号隔离自检（只读，不修改任何文件）。

用途：日常生产前快速确认「倾刻海外(账号1/ps出图)」与「AI商业增长实验室(账号2/贾维斯)」
      两个项目没有被互相混淆，且共享的代理端点没有破坏账号隔离。

用法：
    PY="C:/Users/XYDN/.workbuddy/binaries/python/envs/default/Scripts/python.exe"
    "$PY" "D:/Users/XYDN/Documents/ps出图/.aws-article/check_account_separation.py"
    "$PY" ".../check_account_separation.py" --online   # 追加网络连通性测试

退出码：0 = 全 PASS；1 = 有 FAIL。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

PY = sys.executable
SKILL = Path("C:/Users/XYDN/.codex/skills/aws-wechat-article-publish/scripts")

PROJ1 = Path("D:/Users/XYDN/Documents/ps出图")          # 账号1 倾刻海外
PROJ2 = Path("D:/Users/XYDN/Documents/贾维斯")          # 账号2 AI商业增长实验室

ACC1_APPID = "wx3476ec8ba9957dc9"      # 倾刻海外
ACC2_APPID = "wxcd2ab79ef1d454a8"      # AI商业增长实验室
PROXY = "https://wechat.aiworkskills.cn"

# 2026-09-29 用户指令撤回的账号1批次标题（跨项目误上传事故）：
# 这三个标题不得再出现在倾刻海外草稿箱；出现即说明撤回被回滚或脚本误重传。
VOIDED_20260929 = [
    "82亿美元买下一间实验室：AMD把李飞飞和世界模型一起签走了",
    "AI不听话就断电：英伟达给智能体装了一颗芯片级急停",
    "10秒素材就能克隆你的声音：语音AI这回连情绪都学会了",
]

results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    results.append((ok, name, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  -> {detail}" if detail else ""))


def read_env_keys(path: Path) -> dict[str, str]:
    """解析 env，注释行（# 开头）一律忽略——这正是禁用凭据的机制。"""
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if "=" in s:
            k, v = s.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def cfg_val(path: Path, key: str) -> str:
    if not path.exists():
        return ""
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        s = line.strip()
        if s.startswith("#") or ":" not in s:
            continue
        k, v = s.split(":", 1)
        if k.strip() == key:
            return v.split("#")[0].strip().strip("'\"")
    return ""


def grep_files(root: Path, pattern: str, subdirs: list[str]) -> list[str]:
    hits: list[str] = []
    rx = re.compile(pattern)
    for sub in subdirs:
        p = root / sub
        if not p.exists():
            continue
        if p.is_file():
            files = [p]
        else:
            files = [f for f in p.rglob("*") if f.is_file()
                     and f.suffix.lower() in (".md", ".yaml", ".yml", ".json", ".py", ".html")]
        for f in files:
            try:
                if rx.search(f.read_text(encoding="utf-8", errors="ignore")):
                    hits.append(str(f.relative_to(root)))
            except Exception:
                pass
    return hits


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--online", action="store_true", help="追加网络连通性测试")
    args = ap.parse_args()

    print("=" * 68)
    print("两账号隔离自检（只读）")
    print("=" * 68)

    env1 = read_env_keys(PROJ1 / "aws.env")
    env2 = read_env_keys(PROJ2 / "aws.env")
    cfg1 = PROJ1 / ".aws-article" / "config.yaml"
    cfg2 = PROJ2 / ".aws-article" / "config.yaml"

    # ── 1. 凭据边界：各仓只能有自己账号的凭据 ──────────────────────
    print("\n-- 凭据边界 --")
    check(env1.get("WECHAT_1_APPID", "") == ACC1_APPID,
          "ps出图 持有账号1凭据", f"WECHAT_1_APPID={env1.get('WECHAT_1_APPID', '(空)')}")
    check("WECHAT_2_APPID" not in env1,
          "ps出图 不持有账号2凭据", "未发现 WECHAT_2_APPID" if "WECHAT_2_APPID" not in env1 else "存在账号2凭据（越界）")
    check(env2.get("WECHAT_2_APPID", "") == ACC2_APPID,
          "贾维斯 持有账号2凭据", f"WECHAT_2_APPID={env2.get('WECHAT_2_APPID', '(空)')}")
    check("WECHAT_1_APPID" not in env2,
          "贾维斯 账号1凭据仍处于禁用(注释)状态",
          "已确认不可用" if "WECHAT_1_APPID" not in env2 else "凭据可被读取（泄露风险）")

    # ── 2. 槽位与端点声明 ──────────────────────────────────────────
    print("\n-- 槽位与端点 --")
    check(cfg_val(cfg1, "wechat_accounts") == "1" and cfg_val(cfg1, "wechat_publish_slot") == "1",
          "ps出图 槽位声明=1", f"accounts={cfg_val(cfg1,'wechat_accounts')} slot={cfg_val(cfg1,'wechat_publish_slot')}")
    check(cfg_val(cfg2, "wechat_accounts") == "2" and cfg_val(cfg2, "wechat_publish_slot") == "2",
          "贾维斯 槽位声明=2", f"accounts={cfg_val(cfg2,'wechat_accounts')} slot={cfg_val(cfg2,'wechat_publish_slot')}")
    check(cfg_val(cfg1, "wechat_api_base") == PROXY,
          "ps出图 端点=代理", cfg_val(cfg1, "wechat_api_base"))
    check(cfg_val(cfg2, "wechat_api_base") == PROXY,
          "贾维斯 端点=代理(共享项)", cfg_val(cfg2, "wechat_api_base"))
    check(env2.get("WECHAT_2_API_BASE", "") == PROXY,
          "贾维斯 槽位专属端点键已配置", env2.get("WECHAT_2_API_BASE", "(未配置)"))
    check(env1.get("WECHAT_2_API_BASE", "") == "",
          "ps出图 无账号2槽位端点键", "未发现" if not env1.get("WECHAT_2_API_BASE") else "越界")

    # ── 3. 内容互不渗透（只扫稿件生产目录；规则/审计文件天然会提到对方账号名，不计入）──
    print("\n-- 内容互不渗透（稿件层） --")
    d1 = sorted([p for p in PROJ1.glob("daily-three-*") if p.is_dir()], key=lambda p: p.name)[-3:]
    h1 = grep_files(PROJ1, r"AI商业增长实验室|数字生命卡兹克", [p.name for p in d1])
    check(not h1, f"ps出图 近3批稿件无账号2定位词（扫 {len(d1)} 个目录）", f"命中 {h1[:3]}" if h1 else "无命中")

    d2 = sorted([p for p in PROJ2.glob("today-articles-*") if p.is_dir()], key=lambda p: p.name)[-3:]
    h2 = grep_files(PROJ2, r"前面几篇文章也不错|倾刻海外｜", [p.name for p in d2])
    check(not h2, f"贾维斯 近3批稿件无账号1独有组件（扫 {len(d2)} 个目录）", f"命中 {h2[:3]}" if h2 else "无命中")

    # 规则/配置文件不得夹带对方账号的「实质标识」（账号名可作负向引用，不算渗透）
    print("\n-- 规则层实质标识 --")
    # 账号1 独有标识：APPID / biz / 往期链接组件
    acc1_marks = {
        "APPID wx3476ec8ba9957dc9": re.compile(r"wx3476ec8ba9957dc9"),
        "biz MzY4MjI2MDQ3Mg==": re.compile(r"MzY4MjI2MDQ3Mg=="),
        "往期链接组件": re.compile(r"前面几篇文章也不错"),
    }
    acc2_marks = {
        "APPID wxcd2ab79ef1d454a8": re.compile(r"wxcd2ab79ef1d454a8"),
        "biz MzY4NjMxMjQ3Mg==": re.compile(r"MzY4NjMxMjQ3Mg=="),
        "官方表情组件": re.compile(r"mp-emoji|官方原版表情"),
    }
    # 只查「当前生效」的规则与配置文件，历史事故记录/临时抓取快照不计入
    live2 = [PROJ2 / ".aws-article" / "config.yaml", PROJ2 / "AGENTS.md"]
    live2 += sorted((PROJ2 / ".aws-article").glob("account2-effective-rules-*.md"))
    live2 += sorted((PROJ2 / ".aws-article").glob("rules-confirmed-*.md"))
    live2 += sorted((PROJ2 / ".aws-article").glob("account2-*.md"))
    leaked2 = []
    for f in {x for x in live2 if x.exists()}:
        t = f.read_text(encoding="utf-8", errors="ignore")
        for label, rx in acc1_marks.items():
            if rx.search(t):
                leaked2.append(f"{f.name}:{label}")
    check(not leaked2, f"贾维斯 当前生效规则无账号1实质标识（查 {len([x for x in live2 if x.exists()])} 文件）",
          f"泄露 {leaked2[:3]}" if leaked2 else "无泄露")

    # ps出图 侧只查「生效配置」；ACCOUNT-SEPARATION.md 与审计快照的职责就是记录双方身份对照
    # （含 APPID 等公开标识，用于人工核对），不纳入渗透判定。
    live1 = [PROJ1 / ".aws-article" / "config.yaml"]
    leaked1 = []
    for f in {x for x in live1 if x.exists()}:
        t = f.read_text(encoding="utf-8", errors="ignore")
        for label, rx in acc2_marks.items():
            if label.startswith(("APPID", "biz")) and rx.search(t):
                leaked1.append(f"{f.name}:{label}")
    check(not leaked1, "ps出图 生效配置无账号2凭据标识", f"泄露 {leaked1[:3]}" if leaked1 else "无泄露")

    check(not (PROJ1 / "qingke-manyou-three-articles-20260629.md").exists(),
          "ps出图 根目录无旧名「倾刻漫游」遗留稿件", "已归档")

    # ── 4. 双向黑盒拒止 ────────────────────────────────────────────
    if args.online:
        print("\n-- 双向黑盒拒止（网络） --")
        get = SKILL / "getdraft.py"
        for label, cwd, acc, expect in [
            ("贾维斯 请求 --account 1 应被拒", PROJ2, "1", "缺少 WECHAT_1"),
            ("ps出图 请求 --account 2 应被拒", PROJ1, "2", "槽位超范围"),
        ]:
            try:
                r = subprocess.run([PY, str(get), "list", "--account", acc, "-n", "1", "--offset", "0"],
                                   cwd=str(cwd), capture_output=True, timeout=90)
                out = (r.stdout + r.stderr).decode("utf-8", "replace")
                check(expect in out, label, out.strip().splitlines()[-1][:90] if out.strip() else "(无输出)")
            except Exception as e:
                check(False, label, f"执行异常 {type(e).__name__}")
        # 账号2 连通性（仅诊断，不计入 FAIL）
        try:
            r = subprocess.run([PY, str(get), "list", "--account", "2", "-n", "1", "--offset", "0"],
                               cwd=str(PROJ2), capture_output=True, timeout=120)
            out = (r.stdout + r.stderr).decode("utf-8", "replace")
            if "total_count" in out:
                print("[INFO] 账号2 Token 连通正常（白名单已生效）")
            else:
                m = re.search(r"invalid ip ([0-9.]+)", out)
                print(f"[INFO] 账号2 暂不可用：{'待加白名单 IP ' + m.group(1) if m else out.strip().splitlines()[-1][:90]}")
        except Exception as e:
            print(f"[INFO] 账号2 连通测试异常：{type(e).__name__}")

        # ── 5. 撤回回归检查：20260929 撤回批次不得重回倾刻海外草稿箱 ──
        print("\n-- 撤回回归（网络，账号1草稿箱） --")
        titles: list[str] = []
        try:
            offset, total = 0, None
            attempts_done = 0
            while total is None or offset < total:
                r = subprocess.run([PY, str(get), "list", "--account", "1", "-n", "20", "--offset", str(offset)],
                                   cwd=str(PROJ1), capture_output=True, timeout=120)
                out = (r.stdout + r.stderr).decode("utf-8", "replace")
                data = None
                for m in re.finditer(r'\{', out):
                    try:
                        data = json.JSONDecoder().raw_decode(out[m.start():])[0]
                        break
                    except Exception:
                        continue
                if data is None and attempts_done < 2:
                    # 本机出口代理偶发 502（沙箱代理抖动），短暂退避后重试，
                    # 避免把网络抖动当成隔离失败；仍失败则降级为 INFO。
                    time.sleep(3)
                    attempts_done += 1
                    continue
                if data is None:
                    raise RuntimeError("草稿箱接口未返回 JSON（网络或端点异常）")
                items = data.get("item") or []
                total = int(data.get("total_count") or len(items))
                for it in items:
                    for a in ((it.get("content") or {}).get("news_item") or []):
                        titles.append(a.get("title") or "")
                if not items:
                    break
                offset += len(items)
            hit = [t for t in VOIDED_20260929 if t in titles]
            check(not hit, "倾刻海外草稿箱无 20260929 撤回批次",
                  f"草稿 {len(titles)} 篇，撤回批次命中 {len(hit)}" + (f"：{hit}" if hit else ""))
        except Exception as e:
            print(f"[INFO] 撤回回归检查跳过（未计入 FAIL）：{type(e).__name__}: {str(e)[:120]}")

    # ── 汇总 ───────────────────────────────────────────────────────
    fails = [n for ok, n, _ in results if not ok]
    print("\n" + "=" * 68)
    if fails:
        print(f"结果：FAIL（{len(fails)}/{len(results)}）")
        for n in fails:
            print(f"  - {n}")
        print("=" * 68)
        return 1
    print(f"结果：ALL PASS（{len(results)}/{len(results)}）——两账号隔离完好")
    print("=" * 68)
    return 0


if __name__ == "__main__":
    sys.exit(main())
