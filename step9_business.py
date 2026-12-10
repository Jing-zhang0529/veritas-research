# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 第 9 格 A 面：企业 AI 机会评估器
           （从"个人研究工具" → "能交给业务方"）
=========================================================

【这一格为什么存在（先讲人话）】

 前八格做出来的 Veritas，是**您自己用的**：
   您丢一句话进去 → 它查 → 出一份带引用的报告。

 但业务方（一个部门总监、一个企业老板）拿到这份报告会怎样？
   看不懂、不会看、也不信。
   他要的根本不是"一份事实报告"，他要的是**三个答案**：

     ① 我这公司，到底哪些活儿能让 AI 干？
     ② 干完能省多少？（要数字，不能是"提升效率"这种空话）
     ③ 先干哪个？（他不敢一上来就挑最难的）

 所以这一格把 Veritas 的输出，从【讲"是什么"】改成【讲"该做什么"】。

【代码一共干五件事】

 ① 拿一套"行业流程骨架"（某个行业都由哪些环节组成）
 ② 给每个环节打四个分：重复度 / 数据可得性 / 容错空间 / 落地案例
 ③ 算出适配度（百分制）+ 风险等级
 ④ 估算能省多少钱（**标"估算"，并把算法摊开给人看**）
 ⑤ 排成"值不值 × 敢不敢"四象限 → 出一份业务方看得懂的报告

【★ 本格最重要的一条价值观】

 容错空间越低的环节，AI 越只能当"副驾"，不能当"替身"。
   核保错了 → 要么赔穿要么被投诉        → AI 只能做初筛，人必须逐条看
   续期提醒错了 → 顶多打扰客户一次      → AI 可以自己干掉八成

 这条直接写进了算钱公式（见 AUTO_SHARE_BY_TOLERATE）。
 **不去区分这个，就会算出"AI 能替你省 90% 人力"这种鬼话** ——
 市面上那些 AI 咨询 PPT 就是这么骗人的，我们不能这么干。

【★ 本格的第二条价值观：数字必须能摊开】

 所有"能省多少"都标 [估算]，并在报告末尾把公式和假设全写出来。
 因为业务方第一个问题一定是"你这数哪来的"。
 **答不上来的数字，跟编的没区别** —— 这跟前八格"每句话带出处"是同一条信条。

【这一格不联网、不花钱、秒开】
 打分和算账全靠程序（不靠模型拍脑袋）。
 下一格（第 9 格 B 面）才会接模型去查"这个环节业内到底有没有落地案例"，
 把 evidence 这一项从"行业共识初值"换成"检索到的实证"。

【怎么跑】
 双击 step9.cmd
 想换行业：python step9_business.py 电商客服中心
"""

import os
import sys
import json

# ==========================================================
# 可调的旋钮（改这几个数就能换成另一家公司的账）
# ==========================================================

HOURLY_COST = 100.0     # 综合作业成本（元/小时，含社保公积金）。改这个就改了整张表的钱
SCALE = 1.0             # 公司规模倍数：0.2=小公司 / 1.0=中型 / 5.0=大型
HOURS_PER_MONTH = 174   # 一个人一个月干多少小时（21.75 天 × 8 小时），用来把"省的钱"折成"省几个人"

# 适配度门槛：低于这个分，说明"技术还没那么成熟"
# ★ 有了这条，再赚钱的环节也不会被推进"先做"这一档。
#   —— 技术上行不通的事，给再多钱也不能先上。这是真咨询里的常识。
FIT_GATE = 70.0

# 容错空间 → AI 能独立吃掉多大比例
#   5 = 错了也无所谓（续期提醒）   1 = 错了要出大事（核保、理赔、定价）
# ★ 这张表是本格的灵魂：它决定了"AI 是替身还是副驾"
AUTO_SHARE_BY_TOLERATE = {
    5: 0.80,   # AI 可以自己干掉八成，人只看例外
    4: 0.60,   # AI 干大头，人抽查
    3: 0.40,   # AI 当副驾，人过一遍
    2: 0.25,   # AI 只做初筛/打草稿，人逐条看
    1: 0.10,   # AI 只能帮忙找材料，结论必须人出
}

# 适配度只看【技术可行性】三个维度（加起来 = 1.0）
#
# ★★ 这里踩过一个真坑，记下来 ★★
#   第一版把「容错空间」也放进了适配度，结果理赔、核保这些
#   【技术成熟但风险高】的环节，被打成"技术不成熟"，分类全乱了。
#   病根：容错空间这一个维度被【适配度】和【风险等级】同时用了一遍，
#         一个特征算两次，两个指标就都不准了。
#   修法：适配度 = 能不能做出来（重复度 / 数据 / 案例）
#         风险   = 做了会不会出事（由容错空间单独决定）
#         容错对"能省多少钱"的影响，走 AUTO_SHARE_BY_TOLERATE 那条路。
WEIGHTS = {
    "repeat":   0.45,   # 重复度：AI 最擅长天天一样的活
    "data":     0.35,   # 数据可得性：材料不在电脑里，就是无米之炊
    "evidence": 0.20,   # 落地案例：有人干成过，说明这条路走得通
}


# ==========================================================
# 行业流程骨架  ★★ 这就是您以后卖钱的"模式库" ★★
#
#     换一个行业 = 往这个字典里加一段。
#     程序一行都不用改。 —— 这才是"能反复卖"的东西，
#     而不是给一家公司做一份一次性报告。
#
# 每个环节要填的字段：
#   id / name  环节编号与名字
#   what       这步在干什么（业务方一看就懂的人话）
#   pain       现在为什么痛
#   repeat     重复度     1-5（5 = 天天一模一样）
#   data       数据可得性 1-5（5 = 材料全在电脑里、格式规整）
#   tolerate   容错空间   1-5（5 = 错了也无所谓，1 = 错了要出大事）
#   evidence   落地案例   1-5（5 = 业内已经烂大街，1 = 几乎没人干成）
#                        ★ 本格填的是"行业共识初值"，下一格用检索去查实证替换
#   sensitive  数据敏感度 高/中/低（涉及个人信息、健康、财务 → 高）
#   minutes    人工做一次多少分钟
#   per_month  中型公司口径下，一个月做多少次
# ==========================================================

INDUSTRY_TEMPLATES = {

    "人寿保险": [
        {
            "id": "L1", "name": "新单核保",
            "what": "客户投保后，判断要不要承保、要不要加费或除外责任",
            "pain": "人工读体检报告、财务告知、既往病史，一单 20-40 分钟，件多时排队",
            "repeat": 5, "data": 4, "tolerate": 2, "evidence": 4,
            "sensitive": "高", "minutes": 30, "per_month": 3000,
        },
        {
            "id": "L2", "name": "理赔审核",
            "what": "客户出险报案后，判断赔不赔、赔多少",
            "pain": "收单、验票、核对条款、算赔付额，一单 30-60 分钟；票据形态杂，OCR 有误差",
            "repeat": 4, "data": 3, "tolerate": 1, "evidence": 4,
            "sensitive": "高", "minutes": 45, "per_month": 1500,
        },
        {
            "id": "L3", "name": "客服与保全咨询",
            "what": "客户问「我的保单怎么回事」「怎么改受益人」「什么时候交钱」",
            "pain": "坐席翻条款、查系统，其中七八成是重复问题；高峰期排不上",
            "repeat": 5, "data": 5, "tolerate": 4, "evidence": 5,
            "sensitive": "中", "minutes": 8, "per_month": 40000,
        },
        {
            "id": "L4", "name": "条款与合规文档检索",
            "what": "员工/坐席要找「某条条款怎么写的」「监管规定怎么说的」",
            "pain": "几千份文档散在各处，翻半天，新人根本找不到",
            "repeat": 5, "data": 5, "tolerate": 4, "evidence": 5,
            "sensitive": "中", "minutes": 20, "per_month": 2000,
        },
        {
            "id": "L5", "name": "反欺诈筛查",
            "what": "从投保/理赔件里挑出可疑的骗保",
            "pain": "规则引擎误报多，人工复核量大；真漏掉一件就是实打实的钱",
            "repeat": 4, "data": 4, "tolerate": 3, "evidence": 3,
            "sensitive": "高", "minutes": 25, "per_month": 800,
        },
        {
            "id": "L6", "name": "代理人培训与话术支持",
            "what": "新人学产品、学合规话术；前线要实时话术提示",
            "pain": "产品多、更新快，培训跟不上；话术不合规就是销售误导",
            "repeat": 5, "data": 4, "tolerate": 3, "evidence": 4,
            "sensitive": "中", "minutes": 15, "per_month": 1200,
        },
        {
            "id": "L7", "name": "续期提醒与流失预警",
            "what": "提醒客户交续期保费，提前预警要退保的客户",
            "pain": "人工外呼量大、命中率低；等客户真退了再挽回就晚了",
            "repeat": 5, "data": 5, "tolerate": 5, "evidence": 4,
            "sensitive": "中", "minutes": 6, "per_month": 20000,
        },
        {
            "id": "L8", "name": "投诉与纠纷处理",
            "what": "处理客户投诉、监管转办件",
            "pain": "每件都不一样，要查历史、写答复、走流程；答复错就是监管处罚 + 舆情",
            "repeat": 3, "data": 3, "tolerate": 1, "evidence": 3,
            "sensitive": "高", "minutes": 60, "per_month": 400,
        },
        {
            "id": "L9", "name": "精算与产品定价",
            "what": "算费率、做利润测试、写产品报备材料",
            "pain": "模型复杂、周期长，一个新产品走完流程要好几个月",
            "repeat": 2, "data": 4, "tolerate": 1, "evidence": 2,
            "sensitive": "高", "minutes": 480, "per_month": 20,
        },
    ],

    # ↓↓↓ 换行业有多容易？加下面这一段就行，程序一行都不用改。
    #     这就是"模式库"的意义 —— 第二家客户的成本，接近零。
    "电商客服中心": [
        {
            "id": "E1", "name": "售前咨询",
            "what": "客户下单前问尺码、材质、发货时间、能不能便宜点",
            "pain": "重复问题占八成，大促期间坐席根本接不过来",
            "repeat": 5, "data": 5, "tolerate": 5, "evidence": 5,
            "sensitive": "低", "minutes": 4, "per_month": 60000,
        },
        {
            "id": "E2", "name": "售后退换货",
            "what": "处理退货、换货、退款申请",
            "pain": "要查订单、查物流、判责任，跨系统来回切",
            "repeat": 4, "data": 4, "tolerate": 4, "evidence": 4,
            "sensitive": "中", "minutes": 12, "per_month": 15000,
        },
        {
            "id": "E3", "name": "差评与舆情处理",
            "what": "处理差评、平台投诉、社交媒体抱怨",
            "pain": "每件情况不同，回复不当会放大成舆情事件",
            "repeat": 3, "data": 3, "tolerate": 3, "evidence": 3,
            "sensitive": "中", "minutes": 20, "per_month": 3000,
        },
        {
            "id": "E4", "name": "商品信息维护",
            "what": "上新、改价、写详情页、同步各平台",
            "pain": "SKU 多、平台多，人工搬运，出错就是资损",
            "repeat": 5, "data": 5, "tolerate": 3, "evidence": 4,
            "sensitive": "低", "minutes": 10, "per_month": 8000,
        },
    ],
}


# ==========================================================
# 打分 / 算账 / 排序
# ==========================================================

def fit_score(step):
    """
    适配度（百分制）= 重复度、数据可得性、落地案例 三项加权平均 × 20

    为什么权重这么分？
      重复度最高（0.45）—— AI 本质上是个"见过一万次的活儿能照做"的东西，
                           每次都不一样的事它帮不上忙。
      数据次之（0.35）—— 材料不在电脑里，第一步就卡死。
      案例最低（0.20）—— 有人干成过只是"这条路走得通"的旁证，不是保证。

    ★ 注意这里【没有】容错空间 —— 它归风险等级管，不重复计入。
      两个指标用同一个维度，会两边都失真（上面那段注释写了这个坑）。
    """
    raw = sum(step[k] * w for k, w in WEIGHTS.items())
    return round(raw / 5.0 * 100, 1)


def auto_share(step):
    """AI 能独立吃掉多大比例 —— 由容错空间决定（见顶部那张表的说明）"""
    return AUTO_SHARE_BY_TOLERATE[step["tolerate"]]


def risk_level(step):
    """风险等级 1-5（5 最高）。容错越低，风险越高。"""
    return 6 - step["tolerate"]


def estimate(step):
    """
    算这个环节一年能省多少。★ 全是估算，报告里必须标出来。

    年省小时 = 单次分钟 / 60 × 月次数 × 12 × 规模倍数 × AI 能吃的比例
    年省钱   = 年省小时 × 小时成本
    折合人力 = 年省小时 / (人月小时 × 12)
    """
    hours = (step["minutes"] / 60.0) * step["per_month"] * 12 * SCALE * auto_share(step)
    money = hours * HOURLY_COST
    heads = hours / (HOURS_PER_MONTH * 12)
    return {
        "hours": round(hours, 1),
        "money": round(money, 0),
        "heads": round(heads, 2),
    }


def quadrant(step, money, median_money):
    """
    分类：业务方一眼就懂的分档法。
      先看技术成不成熟（适配度门槛）  ← 这道闸门最优先
      再看值不值（年省钱 vs 中位数）
      最后看敢不敢（风险等级 ≥ 4 算高风险）

    ★ 为什么把适配度放在最前面？
      试错成本是有限的。技术还不成熟的环节，就算算出来很赚钱，
      一上来就啃它大概率砸招牌 —— 真做咨询的都懂：第一个项目必须成功。
    """
    if fit_score(step) < FIT_GATE:
        return "技术还不成熟，先观望", 5
    high_value = money >= median_money
    high_risk = risk_level(step) >= 4
    if high_value and not high_risk:
        return "★ 先做这个", 1
    if high_value and high_risk:
        return "做，但人必须盯着", 2
    if not high_value and not high_risk:
        return "顺手做", 3
    return "先别碰", 4


def build_assessment(industry):
    """把一套行业骨架，变成一张排好序的评估表"""
    steps = INDUSTRY_TEMPLATES[industry]

    rows = []
    for s in steps:
        est = estimate(s)
        rows.append({
            "id": s["id"],
            "name": s["name"],
            "what": s["what"],
            "pain": s["pain"],
            "sensitive": s["sensitive"],
            "score": fit_score(s),
            "risk": risk_level(s),
            "share": auto_share(s),
            **est,
            "_raw": s,
        })

    med = sorted(r["money"] for r in rows)[len(rows) // 2]
    for r in rows:
        label, order = quadrant(r["_raw"], r["money"], med)
        r["quadrant"] = label
        r["qorder"] = order

    # ★ 档位内按【适配度】降序，不是按钱降序。
    #   原因：试点要挑最容易成功的，不是挑收益最大的。
    #   第一个项目砸了，后面就没有第二个项目了。
    rows.sort(key=lambda r: (r["qorder"], -r["score"]))
    return rows


# ==========================================================
# 出报告（业务方看得懂的人话，不是技术黑话）
# ==========================================================

def render_md(industry, rows):
    total_money = sum(r["money"] for r in rows)
    total_hours = sum(r["hours"] for r in rows)
    total_heads = sum(r["heads"] for r in rows)
    first = rows[0]

    L = []
    L.append("# 企业 AI 机会评估 · %s" % industry)
    L.append("")
    L.append("> 本报告由「求真 Veritas」自动生成。所有收益数字均为 **估算**，")
    L.append("> 计算方法与假设在文末全部公开，请自行核对后再做决策。")
    L.append("")

    # ---- 一、一句话结论（业务方只看这一段也够）----
    # ★ 给【两个候选】而不是替他拍板：最容易成功的 / 收益最大的
    #   顾问的本分是把权衡摆出来 —— 这跟 Veritas「不确定就转人工」是同一条信条。
    first = rows[0]
    biggest = max(rows, key=lambda r: r["money"])

    L.append("## 一、先说结论")
    L.append("")
    L.append("### 候选 A（本人推荐）：最容易成功的 —— `%s`" % first["name"])
    L.append("")
    L.append("- 适配度 **%.0f 分**（%d 个环节里最高一档）、风险 **%d 级**（低）、AI 可独立承担 %d%%"
             % (first["score"], len(rows), first["risk"], int(first["share"] * 100)))
    L.append("- 估算一年省 **%.1f 万元**、约 **%.1f 个人力**。"
             % (first["money"] / 10000.0, first["heads"]))
    L.append("- 推荐理由：**试点要挑最容易成功的，不是挑收益最大的。**")
    L.append("  第一个项目砸了，后面就没有第二个项目了。")
    L.append("")
    if biggest["id"] != first["id"]:
        L.append("### 候选 B：收益最大的 —— `%s`" % biggest["name"])
        L.append("")
        L.append("- 估算一年省 **%.1f 万元**（是候选 A 的 %.1f 倍）"
                 % (biggest["money"] / 10000.0,
                    biggest["money"] / max(first["money"], 1.0)))
        if biggest["qorder"] == 1:
            L.append("- 它也落在【%s】档 —— 两者都值得做，区别只是："
                     % biggest["quadrant"])
            L.append("  **A 更容易成功**（适配度 %.0f），**B 收益更大**（年省 %.1f 万）。"
                     % (first["score"], biggest["money"] / 10000.0))
        else:
            L.append("- 但它排在【%s】这一档，原因是：适配度 %.0f 分 / 风险 %d 级。"
                     % (biggest["quadrant"], biggest["score"], biggest["risk"]))
        if biggest["risk"] >= 4:
            L.append("- ⚠ 风险 %d 级意味着**出错后果严重**，AI 只能当副驾（能吃 %d%%），"
                     % (biggest["risk"], int(biggest["share"] * 100)))
            L.append("  不适合做第一个试点，但值得排进第二批。")
        L.append("- **选 A 还是 B，是业务决策，不是技术决策** —— 本报告不替您拍板。")
        L.append("")
    L.append("全部 %d 个环节若都落地，估算一年合计省 **%.0f 万元**（约 %.1f 个人力）。"
             % (len(rows), total_money / 10000.0, total_heads))
    L.append("")
    L.append("> ⚠ **这个合计数建立在「月业务量」的假设上，误差最大就在这一项。**")
    L.append("> 请务必让业务部门把真实的月次数填进去再对外引用这个数字。")
    L.append("")

    # ---- 二、优先级表 ----
    L.append("## 二、优先级清单")
    L.append("")
    L.append("| 优先级 | 环节 | 适配度 | 风险 | AI 能吃 | 年省(万元) | 折合人力 | 数据敏感度 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(rows, 1):
        L.append("| %d · %s | %s | %.0f | %d | %d%% | %.1f | %.2f | %s |"
                 % (i, r["quadrant"], r["name"], r["score"], r["risk"],
                    int(r["share"] * 100), r["money"] / 10000.0, r["heads"], r["sensitive"]))
    L.append("")
    L.append("> 「AI 能吃」= 考虑到这个环节出错的后果，AI 最多能独立承担多大比例。")
    L.append("> 容错越低比例越低 —— **不去区分这个，就会算出「AI 替你省 90% 人力」这种鬼话。**")
    L.append("")

    # ---- 三、逐个环节讲清楚 ----
    L.append("## 三、每个环节在干什么、为什么这么排")
    L.append("")
    for r in rows:
        L.append("### %s · %s　【%s】" % (r["id"], r["name"], r["quadrant"]))
        L.append("")
        L.append("- **这步在干什么**：%s" % r["what"])
        L.append("- **现在为什么痛**：%s" % r["pain"])
        L.append("- **适配度 %.0f 分**（技术可行性）：重复度 %d、数据可得性 %d、落地案例 %d"
                 % (r["score"], r["_raw"]["repeat"], r["_raw"]["data"], r["_raw"]["evidence"]))
        L.append("- **风险 %d 级**（出错后果）：容错空间 %d 分 → AI 只能独立承担 %d%%"
                 % (r["risk"], r["_raw"]["tolerate"], int(r["share"] * 100)))
        L.append("- **估算收益**：年省 %.0f 小时 ≈ **%.1f 万元**（约 %.2f 个人力）"
                 % (r["hours"], r["money"] / 10000.0, r["heads"]))
        if r["_raw"]["sensitive"] == "高":
            L.append("- ⚠ **数据敏感度高**：涉及个人信息 / 健康 / 财务，"
                     "落地前必须过合规评估（数据脱敏、访问审计、模型部署位置）。")
        L.append("")

    # ---- 四、把算法摊开 ----
    L.append("## 四、这些数字是怎么算出来的（请核对）")
    L.append("")
    L.append("**适配度**（百分制，只看技术可行性）= 重复度×%.2f + 数据可得性×%.2f + 落地案例×%.2f，再 ×20"
             % (WEIGHTS["repeat"], WEIGHTS["data"], WEIGHTS["evidence"]))
    L.append("")
    L.append("**风险等级** = 6 − 容错空间（容错 1 分 → 风险 5 级）")
    L.append("")
    L.append("> 容错空间**不计入**适配度 —— 同一个维度被两个指标同时用，两边都会失真。")
    L.append("")
    L.append("**年省小时** = 单次分钟 ÷ 60 × 月次数 × 12 × 规模倍数 × AI 能吃的比例")
    L.append("")
    L.append("**年省钱** = 年省小时 × 小时成本")
    L.append("")
    L.append("本次使用的假设：")
    L.append("")
    L.append("| 假设 | 取值 | 说明 |")
    L.append("|---|---|---|")
    L.append("| 小时成本 | %.0f 元 | 综合作业成本（含社保公积金），**请按贵司实际改** |" % HOURLY_COST)
    L.append("| 规模倍数 | %.1f | 中型公司口径。**小公司填 0.2，大型填 5.0** |" % SCALE)
    L.append("| 月次数 | 见各节 | 中型公司口径的月业务量，**这是最大的误差来源** |")
    L.append("| 人月小时 | %d | 21.75 天 × 8 小时，用来把钱折成人力 |" % HOURS_PER_MONTH)
    L.append("")
    L.append("### ⚠ 这三个数必须说清楚，否则就是忽悠")
    L.append("")
    L.append("1. **月次数是估的**，真实业务量请让业务部门填。改这一个数，整张表的钱等比变。")
    L.append("2. **省下的小时 ≠ 省下的人**。真实收益取决于能不能减编、还是只是让大家没那么累。")
    L.append("3. **落地案例这一项（evidence）本格填的是行业共识初值**，"
             "不是检索到的实证。下一格会接模型去查真实案例并替换它。")
    L.append("")

    # ---- 五、下一步 ----
    L.append("## 五、下一步建议")
    L.append("")
    L.append("1. 先挑【★ 先做这个】里年省钱最多的那一个，做 **4–6 周小试点**，")
    L.append("   试点前就把「现在做一次要多久、一个月多少件」测出来 —— **没有基线就没法证明有效**。")
    L.append("2. 高风险环节（核保 / 理赔 / 定价 / 投诉）**不要追求自动化率**，")
    L.append("   先做「AI 打草稿 + 人拍板」，把人从找材料里解放出来，这已经是实打实的收益。")
    L.append("3. 数据敏感度高的，先过合规：**数据出不出内网、日志留不留、错了谁负责**。")
    L.append("   这三件事没定清楚就上线，是 2026 年企业 AI 落地最常见的翻车方式。")
    L.append("")

    return "\n".join(L)


# ==========================================================
# 自测：不报错 ≠ 有效，必须证明它会动手
# ==========================================================

def selftest():
    print("\n" + "=" * 62)
    print("  自测：先证明这套打分和算账不是在乱来")
    print("=" * 62)

    ok = 0
    total = 0

    def check(name, got, want):
        nonlocal ok, total
        total += 1
        if abs(got - want) < 0.01:
            ok += 1
            print("  ✓ %-42s 得到 %.2f" % (name, got))
        else:
            print("  ✗ %-42s 得到 %.2f，期望 %.2f" % (name, got, want))

    # 1) 打分器：全 5 分应得 100，全 1 分应得 20
    perfect = {"repeat": 5, "data": 5, "tolerate": 5, "evidence": 5}
    worst = {"repeat": 1, "data": 1, "tolerate": 1, "evidence": 1}
    check("打分器·最理想的环节", fit_score(perfect), 100.0)
    check("打分器·最不适合的环节", fit_score(worst), 20.0)

    # 2) AI 能吃的比例：容错必须压住自动化率（本格灵魂）
    check("容错 1 分（核保）AI 只能吃", auto_share({"tolerate": 1}), 0.10)
    check("容错 5 分（续期提醒）AI 能吃", auto_share({"tolerate": 5}), 0.80)

    # 3) 算账的算术：人工 60 分钟 / 月 100 次 / 能吃一半 → 一年省 600 小时
    probe = {"minutes": 60, "per_month": 100, "tolerate": 3}  # 3 → 0.40
    check("估算·年省小时（60分×100次/月×0.4）", estimate(probe)["hours"], 480.0)

    # 4) 分档：造几条极端数据，验证它分得对（每条都要四个维度齐全，不然打分器会炸）
    med = 100000.0
    # 技术成熟 + 收益高 + 风险低 → 第 1 档「先做这个」
    best = {"repeat": 5, "data": 5, "tolerate": 5, "evidence": 5}
    check("分档·高适配高收益低风险 → 第 1 档",
          quadrant(best, 999999, med)[1], 1)
    # 技术成熟 + 收益低 + 风险高 → 第 4 档「先别碰」
    risky_small = {"repeat": 5, "data": 5, "tolerate": 1, "evidence": 5}
    check("分档·低收益高风险 → 第 4 档",
          quadrant(risky_small, 1, med)[1], 4)
    # ★ 最关键的一条：技术不成熟，给再多钱也不能进"先做"（适配度 46 分 < 门槛 70）
    low_fit_huge_money = {"repeat": 2, "data": 3, "tolerate": 5, "evidence": 2}
    check("分档·适配度不足但收益极高 → 应被拦在第 5 档",
          quadrant(low_fit_huge_money, 99999999, med)[1], 5)

    print("-" * 62)
    print("  自测结果：%d/%d 通过" % (ok, total))
    if ok != total:
        print("  ⚠ 有项目没过 —— 后面所有数字都不可信，先修这里。")
    print("=" * 62)
    return ok == total


# ==========================================================
# 主流程
# ==========================================================

def main():
    industry = "人寿保险"
    if len(sys.argv) > 1 and sys.argv[1] in INDUSTRY_TEMPLATES:
        industry = sys.argv[1]
    elif len(sys.argv) > 1:
        print("没有「%s」这套行业骨架。" % sys.argv[1])
        print("现在有：%s" % " / ".join(INDUSTRY_TEMPLATES.keys()))
        print("想加新行业？在 step9_business.py 的 INDUSTRY_TEMPLATES 里加一段就行，程序不用改。")
        return

    if not selftest():
        return

    print("\n" + "=" * 62)
    print("  企业 AI 机会评估 · %s" % industry)
    print("=" * 62)

    rows = build_assessment(industry)

    print("\n%-8s %-16s %6s %5s %7s %12s %8s" %
          ("优先级", "环节", "适配度", "风险", "AI能吃", "年省(万元)", "人力"))
    print("-" * 70)
    for i, r in enumerate(rows, 1):
        print("%-8s %-16s %6.0f %5d %6d%% %12.1f %8.2f" %
              ("%d·%s" % (i, r["quadrant"][:4]), r["name"], r["score"], r["risk"],
               int(r["share"] * 100), r["money"] / 10000.0, r["heads"]))

    total_money = sum(r["money"] for r in rows)
    print("-" * 70)
    print("  合计（%d 个环节全落地）：年省 %.0f 万元 / 约 %.1f 个人力"
          % (len(rows), total_money / 10000.0, sum(r["heads"] for r in rows)))

    first = rows[0]
    biggest = max(rows, key=lambda r: r["money"])

    print("\n★ 候选 A（推荐·最容易成功）：%s" % first["name"])
    print("  适配度 %.0f 分 / 风险 %d 级 / AI 可独立承担 %d%% → 估算年省 %.1f 万元"
          % (first["score"], first["risk"], int(first["share"] * 100),
             first["money"] / 10000.0))
    print("  理由：试点要挑最容易成功的。第一个项目砸了，后面就没有第二个。")

    if biggest["id"] != first["id"]:
        print("\n○ 候选 B（收益最大）：%s → 估算年省 %.1f 万元（A 的 %.1f 倍）"
              % (biggest["name"], biggest["money"] / 10000.0,
                 biggest["money"] / max(first["money"], 1.0)))
        if biggest["qorder"] == 1:
            print("  它也落在【%s】档：A 更容易成功，B 收益更大 —— 两者都值得做。"
                  % biggest["quadrant"])
        else:
            print("  但它落在【%s】：适配度 %.0f 分 / 风险 %d 级。"
                  % (biggest["quadrant"], biggest["score"], biggest["risk"]))
        print("  选 A 还是 B 是业务决策，不是技术决策 —— 程序不替您拍板。")

    print("\n⚠ 重要提醒：上面所有钱，都乘了一个「每月做多少次」的假设。")
    print("  这是整套估算里误差最大的一项 —— 换成贵司真实业务量，数字会等比变。")

    out = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "assessment_%s.md" % industry)
    with open(out, "w", encoding="utf-8") as f:
        f.write(render_md(industry, rows))
    print("\n报告已写到：%s" % out)
    print("（这份是能直接发给业务方看的 —— 数字怎么算的，报告里全摊开了）")


if __name__ == "__main__":
    main()
