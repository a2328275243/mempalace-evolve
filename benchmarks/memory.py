"""Original offline fixture for testing easy-to-confuse Chinese memory records."""

from __future__ import annotations

from pathlib import Path

from .prepare import stable_order

CATEGORIES = ("hardware", "identifier", "numeric", "decision", "temporal", "paraphrase")

# These are distractors only. All queries, positive memories and their paired
# hard negatives are written individually in memory_cases.txt.
BACKGROUND = (
    "{team}入库单据至少保存 {n} 个月，然后分批转交会计。",
    "收发室里给{team}预留了 {n} 个周转箱，外出时可免费借用。",
    "上一次盘点后，{team}决定把备用零件放进{pos}的铁柜，避免与退货混在一起。",
    "{team}的采购报销从{day}起需要同时附明细和验收照片。",
    "由于共享盘空间有限，{team}只保留最近 {n} 份值班记录的原始扫描件。",
    "打卡机 {code} 归{team}后勤组管理，临时工使用访客登记簿。",
    "{team}准备给新成员做 {n} 分钟入职介绍，先讲开放区域，再看样品。",
    "值班电话每隔 {n} 秒无人接听会转到{team}的留言信箱。",
    "{team}这次讨论决定改用无酸纸保存签名，塑料夹长期放置容易粘连。",
    "打印测试页要用{team}指定的色卡 {code} 核对色差。",
    "{team}器材间预留 {n} 厘米的壁挂空间给配电箱标牌。",
    "复查过的收据有 {n} 张未注明用途，{team}周会前需补全说明。",
    "公告栏调整到{team}{pos}，进门就能看到停水和闭馆通知。",
    "{team}维修预约单 {code} 对应的是接待处窗帘轨道脱落。",
    "{day}下午是{team}新同事的资料移交时段，只接收校对过的表格。",
    "{team}将会议纪要的标题改为日期加讨论主题，便于按时间排序。",
    "用于借用登记的扫码贴 {code} 已由{team}管理员重新贴好。",
    "{team}的库存表中有两列都叫数量，后者表示{day}前可调拨的件数。",
    "每人只领一套工具，{team}计划给外借工具安排 {n} 天归还期限。",
    "志愿讲解报名截止日从上周三延后到{day}。{team}已通知领队。",
    "因为镜面反光，{team}选择在{pos}安装磨砂玻璃隔断。",
    "{team}的备件订单 {code} 内含螺丝和防滑垫，外箱没有易碎物。",
    "为减少重复登记，{team}把到访人数与领用人数分开统计。",
    "{team}门厅的落地灯偶尔闪烁，换一套编号 {code} 的驱动后恢复正常。",
    "从{day}开始，{team}交接时要拍下器材摆放位置，门钥匙另交。",
    "上次有人将记号笔错当成可擦笔，{team}在{pos}加了用途提示。",
    "{team}每次外借最多允许 {n} 人同批登记，多余人员另建名单。",
    "采购时发现报价单 {code} 上的交通费未含税，{team}已申请重开。",
    "{team}库房需要再添置 {n} 盏小夜灯，夜间检查时不必开顶灯。",
    "维修师傅将在{day}查看{team}的搬运推车，重点是右前轮轴承。",
    "{team}计划把回访问卷压缩到 {n} 道题，保留最后的开放建议栏。",
    "校对后发现{team}文档封面的二维码版本是 {code}，应当用印刷稿替换。",
    "考虑到夏季湿度，{team}给{pos}的木质标识牌加了一层保护漆。",
    "{team}每个月集中回收 {n} 个空瓶，交给社区再利用。",
    "培训讲师的投影文件放在{team}公用盘，文件夹代号 {code}。",
    "因为旧计划中的休息时间太短，{team}将午间整理延长了 {n} 分钟。",
)
POSITIONS = ("东门内侧", "西侧通道", "南面走廊", "后场入口", "北侧墙角", "窗户旁边")
DAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def build_memory() -> dict:
    docs = []
    queries = []
    team = None
    role = 0
    groups = 0

    def add(text):
        key = "m-" + stable_order(text)[:20]
        docs.append({"id": key, "text": text})
        return key

    source = Path(__file__).with_name("memory_cases.txt")
    for raw in source.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("# "):
            if team and role != len(CATEGORIES):
                raise ValueError("Each scenario must include all categories.")
            team = line[2:].strip()
            groups += 1
            role = 0
            for i, template in enumerate(BACKGROUND):
                h = int(stable_order(f"{team}/{i}"), 16)
                add(
                    template.format(
                        team=team,
                        code=f"{chr(65 + h % 26)}{chr(65 + (h >> 8) % 26)}-{(h >> 16) % 1000:03d}",
                        day=DAYS[(h >> 32) % len(DAYS)],
                        pos=POSITIONS[(h >> 40) % len(POSITIONS)],
                        n=4 + (h >> 48) % 50,
                    )
                )
            continue
        if team is None or role >= len(CATEGORIES):
            raise ValueError("Missing scenario or too many labelled rows.")
        question, answer, negative = line.split("|")
        positive_id = add(answer)
        add(negative)
        queries.append(
            {
                "id": "q-" + stable_order(question)[:20],
                "text": question,
                "relevant": [positive_id],
                "category": CATEGORIES[role],
            }
        )
        role += 1
    if role != len(CATEGORIES):
        raise ValueError("Incomplete final scenario.")
    return {
        "corpus": sorted(docs, key=lambda d: d["id"]),
        "queries": sorted(queries, key=lambda q: q["id"]),
        "metadata": {
            "name": "MemPalace original Chinese scenario retrieval v1",
            "scenarios": groups,
            "categories": list(CATEGORIES),
            "hand_authored_rows": len(queries),
            "explicit_hard_negatives": len(queries),
            "background_records": groups * len(BACKGROUND),
        },
    }
