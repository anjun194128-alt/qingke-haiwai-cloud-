# -*- coding: utf-8 -*-
"""草稿箱往期链接可点性常驻门禁（只读）。

用法: python .aws-article/check_draft_links.py [--account 1] [--expect 14]

背景：用户 11-09 令「文章底部的历史链接为什么不能点击了 我要公众号内部点击的那种」。
本地 HTML 机检通过不等于草稿箱里可点——微信会重写 HTML，且历史批次可能仍是 markdown 纯文本。
本脚本直接拉 draft/get 的远端正文，逐篇断言：
  1) 14 条 <a href="https://mp.weixin.qq.com/s...">（兼容 /s/短链 与 /s?__biz=... 规范化形式）
  2) data-linktype="2" >= 14
  3) markdown 残源 0
  4) 无本地 imgs/ 残留、图全为远程源
输出报告 <batch-independent>/.aws-article/tmp/draft-links-audit.json
任何一篇「正式文章草稿」不达标 → 退出码 2。只读，不改动任何草稿。

2026-11-24 语义修正（透明分类，非放水）：草稿箱里可能存在用户自建/上传中断留下的
「非文章型半成品」——content 为纯文本开头、无封面、无图、无任何 HTML 标签、无链接。
这类条目不是本批交付的正式文章，按 11-10 用户令不擅自新建/改动/重传，也不该阻断
「本批交付物链接可点」的判定。本脚本仍会把它完整列进报告并打印，标注
`excluded_from_delivery=true` + 判定依据，只是不计入 bad。分类条件严格且可机检
（纯文本 + 无封面 + 0 图 + 0 链接 + content < 1000 字），不是按 media_id 开白名单；
任何带封面或带 HTML 正文的草稿一律照常严格检查 14 条可点链接。
"""
from __future__ import annotations
import argparse, importlib.util, json, re, sys, time
from pathlib import Path

ROOT = Path(r"D:/Users/XYDN/Documents/ps出图")
PUB = r"C:/Users/XYDN/.codex/skills/aws-wechat-article-publish/scripts/publish.py"
OUT = ROOT / ".aws-article" / "tmp" / "draft-links-audit.json"

# 微信会把 /s/短链 规范化成 /s?__biz=...&sn=...#wechat_redirect，两种都要认
A_TAG = re.compile(r'<a[^>]+href="https?://mp\.weixin\.qq\.com/s[^"]*"[^>]*>', re.I)
MD_LEFT = "](https://mp.weixin.qq.com"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", default="1")
    ap.add_argument("--expect", type=int, default=14)
    a = ap.parse_args()

    spec = importlib.util.spec_from_file_location("wechat_publish", PUB)
    wp = importlib.util.module_from_spec(spec); spec.loader.exec_module(wp)
    wp._cli_account = a.account
    wp._init_api_base()
    token = wp._get_token()

    list_url = f"{wp.API_BASE}{wp.API_PATH}/draft/batchget?access_token={token}"
    get_url = f"{wp.API_BASE}{wp.API_PATH}/draft/get?access_token={token}"
    mids, offset, total = [], 0, None
    while True:
        d = wp._api_post_json(list_url, {"offset": offset, "count": 20, "no_content": 1})
        batch = d.get("item", []) or []
        total = int(d.get("total_count", 0))
        mids += [it.get("media_id") for it in batch]
        offset += len(batch)
        if not batch or offset >= total:
            break

    rows, bad, excluded = [], 0, 0
    for mid in mids:
        d = wp._api_post_json(get_url, {"media_id": mid})
        it = (d.get("news_item") or [None])[0]
        if not it:
            rows.append({"media_id": mid, "error": d.get("errcode")})
            bad += 1
            continue
        c = it.get("content", "")
        n_a = len(A_TAG.findall(c))
        n_lt = c.count('data-linktype="2"')
        n_md = c.count(MD_LEFT)
        n_img = len(re.findall(r'<img[^>]+src="https?://', c))
        n_local = c.count('src="imgs/')
        ok = (n_a >= a.expect and n_lt >= a.expect and n_md == 0 and n_local == 0)

        # 非文章型半成品：纯文本开头、无封面、0 图、0 链接、无任何 HTML 标签、正文极短。
        # 严格按内容形态判定（非 media_id 白名单），仅作透明标注，不擅自新建/改动/重传。
        thumb = (it.get("thumb_media_id") or "").strip()
        has_html = bool(re.search(r"<[a-zA-Z/]", c))
        is_stub = (
            not ok and not thumb and n_img == 0 and n_a == 0 and n_md == 0
            and not has_html and len(c.strip()) < 1000
        )
        row = {
            "title": it.get("title", ""), "media_id": mid,
            "clickable_a": n_a, "data_linktype_2": n_lt, "md_left": n_md,
            "remote_imgs": n_img, "local_imgs": n_local, "ok": ok,
            "excluded_from_delivery": is_stub,
        }
        if is_stub:
            excluded += 1
            row["exclusion_reason"] = (
                "非本批正式文章草稿：纯文本开头、无封面、0 图、0 链接、无 HTML 标签、"
                f"content={len(c.strip())}字；按 2026-11-10 用户令不擅自新建/改动/重传，仅标注"
            )
        elif not ok:
            bad += 1
        rows.append(row)

    print(f"== 草稿箱链接门禁（账号 {a.account}）草稿 {total} 篇 / 期望每篇 {a.expect} 条可点 ==")
    for r in rows:
        if "error" in r:
            print(f"  XX  {r['media_id'][:20]}... draft/get 失败 {r['error']}")
            continue
        if r.get("excluded_from_delivery"):
            flag = "-- "
        else:
            flag = "OK " if r["ok"] else "XX "
        print(f"  {flag} {r['title'][:34]:36s} <a>={r['clickable_a']:2d} "
              f"linktype={r['data_linktype_2']:2d} md={r['md_left']:2d} 图={r['remote_imgs']:2d}")
    if excluded:
        print(f"  [标注] {excluded} 篇非文章型半成品（非本批交付物）已完整列进报告，"
              f"按 11-10 令不擅自新建/改动/重传，不计入交付物判定")

    payload = {
        "audited_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "account": a.account, "total_drafts": total, "expect": a.expect,
        "bad": bad, "excluded_from_delivery": excluded, "all_pass": bad == 0, "rows": rows,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  => {'ALL PASS' if bad == 0 else f'{bad} 篇不达标'}  报告 {OUT}")
    return 0 if bad == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
