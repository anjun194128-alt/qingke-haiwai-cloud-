# -*- coding: utf-8 -*-
"""账号1「倾刻海外」云端 HTML 组装器（锁定 2026-12-13 标准版式：17px/2.0/左对齐/零左右内边距/无emoji）。"""
from __future__ import annotations

import html
import json
import re
import shutil
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
ASSETS = REPO_ROOT / ".aws-article" / "assets"

P_STYLE = "margin:20px 0;color:#111;font-size:17px;line-height:2.0;text-align:left;letter-spacing:0;"
H2_STYLE = "font-size:19px;line-height:1.5;text-align:left;margin:32px 0 12px;font-weight:900;color:#111;letter-spacing:0;"
CAP_STYLE = "text-align:center;color:#777;font-size:13px;line-height:1.4;margin:0 0 14px;letter-spacing:0;"
IMG_STYLE = "max-width:100%;height:auto;display:block;margin:14px auto 0;"
FOLLOW_STYLE = "display:block;margin:10px 0 24px;padding:0 0 18px;border-bottom:1px solid #e8e8e8;text-align:center;"
CONTAINER_STYLE = (
    "padding:0;color:#111;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',"
    "'Noto Sans CJK SC','Microsoft YaHei',sans-serif;font-size:17px;line-height:2.0;letter-spacing:0;"
)
SMALL_STYLE = "margin:14px 0;color:#777;font-size:13px;line-height:1.8;text-align:left;letter-spacing:0;"
COMIC_CAPTION = "四格剧情漫画，AI 生成示意，非事件现场"

MP_PROFILE = (
    '<mp-common-profile class="js_uneditable custom_select_card mp_profile_iframe" '
    'data-pluginname="mpprofile" data-nickname="倾刻海外" data-alias="gh_a0a489ed7572" '
    'data-from="0" data-headimg="https://wx.qlogo.cn/mmopen/0Wmiay0CkMyr68S3DibKiaiaZRhr8nJEmpJvKqfDiafOLR4kXo4lsPDq1d6ZDTTB4sRg7YKbHHynWcxYUaSoxBh1mHWgb6GicIaqT8QwKx7cjxRxvFLEu2Jj9FMzIgLfhWVQ57/0" '
    'data-signature="每日拆解硅谷、欧美AI/创投/硬科技新信号｜关注海外大厂、独角兽、AI工具与商业模式｜回复【工具】领海外AI工具与创业资料包" '
    'data-id="MzY4MjI2MDQ3Mg==" data-is_biz_ban="0" data-service_type="1" '
    'data-verify_status="0"></mp-common-profile>'
)


def inline(text: str) -> str:
    # 先把成对的 [[Y]]...[[/Y]] 与 [[O]]...[[/O]]（容忍轻微空格或大小写）转成行内 span
    text = html.escape(text, quote=False)
    text = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
        lambda m: '<a href="' + html.escape(html.unescape(m[2]), quote=True)
        + '" target="_blank" data-linktype="2" style="color:#576b95;text-decoration:none;">'
        + m[1] + "</a>",
        text,
    )
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(
        r"\[\[\s*[Yy]\s*\]\](.*?)\[\[\s*/\s*[Yy]\s*\]\]",
        r'<span style="background:#ffea00;color:#111;padding:1px 3px;border-radius:2px;">\1</span>',
        text,
    )
    text = re.sub(
        r"\[\[\s*[Oo]\s*\]\](.*?)\[\[\s*/\s*[Oo]\s*\]\]",
        r'<span style="color:#ff5a1f;font-weight:700;">\1</span>',
        text,
    )
    # 自动清理模型偶发输出的未闭合残余模板标记（如 [[O]] 缺闭标签或多余 [[/Y]]），避免炸掉整批组装
    text = re.sub(r"\[\[\s*/?\s*(?:[OYoy]|IMG\d+|COMIC)\s*\]?\]?", "", text)
    text = re.sub(r"\[\[([^\[\]]{1,40})\]\]", r"\1", text)
    text = text.replace("[[", "").replace("]]", "")
    return text


def image_block(src: str, caption: str, evidence: bool = True) -> str:
    attribute = ' class="body-image" data-body-image="1"' if evidence else ' class="body-image"'
    return (
        f'<img{attribute} src="{html.escape(src, quote=True)}" '
        f'alt="{html.escape(caption, quote=True)}" style="{IMG_STYLE}">'
        f'<p data-evidence-caption="1" style="{CAP_STYLE}">{inline(caption)}</p>'
    )


def render_body(markdown: str, mapping: dict) -> str:
    # 先还原模型偶发吐出的双转义字面量 \n，避免 "## 标题" 被塞进 <p> 段落中渲染
    markdown = markdown.replace("\\r\\n", "\n").replace("\\n", "\n")
    # 若 LLM 把 [[IMGn]] 或 [[COMIC]] 写在了段落中间，先拆成独立行
    normalized_md = re.sub(r"\s*(\[\[(?:IMG\d+|COMIC)\]\])\s*", r"\n\1\n", markdown)
    result = []
    for raw in normalized_md.splitlines():
        line = raw.strip()
        if not line or line.startswith("# ") or line.startswith('<p class="caption">'):
            continue
        match = re.fullmatch(r"\[\[(IMG\d+)\]\]", line) or re.fullmatch(r"!\[(IMG\d+)\]\(imgs/IMG\d+\.jpg\)", line)
        if match:
            key = match[1]
            row = mapping.get(key)
            if not row:
                continue  # 若某槽位无真实合格图，宁可不插空图也绝不塞假图
            caption = row.get("caption") or f"{key} 对应事件本体图"
            src = row.get("file") or row.get("path") or f"imgs/final/{key}.jpg"
            result.append(image_block(str(src).replace("\\", "/"), caption))
        elif line in ("[[COMIC]]", "![COMIC](imgs/px-01.jpg)"):
            result.append(image_block("imgs/final/px-01.jpg", COMIC_CAPTION, evidence=False))
        elif line.startswith("## "):
            result.append(f'<h2 style="{H2_STYLE}">{inline(line[3:])}</h2>')
        else:
            result.append(f'<p style="{P_STYLE}">{inline(line)}</p>')
    # 方法论 §八：组装后 DOM P/I 序列硬校验（拦截连续 >=3 图文末堆图及前 50% 无图）
    dom_seq = []
    for seg in result:
        if seg.startswith("<img"):
            dom_seq.append("I")
        elif seg.startswith("<p "):
            dom_seq.append("P")
    seq_s = "".join(dom_seq)
    if "III" in seq_s:
        raise ValueError("DOM 序列检测到文末堆图或连续 >=3 张图 (III)")
    p_cnt = seq_s.count("P")
    if "I" in seq_s and p_cnt >= 6:
        first_i_p = seq_s[:seq_s.index("I")].count("P")
        if first_i_p > int(p_cnt * 0.50):
            raise ValueError(f"正文前 50% 无配图（首图位于第 {first_i_p}/{p_cnt} 段后）")
        # 校验四分位均匀度（仅统计正文实拍证据图，排除文末四格漫画，避免漫画掩盖尾部空档）
        ev_positions, p_seen = [], 0
        for seg in result:
            if seg.startswith("<p "):
                p_seen += 1
            elif seg.startswith('<img class="body-image" data-body-image="1"'):
                ev_positions.append(p_seen)
        if len(ev_positions) >= 8 and p_cnt >= 24:
            q_c = [0, 0, 0, 0]
            for pp in ev_positions:
                q_c[min(3, int((pp / max(1, p_cnt)) * 4))] += 1
            if q_c[3] == 0 or (max(q_c) - min(q_c) >= 4):
                raise ValueError(f"配图分布不均（四等分={q_c}，禁止前密后空）")
    body = "\n".join(result)
    if "[[" in body:
        raise ValueError("正文存在未转换的模板标记")
    return body


def past_links(offset: int) -> str:
    rows = json.loads((ASSETS / "past-articles-links.json").read_text(encoding="utf-8"))
    rows = [r for r in rows if r.get("url", "").startswith("https://mp.weixin.qq.com/s")]
    if len({r["url"] for r in rows}) < 14:
        raise ValueError("已存往期内部链接不足 14 个")
    offset %= len(rows)
    ordered = rows[offset:] + rows[:offset]
    links = []
    seen = set()
    for r in ordered:
        if r["url"] not in seen:
            seen.add(r["url"])
            links.append(r)
        if len(links) == 14:
            break
    out = [
        '<section data-pastLinks="1" style="margin:28px 0 0;padding:16px 0 0;border-top:1px solid #ebebeb;">',
        '<p style="margin:0 0 12px;color:#111;font-size:15px;line-height:1.8;">往期文章</p>',
    ]
    for r in links:
        out.append(
            '<p style="margin:0 0 8px;font-size:14px;line-height:1.8;">'
            f'<a href="{html.escape(r["url"], quote=True)}" target="_blank" data-linktype="2" '
            f'style="color:#576b95;text-decoration:none;">{html.escape(r["title"])}</a></p>'
        )
    out.append("</section>")
    return "\n".join(out)


def assemble_article(article_dir: Path, offset: int = 0) -> None:
    imgs_dir = article_dir / "imgs"
    imgs_dir.mkdir(parents=True, exist_ok=True)
    for asset_name in ("follow-qrcode-card.gif", "like-original-muted.gif"):
        src = ASSETS / asset_name
        if src.exists():
            shutil.copy2(src, imgs_dir / asset_name)

    meta = yaml.safe_load((article_dir / "article.yaml").read_text(encoding="utf-8"))
    md = (article_dir / "article.md").read_text(encoding="utf-8")
    imap_path = article_dir / "image-map.json"
    mapping = json.loads(imap_path.read_text(encoding="utf-8")) if imap_path.exists() else {}

    body = render_body(md, mapping)
    links_html = past_links(offset)

    orig_stmt = (
        '<p style="margin:24px 0 14px;padding:12px 14px;background:#f7f7f7;border-radius:6px;'
        'color:#666;font-size:13px;line-height:1.8;text-align:left;letter-spacing:0;">'
        '原创声明：本文由「倾刻海外」原创撰写，90%以上是基于自己原创的观点与梳理，'
        '个人观点，仅供参考，未经授权请勿转载。</p>'
    )
    footer_qr = (
        f'<section style="{FOLLOW_STYLE}">'
        f'<img src="imgs/follow-qrcode-card.gif" alt="关注倾刻海外" style="max-width:100%;height:auto;display:block;margin:0 auto 10px;">'
        f'<img src="imgs/like-original-muted.gif" alt="点赞支持" style="max-width:100%;height:auto;display:block;margin:0 auto;">'
        '</section>'
    )

    full_html = "\n".join([
        f'<section data-qingke-article="1" style="{CONTAINER_STYLE}">',
        MP_PROFILE,
        body,
        orig_stmt,
        MP_PROFILE,
        footer_qr,
        links_html,
        "</section>",
    ])

    (article_dir / "article.html").write_text(full_html, encoding="utf-8")
    preview = (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        f"<title>{html.escape(meta.get('title', article_dir.name))}</title>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'></head>"
        "<body style='max-width:677px;margin:20px auto;padding:0 16px;background:#fff;'>"
        f"{full_html}</body></html>"
    )
    (article_dir / "article-preview.html").write_text(preview, encoding="utf-8")


def assemble_batch(batch_dir: Path) -> int:
    dirs = sorted(p.parent for p in batch_dir.glob("*/article.yaml"))
    for idx, d in enumerate(dirs):
        assemble_article(d, offset=idx * 5)
        print(f"[ASSEMBLE] OK {d.name}")
    return len(dirs)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python cloud/assemble.py <batch_dir>")
        raise SystemExit(2)
    n = assemble_batch(Path(sys.argv[1]))
    print(f"[ASSEMBLE] 完成 {n} 篇")
