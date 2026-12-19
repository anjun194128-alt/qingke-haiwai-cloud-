# -*- coding: utf-8 -*-
"""
check_reader_relevance.py — 「读者相关性（国内落地）」硬门禁

2026-11-26 用户令（最高优先，见 AGENTS.md 第〇·零节）：
  「论文中文版的截图呢？记得写出和观看的客户的相关的风险，比如这个时候写出国内的招聘数据，
   这个时候再配个国内的 boss 直聘界面或者其他应聘的界面，更能突出与观看者相关的问题，提到阅读量。」

核心思想：写海外科技给中国读者看，落点必须是「这事跟我、跟我家孩子、跟我的饭碗有关」。
  只讲海外数据不落国内 = 行业简报 = 没有完读率 = 没有阅读量。

五条硬检查（任一不过 = BLOCK）：
  R1 国内权威来源：正文引用 >=2 个国内权威域名/机构名（官方发布/上市公司公告/平台官方报告）
  R2 国内数字落点：正文 >=1 处「国内语境词 + 数字」近邻组合（毕业生/失业率/招聘/岗位…）
  R3 国内配图：image-plan.json >=1 张国内图（URL 命中国内白名单域 + scene_kind 合规）
  R4 读者指向句：正文含「跟你/你的/你家/你所在/你的简历」类落点句 >=2 处
  R5 可执行结尾：结尾段含动作标记词（先/别再/去学/改简历/选方向/建议/记住）

用法： python .aws-article/check_reader_relevance.py <batch>
退出码 0=ALL PASS, 2=BLOCK
"""
import sys
import re
import json
from pathlib import Path

# 国内权威来源：官方发布 / 上市公司公告 / 平台官方 / 权威媒体转述官方
DOMESTIC_DOMAINS = [
    'stats.gov.cn', 'moe.gov.cn', 'mohrss.gov.cn', 'miit.gov.cn', 'pbc.gov.cn',
    'gov.cn', 'ndrc.gov.cn', 'sasac.gov.cn', 'cnnic.net.cn', 'cnnic.cn', 'cnsa.gov.cn', 'mof.gov.cn',
    'hkexnews.hk', 'cninfo.com.cn', 'sse.com.cn', 'szse.cn',
    'zhipin.com', 'liepin.com', '51job.com', 'zhaopin.com',
    'xinhuanet.com', 'news.cn', 'people.com.cn', 'cnr.cn', 'ce.cn',
    'stcn.com', 'yicai.com', 'caixin.com', 'thepaper.cn', 'jiemian.com',
]
DOMESTIC_ORG_NAMES = [
    '国家统计局', '教育部', '人力资源和社会保障部', '人社部', '工业和信息化部', '工信部',
    '中国人民银行', '央行', '国务院', '上海证券交易所', '深圳证券交易所',
    '公安部', '中央网信办', '国家互联网信息办公室', '国家反诈中心', '网信办',
    '最高人民法院', '最高人民检察院', '市场监管总局', '国家卫健委',
    'BOSS直聘', '智联招聘', '猎聘', '前程无忧', '脉脉', '国聘',
    '新华社', '人民网', '央广网', '证券时报', '第一财经', '人民日报', '经济日报', '财新',
    # 2026-12-08 精度修正：以下均为正文实际引用的国内官方发布/官方研究机构/行业权威统计主体，
    # 旧名单遗漏导致「海关总署167亿美元」「国家数据局12.5%」「中国信通院ATH 2.0」等真实国内落点被误判 BLOCK。
    '海关总署', '国家数据局', '中国信通院', '国家标准化管理委员会',
    '中国汽车流通协会', '乘联分会', '全国乘联会',
    '广东省人民政府', '广东省政务服务和数据管理局', '中国互联网络信息中心',
    # 2026-12-09 精度修正：正文实际引用的国务院组成部门/部委管理国家局，旧名单遗漏被误判 BLOCK。
    '财政部', '国家航天局',
]
# 国内锚点词：只认国内专属主体（机构名/平台名/国内独有说法），
# 「招聘/岗位/面试/简历」这类通用词不算，否则海外论文里的 7.6% 也会误判为国内落点。
R2_ANCHORS = [
    '国家统计局', '教育部', '人社部', '人力资源和社会保障部', '工信部',
    '国务院', '央行', '中国人民银行',
    '公安部', '中央网信办', '国家互联网信息办公室', '网信办', '未成年网民', '净网',
    'BOSS直聘', '智联招聘', '猎聘', '前程无忧', '国聘', '脉脉',
    '新华社', '人民网', '央广网', '证券时报', '第一财经', '人民日报', '经济日报',
    '毕业生', '青年失业率', '校招', '秋招', '春招', '应届生', '应届毕业生', '蓝领',
    '高校毕业生', '全国城镇', '专精特新',
    # 同上：正文实际出现的国内权威主体，须能与数字组成「国内主体+数字」落点
    '海关总署', '国家数据局', '中国信通院', '国家标准化管理委员会',
    '中国汽车流通协会', '乘联分会', '全国乘联会',
    '广东省人民政府', '广东省政务服务和数据管理局',
    # 2026-12-09 精度修正：国务院组成部门/部委管理国家局，与 ORG_NAMES 保持一致。
    '财政部', '国家航天局',
]
# 读者指向句
READER_POINTERS = [
    r'跟你', r'和你', r'你的', r'你家', r'你所在', r'你手上', r'你自己',
    r'你买', r'你开', r'你持有', r'我们这边', r'国内', r'咱',
]
# 可执行动作标记
ACTION_WORDS = [
    '先', '别再', '别急', '去学', '学点', '改简历', '换方向', '选方向', '建议',
    '记住', '从现在', '你可以', '你现在', '你要', '不妨', '务必', '立刻', '马上',
]
COMPLIANT_KINDS = {'official_doc', 'data_chart', 'state_ui'}


def load_plan(slug_dir: Path):
    p = slug_dir / 'image-plan.json'
    if not p.exists():
        return []
    try:
        d = json.loads(p.read_text(encoding='utf-8-sig'))
    except Exception:
        return []
    items = d if isinstance(d, list) else d.get('images', [])
    return items or []


def check_slug(slug_dir: Path):
    fails, notes = [], []
    md = slug_dir / 'article.md'
    if not md.exists():
        return ['缺少 article.md'], []
    text = md.read_text(encoding='utf-8-sig', errors='ignore')
    # 去掉图片标记行与标题，只查正文
    body = '\n'.join(l for l in text.split('\n')
                     if not l.startswith('#') and not l.lstrip().startswith('!['))
    plain = re.sub(r'\[\[/?[YO]\]\]', '', body)

    # R1 国内权威来源
    hits = set()
    for d in DOMESTIC_DOMAINS:
        if d in text:
            hits.add(d)
    for org in DOMESTIC_ORG_NAMES:
        if org in text:
            hits.add(org)
    if len(hits) < 2:
        fails.append(f'R1 国内权威来源不足：命中 {len(hits)} 个（需 >=2）{sorted(hits)}')
    else:
        notes.append(f'R1 国内来源 {len(hits)} 个：{sorted(hits)[:8]}')

    # R2 国内锚点词 + 数字 近邻（只认国内专属主体，通用词不算）
    r2 = []
    for w in R2_ANCHORS:
        for m in re.finditer(re.escape(w), plain):
            seg = plain[max(0, m.start() - 40): m.end() + 40]
            if re.search(r'\d', seg):
                r2.append((w, seg.strip().replace('\n', ' ')[:56]))
                break
    if not r2:
        fails.append('R2 未找到「国内主体 + 数字」的落点句（如 毕业生1270万 / 青年失业率17.2% / BOSS直聘月活7300万）')
    else:
        notes.append(f'R2 国内数字落点 {len(r2)} 处，例：{r2[0][1]}')

    # R3 国内配图
    plan = load_plan(slug_dir)
    dom_imgs = []
    for it in plan:
        url = (it.get('url') or it.get('proof_src') or '').lower()
        kind = (it.get('scene_kind') or '').strip()
        if any(d in url for d in DOMESTIC_DOMAINS) and kind in COMPLIANT_KINDS:
            dom_imgs.append((it.get('id'), kind, url[:60]))
    if not dom_imgs:
        fails.append('R3 缺国内图：image-plan.json 中需 >=1 张国内域名 + official_doc/data_chart/state_ui')
    else:
        notes.append(f'R3 国内图 {len(dom_imgs)} 张：{dom_imgs}')

    # R4 读者指向句
    n_ptr = sum(len(re.findall(p, plain)) for p in READER_POINTERS)
    if n_ptr < 2:
        fails.append(f'R4 读者指向句过少：{n_ptr} 处（需 >=2，如「你的简历」「你所在的城市」）')
    else:
        notes.append(f'R4 读者指向句 {n_ptr} 处')

    # R5 结尾可执行动作：取最后 3 个非空正文段
    paras = [p.strip() for p in plain.split('\n') if p.strip()]
    tail = ' '.join(paras[-3:]) if paras else ''
    if not any(w in tail for w in ACTION_WORDS):
        fails.append('R5 结尾缺可执行动作（需含「先/别再/去学/改简历/建议」等，末 3 段内）')
    else:
        notes.append('R5 结尾含可执行动作')

    return fails, notes


def main():
    if len(sys.argv) < 2:
        print('用法: check_reader_relevance.py <batch>')
        return 2
    batch = Path(sys.argv[1])
    if not batch.exists():
        print(f'[BLOCK] 批次目录不存在: {batch}')
        return 2

    slugs = sorted([d for d in batch.iterdir() if d.is_dir() and (d / 'article.md').exists()])
    if not slugs:
        print(f'[BLOCK] {batch} 下没有含 article.md 的篇目目录')
        return 2

    blocked = 0
    print(f'=== check_reader_relevance: {batch}（{len(slugs)} 篇）===')
    for d in slugs:
        fails, notes = check_slug(d)
        status = 'PASS' if not fails else 'BLOCK'
        print(f'\n[{status}] {d.name}')
        for n in notes:
            print(f'   ok  {n}')
        for f in fails:
            print(f'   !!  {f}')
        if fails:
            blocked += 1

    print('\n' + ('全部 PASS — 国内落点齐全，可继续后续门禁' if blocked == 0
                  else f'BLOCK {blocked}/{len(slugs)} 篇：补国内数据、国内图、读者指向句与可执行结尾后再跑'))
    return 0 if blocked == 0 else 2


if __name__ == '__main__':
    sys.exit(main())
