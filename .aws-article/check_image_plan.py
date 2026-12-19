# -*- coding: utf-8 -*-
"""
check_image_plan.py —— 配图四问契约门禁（想对 / 对得上）
用法: python check_image_plan.py <image-plan.json>

强制每张图在抓图之前，先回答四个问题：
  Q1 这篇主题是什么        -> plan.topic + plan.topic_anchors
  Q2 这段在讲什么          -> images[i].segment（该图所在段落说的事）
  Q3 读者看到这里想看什么  -> images[i].reader_want（读者此刻的疑问/想看的东西）
  Q4 这张图用什么证明      -> images[i].evidence_type + proves（证明哪一句）

并校验 evidence_type 属于「可证明」白名单；命中黑名单（商品图/新闻页截图/
文档表格截图/图库氛围图/泛科技背景）=> BLOCK，宁可写"暂无现场画面"。
"""
import json, sys, io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# 可证明的证据类型（读者一看就信）
EVIDENCE_OK = {
    "official_demo_frame": "官方演示视频/动画关键帧（产品真的做到这件事）",
    "official_screenshot": "官方页面/公告/定价页本体（不是新闻转载）",
    "real_device": "实物/现场实拍（机房、硬件、设备）",
    "ui_state": "实机界面状态本体（弹窗、报错、开关、设置页）",
    "data_chart": "官方/权威原始数据图表",
    "person_quote": "当事人原话截图（推文/邮件/帖文，须带账号名与日期）",
    "ai_illustration": "AI 生成仅限四格漫画，且图注必须声明示意",
}
# 不合格的证据类型（凑数、泛关联）
EVIDENCE_BAD = {
    "stock_photo": "图库氛围图/摆拍",
    "product_shot_unrelated": "与主题无关的硬件商品图",
    "article_screenshot": "新闻报道页/文章页截图",
    "doc_screenshot": "README/文档/表格满屏字截图",
    "generic_tech": "泛科技背景图（代码雨、电路板贴图、抽象光效）",
}

def main(path):
    plan = json.load(open(path, encoding="utf-8"))
    fails, warn = [], []
    topic = (plan.get("topic") or "").strip()
    anchors = plan.get("topic_anchors") or []
    if not topic:
        fails.append("Q1 缺失：plan.topic 为空——先写清这篇讲的是什么事")
    if len(anchors) < 2:
        fails.append("Q1 缺失：topic_anchors 至少 2 个主题实体词")

    imgs = plan.get("images") or []
    if not imgs:
        fails.append("images 为空")

    for i, img in enumerate(imgs, 1):
        iid = img.get("id") or f"#{i}"
        q2 = (img.get("segment") or "").strip()
        q3 = (img.get("reader_want") or "").strip()
        q4 = (img.get("proves") or "").strip()
        et = (img.get("evidence_type") or "").strip()
        expect = (img.get("expect") or "").strip()

        if not q2:
            fails.append(f"{iid} Q2 缺失：没写这段在讲什么（segment）")
        if not q3:
            fails.append(f"{iid} Q3 缺失：没写读者此刻想看什么（reader_want）")
        if not q4:
            fails.append(f"{iid} Q4 缺失：没写这张图证明哪一句（proves）")
        if not expect:
            fails.append(f"{iid} 缺失 expect：图里必须出现的关键内容")
        if et in EVIDENCE_BAD:
            fails.append(f"{iid} 证据类型不合格：{et}（{EVIDENCE_BAD[et]}）——换贴题本体图，或如实写「暂无现场画面」")
        elif et not in EVIDENCE_OK:
            fails.append(f"{iid} 证据类型未知/未填：'{et}'，可选 {list(EVIDENCE_OK)}")
        # 四问一致性：proves 必须能在 segment 里找到语义锚点（粗略：共享 2-gram）
        if q2 and q4:
            grams = lambda s: {s[k:k+2] for k in range(len(s)-1)}
            if not (grams(q4) & grams(q2)) and q4 not in q2:
                warn.append(f"{iid} proves 与 segment 无字面重叠，确认这张图真的是为这段服务的")

    print("=" * 56)
    print(f"主题：{topic}｜锚点：{anchors}｜图数：{len(imgs)}")
    for w in warn:
        print("  ! ", w)
    if fails:
        print(f"BLOCK（{len(fails)} 项）—— 抓图前必须逐条补齐：")
        for f in fails:
            print("  ✗", f)
        return 1
    print("ALL PASS —— 四问齐备、证据类型合规，可以进入抓图")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
