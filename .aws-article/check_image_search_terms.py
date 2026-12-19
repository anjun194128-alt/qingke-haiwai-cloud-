# -*- coding: utf-8 -*-
"""配图搜索词门禁（2026-11-18 用户令，永久）：
「每次找配图时把主题内容一起搜索，不要只搜需要的关键词，容易搜到其他领域的图片。」

核心硬约束：
1. 抓图脚本必须声明 TOPIC_ANCHORS = {slug: [主题实体英文词...]}（每篇 2-6 个）。
2. 每个 IMG 的 terms 至少一个 term 含该篇任一主题锚点（子串匹配，不区分大小写）；
   确需通用补位图的，必须显式写 "generic": "理由" 才放行。
3. 禁止 terms 存在「裸通用词」——长度<=2 token 且完全落在 GENERIC 词表
   （openai/login/keyboard/server/wafer/stock 等单/双词），这类词必然跨领域。
4. any 单令牌不得作为唯一过滤（延续 11-18 事故教训）。

用法：
  python check_image_search_terms.py <batch>            # 门禁检查，BLOCK 退出码 1
  python check_image_search_terms.py <batch> --report f.json
"""
import argparse, ast, json, re, sys
from pathlib import Path

# 裸通用词（<=2 token 时视为必然跨领域，命中最少一个即 BLOCK）
GENERIC = {
    "openai", "chatgpt", "google", "microsoft", "apple", "nvidia", "tesla", "meta",
    "login", "sign in", "signin", "log in", "password", "screen", "screenshot",
    "keyboard", "server", "server room", "data center", "datacenter", "laptop",
    "computer", "code", "source code", "chip", "wafer", "cpu", "gpu", "stock",
    "stock market", "office", "building", "office building", "document", "contract",
    "email", "inbox", "email inbox", "spreadsheet", "excel", "presentation",
    "network", "cable", "rack", "padlock", "bank", "bankbook", "passbook",
    "trader", "exchange", "trading floor", "website", "page", "app", "phone",
    "smartphone", "user", "people", "man", "woman", "portrait", "team", "event",
    "logo", "icon", "map", "flag", "seal", "poster", "badge", "book", "cover",
}

GENERIC_RE = re.compile(r"[\w\-]+")
def tokens(s):
    return GENERIC_RE.findall(s.lower())

def is_bare_generic(term):
    t = term.strip().lower()
    toks = tokens(t)
    # 只有 <=2 token 且整串落在通用词表才算裸通用（专名如 "jensen huang" 不在表里，放行）
    return len(toks) <= 2 and t in GENERIC


def extract_module_data(py_path):
    """AST 解析抓图脚本，提取 TOPIC_ANCHORS 与所有 {IMGx: {...}} 配置字典（不执行脚本）。"""
    src = py_path.read_text(encoding="utf-8", errors="ignore")
    tree = ast.parse(src)
    anchors_map = {}
    configs = {}  # slug -> {IMG: {"terms":[...], "generic":...}}
    cfg_sources = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        try:
            val = ast.literal_eval(node.value)
        except Exception:
            continue
        for name in targets:
            if name == "TOPIC_ANCHORS" and isinstance(val, dict):
                anchors_map = val
            elif isinstance(val, dict) and val:
                # 结构 A/B: Q/REDO = {slug: {IMG: {...}}} —— 值里嵌 IMG 即为按 slug 分组
                is_nested = any(
                    isinstance(v, dict) and any(re.fullmatch(r"IMG\d+", kk) for kk in v)
                    for v in val.values()
                )
                if is_nested:
                    for slug, imap in val.items():
                        if not isinstance(imap, dict):
                            continue
                        imgs = {k: v for k, v in imap.items()
                                if re.fullmatch(r"IMG\d+", k) and isinstance(v, dict) and "terms" in v}
                        if imgs:
                            cfg_sources.setdefault(slug, {}).update(imgs)
                elif all(re.fullmatch(r"IMG\d+", k) for k in val):
                    # 单篇平铺 {IMG: {...}} —— 无法从脚本内猜 slug，记 __flat__
                    cfg_sources.setdefault("__flat__", {}).update(
                        {k: v for k, v in val.items()
                         if isinstance(v, dict) and "terms" in v})
    return anchors_map, cfg_sources


def check_batch(batch):
    issues = []
    summary = {"batch": str(batch), "scripts": [], "by_slug": {}, "issues": issues}
    fetch_scripts = sorted(batch.glob("_fetch*.py"))
    summary["fetch_scripts"] = [p.name for p in fetch_scripts]
    if not fetch_scripts:
        issues.append("未找到 _fetch*.py 抓图脚本，无法核验搜索词")
        return summary

    for p in fetch_scripts:
        try:
            anchors_map, cfg_sources = extract_module_data(p)
        except SyntaxError as e:
            issues.append(f"{p.name}: 语法解析失败 {e}")
            continue
        summary["scripts"].append({"file": p.name,
                                   "declared_anchors": bool(anchors_map),
                                   "slugs": list(cfg_sources)})
        for slug, imgs in cfg_sources.items():
            key = slug
            rec = summary["by_slug"].setdefault(key, {"script": p.name, "imgs": {}, "anchors": anchors_map.get(slug, [])})
            anchors = [a.lower() for a in anchors_map.get(slug, [])]
            if not anchors:
                issues.append(f"{p.name}/{slug}: 缺 TOPIC_ANCHORS 声明 —— 搜索词无法绑定主题，必然跨领域")
            for img, info in sorted(imgs.items()):
                terms = info.get("terms", [])
                generic_reason = info.get("generic")
                problems = []
                if not terms:
                    problems.append("terms 为空")
                # 裸通用词
                bare = [t for t in terms if is_bare_generic(t)]
                if bare:
                    problems.append(f"裸通用搜索词 {bare}（必须带主题实体，如 'Rakuten Securities data breach login'）")
                # 主题锚点命中
                if anchors:
                    hit = any(any(a in t.lower() for a in anchors) for t in terms)
                    if not hit and not generic_reason:
                        problems.append(f"terms 未含主题锚点 {anchors_map[slug]}（通用补位须显式写 generic:'理由'）")
                # any 单令牌
                anyv = info.get("any", [])
                must = info.get("must", [])
                if anyv and not must and len(anyv) == 1 and is_bare_generic(anyv[0]):
                    problems.append(f"any 单令牌 {anyv} 为唯一过滤，必然跨领域")
                rec["imgs"][img] = {"terms": terms, "ok": not problems, "problems": problems,
                                    "generic": generic_reason}
                for prob in problems:
                    issues.append(f"{p.name}/{slug}/{img}: {prob}")
    summary["stats"] = {
        "scripts": len(fetch_scripts),
        "slug_configs": len(summary["by_slug"]),
        "imgs_checked": sum(len(v["imgs"]) for v in summary["by_slug"].values()),
        "issues": len(issues),
    }
    summary["pass"] = not issues
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("batch", help="批次目录")
    ap.add_argument("--report", help="JSON 报告输出路径")
    args = ap.parse_args()
    batch = Path(args.batch)
    if not batch.is_dir():
        print(f"FAIL 批次目录不存在: {batch}")
        sys.exit(2)
    r = check_batch(batch)
    if args.report:
        Path(args.report).write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"搜索词主题锚点门禁 · {batch.name}")
    print(f"  脚本 {r['stats']['scripts']} | slug配置 {r['stats']['slug_configs']} | "
          f"IMG {r['stats']['imgs_checked']} | 问题 {r['stats']['issues']}")
    if r["pass"]:
        print("ALL PASS —— 所有搜索词均带主题锚点，无裸通用词")
    else:
        print(f"BLOCK —— {len(r['issues'])} 项违规（最多显示 25 条）:")
        for x in r["issues"][:25]:
            print("  ✗", x)
    sys.exit(0 if r["pass"] else 1)


if __name__ == "__main__":
    main()
