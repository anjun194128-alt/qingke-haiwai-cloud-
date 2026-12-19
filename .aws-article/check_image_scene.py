# -*- coding: utf-8 -*-
"""配图「现场图 / 本体形态」硬门禁（2026-11-25 用户令，永久有效，账号1）

起因（2026-11-25 第二次事故）：
  用户逐格看完当天 36 张配图后质问「你自己看看这配图对吗，是你讲的文章主题的现场图吗」。
  复核结论：36 格里 33 格是网页/行情页截图，只有 3 格是照片。
  - TIDAL 篇 IMG8「Deezer 给用户开关过滤 AI 音乐」配 Deezer 首页大写标语；
  - Anthropic 篇 IMG3「估值最高」配 Claude 官网首页、IMG7「年化收入 810 亿」配定价页；
  - Dell 篇 IMG5/IMG8/IMG10「消费电子扛成本」配 Black Friday 促销卡。
  上一轮返工只换了「重复/报错/看不清」，没有换「网页截图冒充现场图」这个根本思路。

为什么旧门禁全绿却放行了这些图：
  - check_image_dup_quality.py 只管重复/碎裁/URL 占格 —— 11 张不同网页天然不重复；
  - check_image_relevance.py 是自证型 —— 自己把 is_direct_subject 打勾就过；
  - image_visual_audit.py 的 ALLOWED_ENTITY 含「官方截图 / 实机界面 / 界面」——
    首页促销页被当成「实机界面」合法放行。

本门禁五类检查（任一 BLOCK 即不得出预览、不得入箱）：
  1. scene_kind 形态必填且合法：
     允许 scene_photo / object_photo / official_doc / data_chart / state_ui / person_photo / none
     禁止 web_homepage / web_promo / web_slogan / web_nav / web_recommend / web_search /
           web_article / web_generic / article_screenshot / stock_photo / ai_generated
  2. URL 页面类型交叉校验：站点级页面（首页/促销/博客/导航/搜索/文章页）不许充当
     scene_photo / object_photo / person_photo；定价页/榜单页/产品页不许充当现场照。
  3. state_ui 必须写出具体状态词（开关/标签/弹窗/报错/停用/拒绝/拦截/过滤…），
     防止把官网首页填成 state_ui 绕过。
  4. 图注圆场词升级：「XX 本体」（平台本体/工具本体/业务本体/供给工具本体…）与
     「资料照，非事件现场」必须匹配合法 scene_kind，否则 BLOCK。
  5. reader_want 套话检测：12 格全复制同一句 = 计划阶段就没想过每格要什么 → BLOCK。
  6. 形态分布：本体类（scene/object/official_doc/data_chart/state_ui/person_photo）≥8/12。

用法：
    python .aws-article/check_image_scene.py daily-three-YYYYMMDD
    python .aws-article/check_image_scene.py <文章目录> [...]

退出码 0 = ALL PASS，1 = BLOCK，2 = 环境错误。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

# 允许的形态：必须是那一句本体的具体呈现，或本文主角自己的官方原件/数据图表
ALLOWED_KIND = {
    "scene_photo",     # 现场实拍（事件正在发生的现场）
    "object_photo",    # 主角本体的实物/产品/机房/设施照片
    "official_doc",    # 官方公告 / 财报 / 条款 / 决定书原件
    "data_chart",      # 官方数据图表（含行情 K 线/分时/榜单数字）
    "state_ui",        # 那一句描述的具体状态界面（开关/弹窗/标签/报错页）
    "person_photo",    # 主角本人真照（含在现场的真照）
    "none",            # 如实写暂无现场画面
}
# 禁止的形态：这类页面即使拍得再清楚，也不是「那一句说的东西本身」
BANNED_KIND = {
    "web_homepage", "homepage", "官网首页", "首页截图",
    "web_promo", "促销页", "web_slogan", "标语页",
    "web_nav", "导航页", "web_recommend", "推荐位",
    "web_search", "搜索页", "web_article", "文章页", "报道页",
    "web_generic", "article_screenshot", "stock_photo", "图库图",
    "ai_generated", "ai_generated_image", "AI假图",
}

# state_ui 必须出现的具体状态词；只有「官网首页/产品页」而没这些词 = 假状态界面
STATE_WORDS = (
    "开关", "切换", "标签", "弹窗", "提示", "报错", "错误", "停用", "禁用",
    "拒绝", "拦截", "过滤", "移出", "下架", "拒收", "屏蔽", "提示框", "对话框",
    "toggle", "switch", "label", "tag", "dialog", "popup", "error", "disabled",
    "blocked", "filtered", "removed", "banner",
)

# 图注里的圆场词：出现「XX 本体」为客户页/促销页贴金，或资料照声明与形态不符
ROUNDABOUT_WORDS = (
    "平台本体", "工具本体", "供给工具本体", "消费端业务本体", "业务本体",
    "产品页本体", "数据本体", "官网本体", "页面本体", "界面本体", "网站本体",
)

# 站点级页面路径特征（homepage/promo/blog/nav/search/article）——不能冒充现场/实物照
SITE_LEVEL_TOKENS = (
    "black-friday", "blackfriday", "holiday-gift", "gift-guide",
    "/blog", "/news/", "/article", "/post", "/about", "/contact",
    "/search", "?q=", "&q=", "/s?",
)
PRICE_LIST_TOKENS = ("pricing", "/price", "plans", "/charts", "top100", "top-100", "/product", "/lp/")

# 促销页判定：必须命中「路径段」或强特征词，不能用宽泛子串 "sale"
# （2026-11-27 修正：子串 "sale" 会误伤 pirg.org/.../retailers-stop-ai-toy-sales「禁售」
#   与 clickondetroit 的 retail-sales「零售销售数据」等非促销页）
PROMO_STRONG_TOKENS = ("black-friday", "blackfriday", "gift-guide", "holiday-gift")
PROMO_PATH_SEGMENTS = ("sale", "sales", "deals", "dealoffer", "offers", "promo", "promotions",
                        "clearance", "discount", "coupons", "coupon", "specials", "bargain")


def _is_promo_path(path: str) -> bool:
    """路径段级促销判定：/sale/ /deals /promo 等独立段才算促销页。"""
    segs = [s for s in (path or "").lower().split("/") if s]
    return any(s in PROMO_PATH_SEGMENTS for s in segs)


def page_type(url: str) -> str:
    """粗分类 URL，返回 homepage/promo/blog/article/search/pricing/product/other。"""
    u = (url or "").lower()
    if not u:
        return "missing"
    path = urlparse(u).path or "/"
    tail = "/".join(x for x in path.split("/") if x)
    # WordPress 单页永久链接 ?p=<数字>：路径为空但确为具体文章页，不算首页
    # （2026-11-27 修正：pirg.org/?p=28965 被误判 homepage）
    if tail in ("", "index.html", "zh-cn", "en-us", "cn", "us", "home", "index"):
        q = urlparse(u).query
        if re.search(r"(^|&)p=\d+", q):
            return "blog_or_article"
        return "homepage"
    if any(t in u for t in PROMO_STRONG_TOKENS) or _is_promo_path(path) or "/promo" in u:
        return "promo"
    if any(t in u for t in ("/blog", "/news/", "/article", "/post")):
        return "blog_or_article"
    if any(t in u for t in ("/search", "?q=", "&q=")):
        return "search"
    if any(t in u for t in ("pricing", "/price", "plans", "/charts", "top100", "top-100")):
        return "pricing_or_chart"
    if any(t in u for t in ("/product", "/lp/", "/shop", "/store")):
        return "product"
    return "other"


def load_images(d: Path) -> tuple[list[dict], dict]:
    """返回 (plan images 列表, image-map dict)。"""
    pf = d / "image-plan.json"
    plan = {}
    if pf.exists():
        try:
            plan = json.loads(pf.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"[WARN] {d.name}/image-plan.json 解析失败：{e}")
    raw = plan.get("images", plan.get("plan", []))
    if isinstance(raw, dict):
        imgs = [dict(v, id=k) for k, v in raw.items()]
    else:
        imgs = [x for x in raw if isinstance(x, dict)]
    mf = d / "image-map.json"
    mp = {}
    if mf.exists():
        try:
            mp = json.loads(mf.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"[WARN] {d.name}/image-map.json 解析失败：{e}")
    return imgs, mp


def check_article(d: Path) -> list[str]:
    fails: list[str] = []
    imgs, mp = load_images(d)
    if not imgs:
        return [f"{d.name}: 未找到 image-plan.json 的 images/plan 条目（无法判定形态）"]

    kinds: dict[str, str] = {}
    seen_wants: set[str] = set()
    for i, it in enumerate(imgs, 1):
        key = str(it.get("id") or f"IMG{i}").upper()
        if not key.startswith("IMG"):
            key = f"IMG{i}"
        kind = str(it.get("scene_kind") or "").strip().lower()
        kinds[key] = kind
        meta = mp.get(key) if isinstance(mp.get(key), dict) else {}
        cap = str(meta.get("caption") or "")
        url = str(meta.get("url") or "")
        pt = page_type(url)

        # 1. 形态必填 + 合法
        if not kind:
            fails.append(f"{d.name}/{key}: 未填 scene_kind（必须声明这张图属于哪种形态）")
            continue
        if kind in BANNED_KIND:
            fails.append(f"{d.name}/{key}: scene_kind={kind} 属禁用形态（官网首页/促销页/标语页/导航页/推荐位等不得充当现场图）")
            continue
        if kind not in ALLOWED_KIND:
            fails.append(f"{d.name}/{key}: scene_kind={kind} 不在白名单（{sorted(ALLOWED_KIND)}）")
            continue

        # 2. URL 页面类型交叉校验
        # 站点级页面（首页/促销/搜索）不是任何本体形态：现场、实物、状态界面、官方原件、数据图表都不算。
        # /news/ /article 路径下若是官方公告原件（official_doc）则放行，其余形态仍 BLOCK。
        site_level = ("homepage", "promo", "search")
        if pt in site_level and kind != "none":
            fails.append(
                f"{d.name}/{key}: 来源 URL 是 {pt}（{url[:70]}），却声明 {kind}——"
                "官网首页/促销页/搜索页不是现场、实物、状态界面或官方原件，须换本体图或如实写 none"
            )
        if pt == "blog_or_article" and kind not in ("official_doc", "none"):
            fails.append(
                f"{d.name}/{key}: 来源 URL 是文章/报道页（{url[:70]}），却声明 {kind}——"
                "报道/文章页一律不是本体（容忍度 0），只有官方发布的公告原件可标 official_doc"
            )
        if pt == "pricing_or_chart" and kind not in ("official_doc", "data_chart", "none"):
            fails.append(
                f"{d.name}/{key}: 来源 URL 是定价/榜单页（{url[:70]}），却声明 {kind}——"
                "定价页只能在那一句讲价格时作 official_doc，榜单数字作 data_chart"
            )

        # 3. state_ui 必须写出具体状态词
        if kind == "state_ui" and not any(w in (cap + " " + str(it.get("proves") or "")) for w in STATE_WORDS):
            fails.append(f"{d.name}/{key}: 声明 state_ui 但图注/proves 无具体状态词（开关/标签/弹窗/报错/停用/过滤…），疑似拿官网首页充数")

        # 4. 圆场词升级
        hit = [w for w in ROUNDABOUT_WORDS if w in cap]
        if hit:
            fails.append(f"{d.name}/{key}: 图注含圆场词 {hit}（给网页截图贴『本体』金，须换成真正的现场/官方原件）")
        if "资料照" in cap or "资料图" in cap:
            if kind not in ("object_photo", "person_photo", "official_doc", "data_chart"):
                fails.append(f"{d.name}/{key}: 图注写『资料照/资料图』但 scene_kind={kind}，主角官方原件补位声明不匹配")

        # 5. reader_want 套话
        want = " ".join(str(it.get("reader_want") or "").split())
        if want:
            seen_wants.add(want)

    if len(seen_wants) == 1:
        fails.append(f"{d.name}: 12 格 reader_want 全部同一句套话（计划阶段没为每格想过要什么现场画面）")
    elif 0 < len(seen_wants) < 6:
        fails.append(f"{d.name}: reader_want 仅 {len(seen_wants)} 种表述（<6，疑似复制粘贴，须逐格写『读者读到这句想亲眼看到什么』）")

    # 6. 形态分布（账号1铁令：每篇12张图，本体类形态>=8/12；漫画是独立组件）
    # 2026-12-08 修正：08:25 该阈值被误写为 body!=6（恰6张），与脚本自身 docstring 第30行
    # 「本体类形态≥8/12」及 AGENTS.md/任务书 12 张铁令冲突，且历史已交付批次(12-07)用
    # 该错误阈值复验也全部 BLOCK，判为脚本被改坏。恢复为 docstring 声明的 >=8。
    body = sum(1 for key, k in kinds.items() if key != "COMIC" and k in (
        "scene_photo", "object_photo", "official_doc", "data_chart", "state_ui", "person_photo"
    ))
    none_n = sum(1 for key, k in kinds.items() if key != "COMIC" and k == "none")
    if body < 8:
        fails.append(f"{d.name}: 正文证据本体类形态为 {body}/12（账号1规则要求本体类>=8/12；none={none_n}；不足须如实保留 none，不许拿官网截图凑数）")
    return fails


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    roots: list[Path] = []
    for a in argv[1:]:
        p = Path(a)
        if not p.exists():
            print(f"[ERR] 目录不存在：{p}")
            return 2
        if (p / "image-plan.json").exists():
            roots.append(p)
        else:
            roots.extend(sorted(x for x in p.iterdir()
                                if x.is_dir() and (x / "image-plan.json").exists()))
    if not roots:
        print("[ERR] 未找到含 image-plan.json 的文章目录")
        return 2

    all_fails: list[str] = []
    for d in roots:
        fs = check_article(d)
        if fs:
            print(f"\n== {d.name}: BLOCK（{len(fs)} 项）")
            for x in fs:
                print("  [BLOCK]", x)
            all_fails.extend(fs)
        else:
            print(f"\n== {d.name}: ALL PASS（形态合法、来源页面匹配、逐格 reader_want 真实）")

    print("\n" + "=" * 64)
    if all_fails:
        print(f"RESULT: BLOCK（{len(all_fails)} 项）—— 网页截图冒充现场图不得入正文")
        return 1
    print("RESULT: ALL PASS —— 每格都是那一句本体的现场/实物/官方原件形态")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
