# -*- coding: utf-8 -*-
"""
check_image_relevance.py — 配图「主体实体命中」硬门禁

2026-11-24 用户令（最高优先，升级 AGENTS.md 第〇节/第四节）：
  「配图都是配一些和文章没有直接关系的图」——写英伟达暴涨就该放英伟达股价涨幅，
  写黄仁勋回归就该放他本人回归时那张、一堆人庆贺那张；
  禁止 SEC 大楼 / 国会大厦 / 金条 / 显卡 / 围观手机 这类「行业沾边但非本事件」的泛关联补位图。

核心思想：本体 = 那一句里的主语/宾语那个具体东西或那个具体场面本身，
          不是它所属的领域、上下游、相关机构、象征物。

判据（三条同时过）：
1. image-plan.json 顶层必须声明本篇主角实体白名单 subject_terms（2-6 个）。
2. 每张图必须声明 subject_entity（图里拍的究竟是哪个实体）与 is_direct_subject（bool）。
   - subject_entity 必须命中 subject_terms 之一（子串匹配）——命中不了就是泛关联图。
   - is_direct_subject=true 的图必须 >=10/12。
3. image-map.json 图注不得出现「补位/氛围/围观/象征/呼应/场景本体」等圆场词
   （凡要靠这些词才圆得上的，说明图不是本体）。

用法： python .aws-article/check_image_relevance.py <batch>
退出码 0=ALL PASS, 2=BLOCK
"""
import sys
import json
from pathlib import Path

# 图注里一旦出现这些词，说明这张图不是「那一句说的东西本身」，而是被圆场成相关的
BAD_CAPTION_WORDS = [
    '补位', '氛围', '围观', '象征', '呼应', '相关产业', '凑数', '泛关联',
    '配套场景', '场景本体', '相关场景', '间接反映', '产业链场景',
]


def main():
    if len(sys.argv) < 2:
        print('用法: check_image_relevance.py <batch>')
        return 2
    batch = Path(sys.argv[1])
    if not batch.exists():
        print(f'BLOCK: 批次目录不存在 {batch}')
        return 2
    dirs = [p for p in sorted(batch.iterdir())
            if p.is_dir() and (p / 'image-plan.json').exists()]
    if not dirs:
        print('BLOCK: 未找到任何含 image-plan.json 的文章目录')
        return 2

    total_block = 0
    for d in dirs:
        plan = json.loads((d / 'image-plan.json').read_text(encoding='utf-8'))
        terms = plan.get('subject_terms') or []
        imgs = plan.get('images') or plan.get('plan') or {}
        mp_path = d / 'image-map.json'
        mp = json.loads(mp_path.read_text(encoding='utf-8')) if mp_path.exists() else {}

        blocks = []
        if not isinstance(terms, list) or len(terms) < 2:
            blocks.append('缺少 subject_terms（本篇主角实体白名单，2-6 个，如 黄仁勋/英伟达/复职/员工庆贺）')

        pairs = imgs.items() if isinstance(imgs, dict) else [(f'IMG{i+1}', v) for i, v in enumerate(imgs)]
        n = 0
        direct = 0
        for idx, (k, it) in enumerate(pairs, 1):
            key = k if isinstance(k, str) and k.upper().startswith('IMG') else f'IMG{idx}'
            n += 1
            if not isinstance(it, dict):
                blocks.append(f'{key}: 条目不是对象')
                continue
            ent = (it.get('subject_entity') or '').strip()
            if not ent:
                blocks.append(f'{key}: 未填 subject_entity（这张图拍的究竟是哪个实体）')
            elif isinstance(terms, list) and terms and not any(t in ent for t in terms):
                blocks.append(f'{key}: 主体「{ent}」未命中本篇主角 {terms} → 泛关联补位图，禁入正文')
            if it.get('is_direct_subject') is True:
                direct += 1
            v = mp.get(key)
            cap = v.get('caption', '') if isinstance(v, dict) else ''
            hit = [w for w in BAD_CAPTION_WORDS if w in cap]
            if hit:
                blocks.append(f'{key}: 图注含圆场词 {hit}（本体图不需要这些词）')

        if n != 12:
            blocks.append(f'配图数 {n} ≠ 12')
        if direct < 10:
            blocks.append(f'is_direct_subject=true 仅 {direct}/12（要求 ≥10，凑满 12 格不许降级补位）')

        if blocks:
            total_block += len(blocks)
            print(f'== {d.name}: BLOCK')
            for b in blocks:
                print('   [BLOCK]', b)
        else:
            print(f'== {d.name}: ALL PASS（12/12 主体命中，直接本体 {direct}/12，圆场词 0）')

    print('=' * 54)
    if total_block:
        print(f'结果：BLOCK（{total_block} 项）——泛关联配图不得入正文，须换成本体图并重填契约')
        return 2
    print('结果：ALL PASS —— 每篇配图都是那一句说的东西本身，零泛关联补位')
    return 0


if __name__ == '__main__':
    sys.exit(main())
