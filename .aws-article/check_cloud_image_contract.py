# -*- coding: utf-8 -*-
"""云端配图「段落级真相图」确定性硬门禁。

背景（2027-01-01 事故）：云端流水线把本地 AGENTS.md 的
「段落级真相图/现场图铁令」与「主体实体命中铁令」绕开，
只用「主题主角相关 + 域名分散 + 真实图数量」放行，
导致讲索尼隐私协议/合规的文章被 11 张 PS5 主机产品照填满。

本脚本是纯函数 + 显式阈值 + 自测，不依赖运行时 AI 推断：
  G1 段落级契约必须真实落盘：10 格以上 image-plan.json 至少有 8 个不同 segment；
  G2 同一产品族 object_photo 不得超过 4 张且不得超过全部格的 40%；
  G3 同一实体（剥离版本/型号后缀后）占格不得超过 50%；
  G4 形态多样性：10 格以上至少 2 种 scene_kind（禁止全篇实物照）；
  G5 禁止硬编码回填的 visual-audit.json 自证（全部 match=True / problems=[] 且 body_claim 模板化）；
  G6(S3) 泛关联氛围物件黑名单（对应段落未提及即拦截）；
  G7 视觉审计未通过/词面零重合格数 <=2（容忍去AI味改写造成的少量词面漂移）；
  G8 最终 article.html 中证据图位置与 image-plan.json 的 segment 语义对齐（完全脱钩 <=4 张，抓系统性错位）。

用法：
  python .aws-article/check_cloud_image_contract.py <article_dir|batch_dir>
  python .aws-article/check_cloud_image_contract.py --self-test
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

MIN_IMAGES_FOR_STRICT = 10
MIN_DISTINCT_SEGMENTS = 8
MAX_SAME_FAMILY_OBJECT = 4
MAX_SAME_FAMILY_OBJECT_RATIO = 0.40
MAX_SAME_ENTITY_RATIO = 0.50
MIN_DISTINCT_SCENE_KINDS = 2
MAX_UNRESOLVED_AUDIT = 2       # 视觉审计未通过/词面零重合格数上限（容忍去AI味改写造成的少量词面漂移）
MAX_DETACHED_HTML_SLOTS = 4    # 最终 HTML 中与段落契约完全脱钩的证据图上限（抓系统性错位，不误杀改写）

# 版本/配件/外观后缀，剥离后归并到同一产品族
_VARIANT_WORDS = (
    "slim", "pro", "digital", "disc", "光驱版", "数字版", "标准版", "纪念版",
    "周年", "官方", "系列", "产品", "展示", "实物", "主机", "手柄", "控制器",
    "wireless", "dualSense", "console", "bundle", "white", "black",
    "与", "和", "及", "及其", "配套", "的", "系列", "外观", "对比", "矩阵",
)


def _norm(text: str) -> str:
    return re.sub(r"[\s\-_/\\.,()（）\[\]·:：]+", "", str(text or "")).lower()


def _family_key(text: str) -> str:
    """把 PS5 Slim / PlayStation 5 Pro / PS5 光驱版等归并到同一产品族。"""
    s = _norm(text)
    s = s.replace("playstation5", "ps5").replace("playstation", "ps")
    for w in sorted(_VARIANT_WORDS, key=len, reverse=True):
        s = s.replace(_norm(w), "")
    s = re.sub(r"\d+", "", s) if s.startswith("ps") else s
    return s or _norm(text) or "unknown"


def _load_json(path: Path) -> dict | list | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None


def _bigrams(text: str) -> set[str]:
    t = re.sub(r"<[^>]+>", " ", str(text or ""))
    t = re.sub(r"\[\[/?[OY]\]\]", "", t)
    g: set[str] = set()
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", t):
        for i in range(len(seg) - 1):
            g.add(seg[i:i + 2])
    for en in re.findall(r"[a-z0-9]{2,}", t.lower()):
        g.add(en)
    return g


def _html_slot_coverages(art_dir: Path, plan_imgs: list[dict]) -> list[float]:
    """按最终 article.html 中证据图的真实位置，逐张与 image-plan.json 的 segment 做一对一语义覆盖匹配。

    图片固定插在它所证明的正文段之后，所以取每张证据图紧邻的前 1-2 个正文段合并做锚点；
    用全局贪心一对一匹配，避免受 IMG 编号顺序或短段拆分影响。
    """
    hp = art_dir / "article.html"
    if not hp.exists():
        return []
    ht = hp.read_text(encoding="utf-8", errors="ignore")
    p_re = r'<p style="margin:20px 0;[^"]*">(.*?)</p>'
    img_re = r'<img\b[^>]*data-body-image="1"[^>]*>'
    toks = re.findall(f"({p_re})|({img_re})", ht, re.S)
    seq: list[tuple[str, str]] = []
    for m in toks:
        seq.append(("P", m[0]) if m[0] else ("I", ""))
    anchors: list[set[str]] = []
    for k, (typ, _) in enumerate(seq):
        if typ != "I":
            continue
        prev_ps = [seq[j][1] for j in range(k - 1, -1, -1) if seq[j][0] == "P"][:2]
        anchors.append(_bigrams("".join(reversed(prev_ps))))
    segs = [_bigrams(str(x.get("segment") or "")) for x in plan_imgs]
    score = [
        [len(a & s) / max(1, len(s)) if s else 1.0 for s in segs]
        for a in anchors
    ]
    used: set[int] = set()
    covs: list[float] = []
    for row in score:
        cand = sorted(((row[j], j) for j in range(len(segs)) if j not in used), reverse=True)
        if cand and cand[0][0] > 0:
            covs.append(cand[0][0])
            used.add(cand[0][1])
        else:
            covs.append(0.0)
    return covs


def evaluate(art_dir: Path) -> list[str]:
    """返回违规原因列表；空列表代表 PASS。"""
    violations: list[str] = []
    plan = _load_json(art_dir / "image-plan.json")
    sources = _load_json(art_dir / "image-sources.json")
    audit = _load_json(art_dir / "visual-audit.json")

    plan_imgs = (plan or {}).get("images", []) if isinstance(plan, dict) else []
    src_imgs = (sources or {}).get("images", []) if isinstance(sources, dict) else []
    if not isinstance(plan_imgs, list):
        plan_imgs = []
    if not isinstance(src_imgs, list):
        src_imgs = []

    if src_imgs:
        n = len(src_imgs)
        kinds = Counter(str(x.get("scene_kind") or "") for x in src_imgs)
        object_picks = [x for x in src_imgs if str(x.get("scene_kind")) == "object_photo"]
        family_obj = Counter(_family_key(x.get("subject_entity") or x.get("caption") or "") for x in object_picks)
        family_all = Counter(_family_key(x.get("subject_entity") or x.get("caption") or "") for x in src_imgs)

        if n >= MIN_IMAGES_FOR_STRICT:
            if len(kinds) < MIN_DISTINCT_SCENE_KINDS:
                violations.append(
                    f"G4 形态单一：{n} 格仅 {len(kinds)} 种 scene_kind({dict(kinds)})，"
                    f"禁止全篇用同一类产品实物照凑数"
                )
            for fam, cnt in family_obj.most_common():
                if cnt > MAX_SAME_FAMILY_OBJECT or cnt / n > MAX_SAME_FAMILY_OBJECT_RATIO:
                    violations.append(
                        f"G2 同一产品族实物照重复占格：产品族「{fam}」object_photo {cnt}/{n} 格"
                        f"（上限 {MAX_SAME_FAMILY_OBJECT} 格且 ≤{int(MAX_SAME_FAMILY_OBJECT_RATIO * 100)}%）"
                    )
                    break
            for fam, cnt in family_all.most_common():
                if cnt / n > MAX_SAME_ENTITY_RATIO:
                    violations.append(
                        f"G3 单一实体占格过高：实体族「{fam}」占 {cnt}/{n} 格"
                        f"（上限 {int(MAX_SAME_ENTITY_RATIO * 100)}%）"
                    )
                    break

    if len(plan_imgs) >= MIN_IMAGES_FOR_STRICT:
        segs = {
            str(x.get("segment") or "").strip()
            for x in plan_imgs
            if str(x.get("segment") or "").strip() and "待人工核对段落" not in str(x.get("segment") or "")
        }
        if len(segs) < MIN_DISTINCT_SEGMENTS:
            violations.append(
                f"G1 段落级配图契约未真实落盘：{len(plan_imgs)} 格仅 {len(segs)} 个不同真实 segment"
                f"（要求 ≥{MIN_DISTINCT_SEGMENTS}，禁止全篇回填同一 event 或占位符）"
            )

    if isinstance(audit, dict) and isinstance(audit.get("images"), dict):
        aimgs = audit["images"]
        if aimgs and all(
            str(v.get("body_claim") or "").endswith("相关论述") and v.get("match") is True and v.get("problems") == []
            for v in aimgs.values() if isinstance(v, dict)
        ):
            violations.append("G5 视觉审计为模板化回填自证（body_claim 全为『证明…相关论述』且全 match=True）")
        unresolved = [
            str(k) for k, v in aimgs.items()
            if isinstance(v, dict) and (v.get("match") is not True or v.get("problems"))
        ]
        if len(unresolved) > MAX_UNRESOLVED_AUDIT:
            violations.append(
                f"G7 视觉审计未通过/待复核格过多：{len(unresolved)} 格（{', '.join(unresolved[:4])}），"
                f"上限 {MAX_UNRESOLVED_AUDIT} 格，禁止拿未对齐图放行"
            )
    zero_ov = [
        str(x.get("id") or f"IMG{i + 1}")
        for i, x in enumerate(plan_imgs)
        if isinstance(x, dict) and x.get("semantic_overlap") == 0
    ]
    if len(zero_ov) > MAX_UNRESOLVED_AUDIT:
        violations.append(
            f"G7 段落槽位词面零重合图过多：{len(zero_ov)} 格（{', '.join(zero_ov[:4])}），"
            f"上限 {MAX_UNRESOLVED_AUDIT} 格"
        )

    # G8 最终 HTML 配图位置必须与 image-plan.json 的 segment 对得上（防重排后图文脱钩）
    if len(plan_imgs) >= MIN_IMAGES_FOR_STRICT:
        covs = _html_slot_coverages(art_dir, plan_imgs)
        detached = sum(1 for c in covs if c < 0.05)
        if detached > MAX_DETACHED_HTML_SLOTS:
            violations.append(
                f"G8 配图与正文段落脱钩：{detached}/{len(covs)} 张证据图所在位置找不到对应 segment"
                f"（上限 {MAX_DETACHED_HTML_SLOTS} 张）"
            )

    # G6(S3) 泛关联物件黑名单：若 caption/subject_entity 落入泛关联氛围物件且对应段落未提及，直接拦截
    _s3_bad = ("官网首页", "机房网线", "写字楼外观", "空办公室", "抽象蓝光", "概念插画")
    if src_imgs:
        _plan_segs = [str(x.get("segment") or "") for x in plan_imgs]
        for _idx_s, _si in enumerate(src_imgs):
            _blob_s = f"{_si.get('subject_entity', '')} {_si.get('caption', '')}"
            _seg_s = _plan_segs[_idx_s] if _idx_s < len(_plan_segs) else ""
            for _gw in _s3_bad:
                if _gw in _blob_s and _gw not in _seg_s:
                    violations.append(f"G6(S3) 泛关联氛围图拦截：第{_idx_s + 1}格含「{_gw}」但对应段落未提及")
                    break

    return violations


def check_path(target: Path) -> int:
    dirs = [target] if (target / "image-plan.json").exists() or (target / "image-sources.json").exists() else [
        p for p in sorted(target.iterdir()) if p.is_dir()
    ]
    if not dirs:
        print(f"[CONTRACT BLOCK] {target} 下未找到可校验的文章目录")
        return 2
    blocked = 0
    for d in dirs:
        errs = evaluate(d)
        if errs:
            blocked += 1
            print(f"[CONTRACT BLOCK] {d.name}:")
            for e in errs:
                print(f"  - {e}")
        else:
            print(f"[CONTRACT PASS] {d.name}")
    return 2 if blocked else 0


def self_test() -> int:
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        # 反例：复刻 20261230-sony-playstation-ai-training 的失败形态
        bad = root / "bad_sony"
        bad.mkdir()
        bad_imgs = [
            {"scene_kind": "object_photo", "subject_entity": "PlayStation 5 Slim光驱版", "caption": "PS5 Slim光驱版主机展示"},
            {"scene_kind": "object_photo", "subject_entity": "PlayStation 5主机与DualSense", "caption": "PS5与手柄实物展示"},
            {"scene_kind": "object_photo", "subject_entity": "PS5 Slim数字版", "caption": "PS5 Slim数字版展示"},
            {"scene_kind": "object_photo", "subject_entity": "PlayStation 30周年纪念版", "caption": "PS 30周年产品展示"},
            {"scene_kind": "object_photo", "subject_entity": "PS5标准版与Slim版", "caption": "PS5外观对比"},
            {"scene_kind": "object_photo", "subject_entity": "PlayStation 5主机与DualSense控制器", "caption": "PS5产品展示"},
            {"scene_kind": "object_photo", "subject_entity": "PS5主机与无线控制器", "caption": "PS5实拍"},
            {"scene_kind": "object_photo", "subject_entity": "PS5光驱版与数字版主机", "caption": "PS5产品矩阵"},
            {"scene_kind": "object_photo", "subject_entity": "PlayStation 5 Pro", "caption": "PS5 Pro主视觉"},
            {"scene_kind": "object_photo", "subject_entity": "PlayStation 5与DualSense", "caption": "PS5产品展示"},
            {"scene_kind": "object_photo", "subject_entity": "PS5 Slim", "caption": "PS5主机展示"},
        ]
        (bad / "image-sources.json").write_text(json.dumps({"images": bad_imgs}, ensure_ascii=False), encoding="utf-8")
        (bad / "image-plan.json").write_text(
            json.dumps({"images": [{"segment": "索尼偷偷收割玩家数据训练AI"} for _ in bad_imgs]}, ensure_ascii=False),
            encoding="utf-8",
        )
        (bad / "visual-audit.json").write_text(
            json.dumps({"images": {f"IMG{i}": {"body_claim": "证明PlayStation 5相关论述", "match": True, "problems": []} for i in range(1, 12)}}, ensure_ascii=False),
            encoding="utf-8",
        )
        bad_errs = evaluate(bad)
        assert len(bad_errs) >= 3, f"反例未被充分拦截: {bad_errs}"

        # 正例：段落级多形态配图，应 PASS
        good = root / "good_case"
        good.mkdir()
        kinds = ["state_ui", "official_doc", "data_chart", "scene_photo", "object_photo"]
        entities = ["索尼隐私协议页", "GDPR条款原件", "玩家行为数据图表", "游戏内授权弹窗", "欧盟监管发布会", "PS5主机", "数据删除接口", "CCPA合规文档", "玩家社区抗议现场", "模型训练流程图", "隐私设置界面", "权威媒体现场"]
        good_imgs = [{"scene_kind": kinds[i % len(kinds)], "subject_entity": entities[i]} for i in range(12)]
        (good / "image-sources.json").write_text(json.dumps({"images": good_imgs}, ensure_ascii=False), encoding="utf-8")
        (good / "image-plan.json").write_text(
            json.dumps({"images": [{"segment": f"第{i + 1}段讲的具体事实"} for i in range(12)]}, ensure_ascii=False),
            encoding="utf-8",
        )
        (good / "visual-audit.json").write_text(
            json.dumps({"images": {f"IMG{i}": {"body_claim": f"证明第{i}段的具体事实", "match": True, "problems": []} for i in range(1, 13)}}, ensure_ascii=False),
            encoding="utf-8",
        )
        # 正例补上对齐的最终 HTML（12 段各有独立 segment + 12 张证据图），验证 G8 不误杀
        segs_good = [f"第{i + 1}段专门讨论{i + 1}号独特议题{chr(0x4e00 + i)}的具体证据" for i in range(12)]
        (good / "image-plan.json").write_text(
            json.dumps({"images": [{"segment": s} for s in segs_good]}, ensure_ascii=False), encoding="utf-8"
        )
        (good / "visual-audit.json").write_text(
            json.dumps({"images": {f"IMG{i + 1}": {"body_claim": f"证明{s}", "match": True, "problems": []} for i, s in enumerate(segs_good)}}, ensure_ascii=False),
            encoding="utf-8",
        )
        html_good = "\n".join(
            f'<p style="margin:20px 0;color:#111;">{s}</p>\n'
            f'<img class="body-image" data-body-image="1" src="imgs/final/IMG{i + 1}.jpg">'
            for i, s in enumerate(segs_good)
        )
        (good / "article.html").write_text(html_good, encoding="utf-8")
        good_errs = evaluate(good)
        assert not good_errs, f"正例被误杀: {good_errs}"

        # G7 反例：3 格语义零重合 + 审计未通过
        unres = root / "unresolved"
        unres.mkdir()
        (unres / "image-sources.json").write_text((good / "image-sources.json").read_text(encoding="utf-8"), encoding="utf-8")
        (unres / "article.html").write_text(html_good, encoding="utf-8")
        (unres / "image-plan.json").write_text(
            json.dumps({"images": [{"segment": s, "semantic_overlap": 0 if i >= 9 else 3} for i, s in enumerate(segs_good)]}, ensure_ascii=False),
            encoding="utf-8",
        )
        (unres / "visual-audit.json").write_text(
            json.dumps({"images": {
                f"IMG{i + 1}": {"body_claim": f"证明{s}", "match": i < 9, "problems": [] if i < 9 else ["零重合"]}
                for i, s in enumerate(segs_good)
            }}, ensure_ascii=False), encoding="utf-8",
        )
        assert any("G7" in e for e in evaluate(unres)), "G7 未拦截未对齐图"

        # G8 反例：最终 HTML 里图片全部贴到与 segment 完全无关的段落
        detached = root / "detached"
        detached.mkdir()
        (detached / "image-sources.json").write_text((good / "image-sources.json").read_text(encoding="utf-8"), encoding="utf-8")
        (detached / "image-plan.json").write_text((good / "image-plan.json").read_text(encoding="utf-8"), encoding="utf-8")
        (detached / "visual-audit.json").write_text((good / "visual-audit.json").read_text(encoding="utf-8"), encoding="utf-8")
        html_bad = "\n".join(
            f'<p style="margin:20px 0;color:#111;">完全另外一套无关叙述编号{chr(0x9600 + i)}与随机词句</p>\n'
            f'<img class="body-image" data-body-image="1" src="imgs/final/IMG{i + 1}.jpg">'
            for i in range(12)
        )
        (detached / "article.html").write_text(html_bad, encoding="utf-8")
        assert any("G8" in e for e in evaluate(detached)), "G8 未拦截图文脱钩"

        print("[SELF-TEST PASS] 反例(索尼11张PS5产品照)拦截 %d 项；G7/G8 反例均命中；正例(12段多形态+对齐HTML)PASS" % len(bad_errs))
        for e in bad_errs:
            print(f"  - {e}")
        return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("target", nargs="?", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.target:
        ap.error("需要 target 或 --self-test")
    return check_path(args.target)


if __name__ == "__main__":
    raise SystemExit(main())
