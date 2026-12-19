# -*- coding: utf-8 -*-
"""
check_viewpoint.py — 正文「直接下判断」硬门禁

2026-11-24 用户令（永久）：
  「文章表达的不够有直接的观点，感觉你都在不咸不淡的和稀泥，你需要有直接的观点和思想」。

判据：
1. 每篇正文（去 caption 行）必须有 >=3 句明确立场判断，用
   「我的判断／我的结论／结论很简单／我的做法／我的答案／我的选择／本质就是／别被…骗了／说白了」
   这类敢下结论的标记，落到事实与数字上。
2. 骑墙/推责词命中数必须为 0：一方面…另一方面、有待观察、别急着信、
   两边都有道理、不荐股只给框架、只有跑了才知道、把判断全推给读者（你觉得/你选哪个）等。
3. 观点是判断，不是新事实——本门禁不管事实核验，真实性仍由事实核验门禁负责。

用法： python .aws-article/check_viewpoint.py <batch>
退出码 0=ALL PASS, 2=BLOCK
"""
import sys
from pathlib import Path

VIEW_MARKERS = [
    '我的判断', '我的结论', '结论很简单', '我的做法', '我的答案',
    '我的选择', '本质就是', '别被', '说白了',
    # 2026-12-18 手写原创铁令扩展：保留直接下判断要求，兼容更自然的真人手写立场句式
    '按我看', '在我看来', '真要我说', '账算到这里', '问题就在',
    '别指望', '我宁可', '说到底', '我更倾向', '坦白说',
    '直接给结论', '别当真', '这事没必要', '最该盯的是', '最实在的做法',
]

FENCE_WORDS = [
    '一方面', '另一方面', '有待观察', '别急着信', '两边都有道理',
    '不荐股', '只有跑了才知道', '长期并存', '哪边更重', '摸着走',
    '你觉得', '你选哪个', '别急着', '通常出现在', '挺说明问题',
    '大致就是', '会长期并存', '评论区说说你的立场',
]


def main():
    if len(sys.argv) < 2:
        print('用法: check_viewpoint.py <batch>')
        return 2
    batch = Path(sys.argv[1])
    if not batch.exists():
        print(f'BLOCK: 批次目录不存在 {batch}')
        return 2
    dirs = [p for p in sorted(batch.iterdir())
            if p.is_dir() and (p / 'article.md').exists()]
    if not dirs:
        print('BLOCK: 未找到任何含 article.md 的文章目录')
        return 2

    bad = 0
    for d in dirs:
        t = (d / 'article.md').read_text(encoding='utf-8')
        body = '\n'.join(l for l in t.split('\n')
                         if not l.strip().startswith('<p class="caption">'))
        n = sum(body.count(w) for w in VIEW_MARKERS)
        hit = [w for w in FENCE_WORDS if w in body]
        issues = []
        if n < 3:
            issues.append(f'明确立场判断仅 {n} 句（要求 ≥3；用「我的判断/结论很简单/我的做法/说白了」落到事实上）')
        if hit:
            issues.append(f'骑墙或把判断推给读者的词 {hit}（要求 0）')
        if issues:
            bad += len(issues)
            print(f'== {d.name}: BLOCK')
            for x in issues:
                print('   [BLOCK]', x)
        else:
            print(f'== {d.name}: ALL PASS（立场判断 {n} 句，骑墙词 0）')

    print('=' * 54)
    if bad:
        print(f'结果：BLOCK（{bad} 项）——不许不咸不淡地和稀泥，改到敢下判断再入箱')
        return 2
    print('结果：ALL PASS —— 每篇都有直接观点和思想，零和稀泥')
    return 0


if __name__ == '__main__':
    sys.exit(main())
