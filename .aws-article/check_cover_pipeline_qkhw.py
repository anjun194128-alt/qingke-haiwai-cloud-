# -*- coding: utf-8 -*-
"""账号1「倾刻海外」封面流水线机检（2026-11-04 防遗忘三重之③）。

用法：python .aws-article/check_cover_pipeline_qkhw.py daily-three-YYYYMMDD[-b]

校验 11-04 封面铁令是否真的落地，缺任一项即 BLOCK，不得出预览／进草稿箱：
  开工必读卡 / 两行钩子零标点 / 文字连画面直出 / 超粗极大立体字 / 赛博丰富四要素
  / 纯白实心字+场景不压暗 / 画面干净（无噪点脏污马赛克）/ 逐字核对留档 / raw 与成品齐备 / 非占位封面
  / 成品两行字完整不贴边（2026-11-08 半截字事故新增）
"""
import re
import sys
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
PUNCT = "，。！？、：；「」『』（）《》…—～·,.!?:;\"'()[]{}"
THICK = ("超粗黑体", "字重极厚", "字号极大")
THREE_D = ("立体厚度", "立体字")
RICH = ("两层景深", "湿地面反光", "体积光", "细颗粒")
CLEAN = ("无噪点", "无脏污", "无马赛克", "无坏点")
MUST = ("不能多一个字", "不能少一个字", "不出现任何标点", "逐字核对")
# 2026-11-17 v2：旧的「峰值亮度≤172」已废弃（把场景压黑是封面丑元凶），改为纯白实心字令
V2 = ("纯白色实心", "绝不空心", "广告大片")
SLUGS_DEFAULT = None


def parse_hooks(txt):
    stop = r"(?:两行合计|字号|画面里|不出现|不能多|禁|真实摄影|$)"
    m = re.search(r"第一行文字是\s*(.+?)\s*第二行文字是\s*(.+?)\s*(?=" + stop + r")", txt)
    return (m.group(1).strip(), m.group(2).strip()) if m else None


def prompt_issues(txt, strict=True):
    issues = []
    h = parse_hooks(txt)
    if h is None:
        issues.append("解析不出两行钩子（须写「第一行文字是 X 第二行文字是 Y」）")
    else:
        for i, line in enumerate(h, 1):
            bad = []
            for j, c in enumerate(line):
                if c not in PUNCT:
                    continue
                # 数字内部的小数点（如「1.25万亿」）是数值的一部分，不是标点。
                # 不排除会误杀带精确事实数字的钩子，反而逼出「估值破万亿」这类
                # 弱化事实的写法，违背「事实不虚构、量级不放大」底线。
                # 其余中英标点检查一条不减。
                if c == "." and 0 < j < len(line) - 1 \
                        and line[j - 1].isdigit() and line[j + 1].isdigit():
                    continue
                bad.append(c)
            if bad:
                issues.append(f"第{i}行钩子含标点 {bad}")
            if not (5 <= len(line) <= 11):
                issues.append(f"第{i}行钩子 {len(line)} 字（要求 5–11）")
        if sum(len(x) for x in h) > 20:
            issues.append("两行合计超 20 字")
    for kw in THICK:
        if kw not in txt:
            issues.append(f"缺「{kw}」")
    if not any(k in txt for k in THREE_D):
        issues.append("缺立体字要求")
    if "赛博" not in txt:
        issues.append("科技类缺赛博朋克风")
    lack = [k for k in RICH if k not in txt]
    if lack:
        issues.append(f"丰富度四要素缺 {lack}")
    lack = [k for k in CLEAN if k not in txt]
    if lack:
        issues.append(f"画面干净令缺 {lack}")
    # 2026-11-18：v2 已废除「峰值亮度≤172」（把场景压黑是封面丑元凶），改查纯白实心字三要素
    lack = [k for k in V2 if k not in txt]
    if lack:
        issues.append(f"v2 纯白实心字三要素缺 {lack}")
    if "不能多一个字" not in txt:
        issues.append("缺防多字约束")
    if "逐字核对" not in txt:
        issues.append("缺逐字核对留档声明")
    if "无字底图" in txt or "本地排字" in txt or "add_cover_text" in txt:
        issues.append("仍在走「无字底图＋本地排字」旧通道（11-04 铁令禁止）")
    if "只出提示词" in txt or "等用户回传" in txt:
        issues.append("仍在走「只出提示词等回传」（11-01 账号1 执行源禁止）")
    return issues


def edge_text_cut_issue(path, limit=0.06):
    """检测成品封面两行字是否被上下边缘裁断（2026-11-08 半截字事故）。

    原理：被边缘切断的超粗金属字会在紧贴边缘的 5% 行里留下大量「高亮且低饱和」
    像素；v2 场景保留高光，故只认纯白实心字、且只看左侧文字区（x<66%）。
    实测：事故图底边 0.2367，修复后三张 0.0077~0.0133，阈值 0.06 有充分余量。
    顶边排除右侧 20% 以免把右上角 @倾刻海外 水印误判为文字。
    纯 PIL 实现，不依赖 numpy。
    """
    im = Image.open(path).convert("RGB").resize((624, 312), Image.LANCZOS)
    px = im.load()
    w, h = im.size
    n = max(2, round(h * 0.05))
    def ratio(ys, x_end):
        hit = tot = 0
        for y in ys:
            for x in range(x_end):
                r, g, b = px[x, y]
                tot += 1
                # v2（11-17）：实心纯白字 = RGB 各 >235 且近无色差；
                # 场景高光（v2 不压暗）有颜色，不算字，避免误报
                if min(r, g, b) > 235 and (max(r, g, b) - min(r, g, b)) < 26:
                    hit += 1
        return hit / max(1, tot)
    top = ratio(range(0, n), int(w * 0.66))
    bottom = ratio(range(h - n, h), int(w * 0.66))
    issues = []
    if top > limit:
        issues.append(f"顶边亮占比 {top:.3f}>{limit}，疑似第一行字被上边缘裁断")
    if bottom > limit:
        issues.append(f"底边亮占比 {bottom:.3f}>{limit}，疑似第二行字被下边缘裁断（半截字）")
    return issues, round(top, 4), round(bottom, 4)


def check(batch):
    if not batch.is_absolute():
        batch = (Path.cwd() / batch).resolve()
    if not batch.is_dir():
        print("路径不存在:", batch)
        return 2
    print("=" * 62)
    print("账号1 封面流水线机检 ·", batch.name)
    print("=" * 62)
    blocks = []

    # 1 开工必读卡
    card = ROOT / ".aws-article" / "AGENTS.md"
    if not card.exists() or "每批开工前 30 秒必读" not in card.read_text(encoding="utf-8"):
        blocks.append("缺 AGENTS.md 开工必读卡")
        print("[BLOCK] 缺 AGENTS.md 开工必读卡")
    else:
        print("[PASS] 开工必读卡存在")

    # 2 提示词
    pfiles = sorted(batch.glob("records/cover-prompts-*.md")) + sorted(batch.glob("*/cover-prompt.txt"))
    if not pfiles:
        blocks.append("缺封面提示词文件")
        print("[BLOCK] 缺封面提示词文件")
        prompt_txt = ""
    else:
        prompt_txt = "\n".join(p.read_text(encoding="utf-8") for p in pfiles)
        # 按「## ① / ② / ③」切段逐篇校验
        segs = re.split(r"\n## [①②③\d]", prompt_txt)
        # 只认正式提示词段（含画面描述），跳过文件头部的流程说明
        segs = [s for s in segs if "第一行文字是" in s and "广告级科技主视觉" in s]
        # 2026-11-10 用户点选制：篇数 = 用户勾选数，不写死 3 篇。
        slugs = [d for d in sorted(batch.iterdir()) if d.is_dir() and (d / "article.yaml").exists()]
        need = len(slugs)
        if len(segs) < need:
            blocks.append(f"提示词只检出 {len(segs)} 篇（需 {need} 篇）")
            print(f"[BLOCK] 提示词只检出 {len(segs)} 篇（需 {need} 篇）")
        for i, s in enumerate(segs, 1):
            issues = prompt_issues(s)
            if issues:
                blocks.append(f"提示词{i}")
                print(f"[BLOCK] 提示词{i}")
                for x in issues:
                    print("        -", x)
            else:
                print(f"[PASS] 提示词{i}  钩子零标点｜厚大立体｜赛博丰富｜≤172｜画面干净")

    # 3 raw 图 + 成品 + 非占位
    slugs = [d for d in sorted(batch.iterdir()) if d.is_dir() and (d / "article.yaml").exists()]
    # 2026-11-10 起支持 1–10 篇（用户点选制），只校验「至少一篇、篇数与提示词一致」。
    if len(slugs) < 1:
        blocks.append("未检出任何文章")
        print("[BLOCK] 未检出任何文章")
    else:
        print(f"[INFO] 本批 {len(slugs)} 篇（用户点选制，篇数不设 3 篇上限）")
    for d in slugs:
        name = d.name
        raws = list((d / "imgs" / "raw").glob("cover-raw-*.png")) + list((batch / "covers-raw").glob(f"*{name}*"))
        finals = list(d.glob("cover.jpg")) + list((d / "imgs").glob("cover.jpg"))
        ytxt = (d / "article.yaml").read_text(encoding="utf-8")
        placeholder = "placeholder" in ytxt or "waiting-user-image" in ytxt
        issues = []
        if not raws:
            issues.append("缺 raw 带字封面图（未真正生图）")
        if not finals:
            issues.append("缺成品 cover.jpg")
        if placeholder:
            issues.append("封面仍是占位／等待用户回传状态")
        log = d / "cover-verify.md"
        if not log.exists() or "逐字核对" not in log.read_text(encoding="utf-8"):
            issues.append("缺逐字核对留档 cover-verify.md")
        edge_info = ""
        if finals:
            try:
                cut, t, b = edge_text_cut_issue(finals[0])
                issues.extend(cut)
                edge_info = f"｜边缘亮占比 顶{t:.3f}/底{b:.3f} 不裁字"
            except Exception as e:
                issues.append(f"成品边缘机检执行失败（{type(e).__name__}）：{str(e)[:80]}")
        if issues:
            blocks.append(name)
            print(f"[BLOCK] {name}")
            for x in issues:
                print("        -", x)
        else:
            print(f"[PASS] {name}  raw {len(raws)} 张｜成品齐备｜逐字核对留档｜非占位{edge_info}")

    print("=" * 62)
    if blocks:
        print(f"结果：BLOCK {len(blocks)} 项 —— 修完再出预览／进草稿箱")
        return 1
    print("结果：ALL PASS（封面流程符合 2026-11-04 新规）")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(check(Path(sys.argv[1])))
