# -*- coding: utf-8 -*-
"""账号1「倾刻海外」云端韧性上传器（代理 draft/add + 独立 draft/get 回读，绝不群发/不调 freepublish）。"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import sys
import time
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
PUB_PATH = REPO_ROOT / "cloud" / "publish.py"
API_PATH = "/cgi-bin"
BACKOFF = [3, 5, 8, 12, 20, 30]


def load_wp():
    # 将环境变量补齐到当前目录 aws.env 兼容层（若在 GitHub Actions 中运行）
    if not (REPO_ROOT / "aws.env").exists() and os.environ.get("WECHAT_1_APPID"):
        pass
    spec = importlib.util.spec_from_file_location("wp", str(PUB_PATH))
    wp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wp)
    wp._cli_account = "1"
    wp._init_api_base()
    if os.environ.get("WECHAT_1_API_BASE"):
        wp.API_BASE = os.environ["WECHAT_1_API_BASE"].rstrip("/")
    elif wp.API_BASE == "https://api.weixin.qq.com":
        wp.API_BASE = "https://wechat.aiworkskills.cn"
    return wp


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def get_credentials(wp) -> tuple[str, str]:
    appid = os.environ.get("WECHAT_1_APPID", "").strip()
    secret = os.environ.get("WECHAT_1_APPSECRET", "").strip()
    if appid and secret:
        return appid, secret
    return wp._get_credentials("1")


def readback_verify(meta: dict, local_html: str, rb: dict) -> dict:
    news = (rb.get("news_item") or [{}])[0]
    remote_html = news.get("content") or ""
    links = re.findall(r'<a\b[^>]*href="https://mp\.weixin\.qq\.com/s[^"]*"', remote_html)
    linktype = re.findall(r'data-linktype="2"', remote_html)
    no_md_link = "](" not in remote_html
    profiles = len(re.findall(r"<mp-common-profile\b", remote_html))
    stmts = len(re.findall(r"原创声明：", remote_html))
    no_local = 'src="imgs/' not in remote_html
    no_h1 = "<h1" not in remote_html.lower()
    remote_imgs = len(re.findall(r"<img\b", remote_html, re.I))
    local_imgs = len(re.findall(r"<img\b", local_html, re.I))
    return {
        "links_14": len(links) >= 14,
        "linktype_14": len(linktype) >= 14,
        "no_md_link": no_md_link,
        "title_match": (news.get("title") or "") == meta["title"],
        "author_match": (news.get("author") or "") == meta.get("author", "倾刻海外"),
        "img_count_local": local_imgs,
        "img_count_remote": remote_imgs,
        "img_count_ok": remote_imgs >= max(1, local_imgs),
        "profile_x2": profiles >= 2,
        "stmt_one": stmts == 1,
        "no_local_src": no_local,
        "no_h1": no_h1,
        "published": False,
    }


def upload_batch(batch_dir: Path, only_slugs: set[str] | None = None) -> list[dict]:
    wp = load_wp()
    appid, secret = get_credentials(wp)
    token = wp.get_access_token(appid, secret)

    def _retry(fn, *a, **kw):
        for i in range(len(BACKOFF) + 1):
            try:
                return fn(*a, **kw)
            except Exception as e:
                if i >= len(BACKOFF):
                    raise
                time.sleep(BACKOFF[i])

    def list_drafts(offset=0, count=20):
        url = f"{wp.API_BASE}{API_PATH}/draft/batchget?access_token={token}"
        return _retry(wp._api_post_json, url, {"offset": offset, "count": count})

    def get_draft(mid: str):
        url = f"{wp.API_BASE}{API_PATH}/draft/get?access_token={token}"
        return _retry(wp._api_post_json, url, {"media_id": mid})

    def remote_same_title(title: str) -> list[str]:
        found, off = [], 0
        while True:
            resp = list_drafts(off, 20)
            items = resp.get("item", []) or []
            if not items:
                break
            for it in items:
                for art in (it.get("content", {}) or {}).get("news_item", []) or []:
                    if (art.get("title") or "") == title:
                        found.append(it.get("media_id"))
            total = resp.get("total_count", 0)
            off += 20
            if off >= total or len(items) < 20:
                break
        return found

    summary = []
    for ypath in sorted(batch_dir.glob("*/article.yaml")):
        d = ypath.parent
        slug = d.name
        if only_slugs is not None and slug not in only_slugs:
            continue
        if not (d / "article.html").exists():
            print(f"[SKIP] {slug} 缺少 article.html，跳过上传")
            continue
        meta = yaml.safe_load(ypath.read_text(encoding="utf-8"))
        local_html = (d / "article.html").read_text(encoding="utf-8")
        receipt_path = d / "draft-receipt.json"

        if receipt_path.exists():
            rc = json.loads(receipt_path.read_text(encoding="utf-8"))
            if rc.get("media_id") and rc.get("status") == "draft-readback-verified":
                print(f"[SKIP] {slug} 已有回执 {rc['media_id']}")
                summary.append({"slug": slug, "action": "skipped", "media_id": rc["media_id"]})
                continue

        same = remote_same_title(meta["title"])
        if len(same) == 1:
            mid = same[0]
            rb = get_draft(mid)
            checks = readback_verify(meta, local_html, rb)
            receipt = {"slug": slug, "media_id": mid, "status": "draft-readback-verified", "checks": checks}
            receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[TAKEOVER] {slug} -> {mid}")
            summary.append({"slug": slug, "action": "takeover", "media_id": mid, "checks": checks})
            continue
        if len(same) > 1:
            print(f"[GUARD2-STOP] {slug} 远端已有 {len(same)} 篇同题，跳过防重")
            summary.append({"slug": slug, "action": "guard2-stop", "media_id": None})
            continue

        cache_path = d / "wechat-upload-cache.json"
        cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
        content = local_html
        imgs_dir = d / "imgs"
        for ref in sorted(set(re.findall(r'src="imgs/([^"]+)"', content))):
            fp = imgs_dir / ref
            if not fp.exists():
                raise FileNotFoundError(f"{slug} 缺少正文图: {fp}")
            ck = "image:" + sha256_file(fp)
            if ck in cache and cache[ck].get("url"):
                url = cache[ck]["url"]
            else:
                url = _retry(wp.upload_content_image, token, str(fp))
                cache[ck] = {"url": url}
            content = content.replace(f'src="imgs/{ref}"', f'src="{url}"')

        cover = d / "imgs" / "cover.jpg"
        if not cover.exists():
            cover = d / "imgs" / "cover.png"
        ck_thumb = "thumb:" + sha256_file(cover)
        if ck_thumb in cache and cache[ck_thumb].get("media_id"):
            thumb_id = cache[ck_thumb]["media_id"]
        else:
            thumb = _retry(wp.upload_thumb, token, str(cover))
            thumb_id = thumb["media_id"]
            cache[ck_thumb] = {"media_id": thumb_id}
        cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")

        article_payload = {
            "title": meta["title"],
            "author": meta.get("author", "倾刻海外"),
            "digest": (meta.get("digest") or meta["title"])[:120],
            "content": content,
            "thumb_media_id": thumb_id,
            "need_open_comment": 1,
            "only_fans_can_comment": 0,
        }
        add_url = f"{wp.API_BASE}{API_PATH}/draft/add?access_token={token}"
        res = _retry(wp._api_post_json, add_url, {"articles": [article_payload]})
        mid = res.get("media_id")
        if not mid:
            raise RuntimeError(f"draft/add failed for {slug}: {res}")

        rb = get_draft(mid)
        checks = readback_verify(meta, local_html, rb)
        all_ok = all(v for k, v in checks.items() if isinstance(v, bool) and k != "published")
        receipt = {
            "slug": slug,
            "media_id": mid,
            "thumb_media_id": thumb_id,
            "status": "draft-readback-verified" if all_ok else "readback-warning",
            "published": False,
            "checks": checks,
        }
        receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[UPLOADED] {slug} -> {mid} verified={all_ok}")
        summary.append({"slug": slug, "action": "created", "media_id": mid, "checks": checks})

    (batch_dir / "draft-submission-summary.json").write_text(
        json.dumps({"account": 1, "batch": batch_dir.name, "items": summary}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return summary


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python cloud/upload_drafts.py <batch_dir> [slug1 slug2 ...]")
        raise SystemExit(2)
    only = set(sys.argv[2:]) if len(sys.argv) > 2 else None
    upload_batch(Path(sys.argv[1]), only_slugs=only)
