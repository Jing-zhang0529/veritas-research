# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 第 9 格（主线）：LangGraph 重构（状态化）
=========================================================

【这一格在干嘛（先讲大白话）】

 前八格是本人手写的：一个 main() 从头走到尾，中间用变量传来传去。
 能跑，但它是"一次性"的 ——
   跑一半崩了？从头再来。
   想看"刚才跑到哪一步"？只能翻屏幕上的 print。
   想在第 3 步和第 4 步中间插一步？得改主流程。

 这一格把它改造成**状态机**（LangGraph 的 StateGraph）。

【状态机是个啥？用病历本打比方】

 去医院看病，护士给你一本病历本：
   挂号 → 本子上记"已挂号"
   看医生 → 记"已开检查单"
   拍片 → 记"片子已出"
   回诊 → 记"已确诊、开药"

 **每一步都往同一个本子上写。** 好处是什么？
   - 医生中途下班了，换个医生接手，**翻开本子就知道该干嘛** —— 不用从头问你一遍
   - 你想知道"现在到哪了"，**看本子就行** —— 不用追着每个人问
   - 想加一个"缴费"环节？**在流程上加一站就行**，不用把医院推倒重建

 状态机就是这个本子。**LangGraph 就是帮你管这个本子 + 画流程图的东西。**

【★ 本格的杀手锏：条件边（回头重写）】

 第 6 格有个逻辑：报告校验不合格 → 打回重写一次。
 手写的时候是这么写的：

     if 有问题:
        报告 = 再写一次()      ← 硬写在主流程里

 状态机里，这个逻辑变成**画一条线**：
     verify --有问题--> write（回去重写）
     verify --没问题--> finish（出稿）

 ★ 区别在哪？
   手写的"if"塞在主流程里，流程一长就理不清；
   状态机的"回头"是一根**看得见的线**，几步之间怎么跳，一眼看明白。
   而且**重写几次、什么条件回头**，全写在那条线上，改起来只改一处。

【🟡 顺带补课：TypedDict 是啥】

 下面会看到这么个东西：

     class VState(TypedDict):
         question: str
         blocks: list

 看着像"类"，其实它就是**给字典写的一份说明书**：
 规定这个字典有哪些键、每个键大概放什么类型的值。
 **它还是个普通字典**，照旧用 state['question'] 取值，没有 self、没有方法。
 之所以要写这份说明书，是让 LangGraph（和你）一眼知道"本子上记了哪些栏"。

【代码一共干五件事】

 ① 定义"本子"长什么样（VState）
 ② 写四个节点：切证据 / 写报告 / 校验 / 出稿
 ③ 把节点用线连成一张图（含那条"回头重写"的条件边）
 ④ 跑图，每一步打印"本子上多了什么"——**这就是企业级要的"可追溯"**
 ⑤ 出 report_graph.md，并跟手写版（第 6 格的 report.md）对一遍

【★ 跟"企业级"的关系（这是您要的）】

 状态化 = 崩了能续、跑过能查、中间能插手。
 这三件事做不到，就永远只是个脚本，不是能放进生产的东西。
 第 10 格会在这个基础上加"真·断点续跑"（本子存盘，机器重启也能接着跑）。

【怎么跑】
 双击 step9.cmd                     ← 正常跑（调真模型写报告）
 python step9_langgraph.py --sabotage   ← 演示模式：故意塞一句没出处的话，
                                          让您亲眼看到"校验喊了 → 图回头重写"
"""

import os
import sys
import json
import time

from typing_extensions import TypedDict
from langgraph.graph import StateGraph, END

import step4_plan as P
import step6_cite as C

BASE = os.path.dirname(os.path.abspath(__file__))
MATERIALS = os.path.join(BASE, 'materials.json')
OUT_MD = os.path.join(BASE, 'report_graph.md')

MAX_REWRITE = 2          # 最多打回重写几次（防止死循环 —— 生产上必须有这个上限）

SABOTAGE = '--sabotage' in sys.argv   # 演示开关：故意往报告里塞一句没出处的话


# ==========================================================
# ① 本子长什么样
# ==========================================================

class VState(TypedDict):
    """这就是那本"病历本"。每个节点只往里写自己负责的那一栏。"""
    question: str      # 要研究的问题
    materials: list    # 材料（第 5 格抓回来的网页正文）
    blocks: list       # 切好的证据块（S1、S2…）
    evidence: str      # 拼好给模型看的证据文本
    report: str        # 模型写的报告
    vres: dict         # 校验结果（问题清单）
    rewrite: int       # 已经打回重写了几次
    log: list          # 每一步干了啥 —— ★ 企业级要的"可追溯"就靠它
    tokens: dict       # 花了多少 token


# ==========================================================
# ② 四个节点
# ==========================================================

def n_evidence(state):
    """节点 1：把材料切成带编号的证据块"""
    blocks, evidence = C.build_evidence(state['materials'])
    if not blocks:
        raise RuntimeError('材料太短，切不出证据块 —— 先跑 step5 多抓点材料')

    msg = '切出 %d 块证据（S1–S%d），合计 %d 字' % (
        len(blocks), len(blocks), sum(len(b['text']) for b in blocks))
    print('   [证据] 本子新增：blocks(%d) / evidence(%d字)'
          % (len(blocks), len(evidence)))
    return {
        'blocks': blocks,
        'evidence': evidence,
        'log': state['log'] + ['证据：' + msg],
    }


def n_write(state):
    """节点 2：让模型写报告。如果是被打回的，把问题清单一起交给它。"""
    rewrite = state['rewrite']

    # ★★★ 这里踩过一个致命坑，务必记住 ★★★
    # 第一版写的是：if rewrite > 0: note = ...
    # 看着没毛病，其实是个"先有鸡还是先有蛋"的死锁：
    #   rewrite 只在【被打回】之后才 +1，而"是不是被打回"又靠 rewrite 判断 → 永远是 0
    #   → 条件边判定"还没重写过" → 一直打回 → 死循环（实测跑了上千次）
    # 正确做法：用【本子上有没有校验结果】判断是不是被打回来的 —— 首次进来 vres 是空的。
    note = None
    if state.get('vres'):
        note = C.problems_text(state['vres'], len(state['blocks']))
        print('   [写] 第 %d 次重写，带上上次的问题清单（%d 字）'
              % (rewrite + 1, len(note or '')))
    else:
        print('   [写] 首次写报告')

    report, dur, usage = C.ask_model(state['question'], state['evidence'], note)
    if report is None:
        raise RuntimeError('模型没返回内容（没 key？网络挂了？）—— 先双击 check_llm.cmd 验一下')

    print('   [写] 本子新增：report(%d字)  耗时 %.1f 秒' % (len(report), dur))

    tk = dict(state.get('tokens') or {'in': 0, 'out': 0})
    if usage:
        tk['in'] += usage.get('in', 0)
        tk['out'] += usage.get('out', 0)

    # ★ 带上问题清单的这次才算"重写"。不 +1 的话路由会一直打回，死循环。
    new_rewrite = (rewrite + 1) if note else rewrite

    # 日志里的序号从 log 自己数，别用 rewrite（那个只在被打回时才动）
    seq = sum(1 for x in state['log'] if x.startswith('写报告')) + 1

    return {
        'report': report,
        'rewrite': new_rewrite,
        'tokens': tk,
        'log': state['log'] + ['写报告：第 %d 次，%d 字，%.1f 秒' % (seq, len(report), dur)],
    }


def n_verify(state):
    """节点 3：三层校验 —— 查模型有没有撒谎"""
    report = state['report']

    # ★ 演示模式：第一次校验前，故意塞一句没有出处的话。
    #   目的：不用等模型真犯错，也能确认"校验会喊、图会回头"。
    if SABOTAGE and state['rewrite'] == 0:
        report = report + '\n\n（演示）这家公司明年营收肯定翻三倍，前景一片大好。'
        print('   [校验] ⚠ 演示开关：已故意塞入一句没有出处的话')

    res = C.verify(report, state['blocks'])
    res = dict(res)
    res['cited'] = sorted(res.get('cited') or [])   # set 换成 list，方便存盘（第 10 格要用）

    bad = len(res['bad_ids']) + len(res['naked'])
    print('   [校验] 引用 %d 处 / 编造 %d / 裸结论 %d / 张冠李戴 %d'
          % (res['total_cites'], len(res['bad_ids']), len(res['naked']), len(res['weak'])))

    # 被塞过假货的话，把改过的报告写回本子，让重写基于它
    out = {'vres': res, 'log': state['log'] + ['校验：发现 %d 处硬伤' % bad]}
    if SABOTAGE and state['rewrite'] == 0:
        out['report'] = report
    return out


def n_finish(state):
    """节点 4：出稿"""
    md = C.render_md(state['report'], state['blocks'], state['question'])
    with open(OUT_MD, 'w', encoding='utf-8') as f:
        f.write(md)
    print('   [出稿] 已写 %s（%d 字）' % (OUT_MD, len(md)))
    return {'log': state['log'] + ['出稿：%s' % os.path.basename(OUT_MD)]}


# ==========================================================
# ③ 连线：哪一步之后去哪 ★ 那条"回头"的线就在下面
# ==========================================================

def route_after_verify(state):
    """校验完了去哪？—— 这就是状态机比 if 强的地方：跳转规则单独一个函数，一眼看清。"""
    res = state['vres']
    hard = len(res['bad_ids']) + len(res['naked'])    # 编造 + 裸结论 = 硬伤

    # ★ 第二道保险：重写次数不只信 rewrite 字段，也从 log 里数一遍，取大的那个。
    #   万一 rewrite 哪天又出问题（上面那个坑），log 兜底仍能拦住死循环。
    writes = sum(1 for x in state['log'] if x.startswith('写报告'))
    done = max(state.get('rewrite') or 0, writes - 1)

    if hard > 0 and done < MAX_REWRITE:
        print('   [路由] 有 %d 处硬伤，且重写 %d/%d 次 → 打回【写】'
              % (hard, done, MAX_REWRITE))
        return 'write'      # ★ 回头
    if hard > 0:
        print('   [路由] 重写次数用完了（%d 次），带伤出稿但会在报告里标出来' % MAX_REWRITE)
    else:
        print('   [路由] 没问题 → 出稿')
    return 'finish'


def build_graph():
    g = StateGraph(VState)

    g.add_node('evidence', n_evidence)
    g.add_node('write', n_write)
    g.add_node('verify', n_verify)
    g.add_node('finish', n_finish)

    g.set_entry_point('evidence')

    g.add_edge('evidence', 'write')
    g.add_edge('write', 'verify')

    # ★★ 本格最重要的一行：条件边。校验不过 → 回去重写；过了 → 出稿。
    g.add_conditional_edges('verify', route_after_verify,
                            {'write': 'write', 'finish': 'finish'})

    g.add_edge('finish', END)
    return g.compile()


# ==========================================================
# 自测：不报错 ≠ 有效
# ==========================================================

def selftest(final_state, sabotaged):
    print('\n' + '=' * 62)
    print('  自测')
    print('=' * 62)
    ok = 0
    total = 0

    def check(name, cond, extra=''):
        nonlocal ok, total
        total += 1
        if cond:
            ok += 1
            print('  ✓ %s %s' % (name, extra))
        else:
            print('  ✗ %s %s' % (name, extra))

    # 1) 本子每一栏都填上了 —— 少一栏就说明有节点没干活
    for k in ('question', 'materials', 'blocks', 'evidence', 'report', 'vres', 'log'):
        check('本子已填：%s' % k, bool(final_state.get(k)))

    # 2) 校验器仍然抓得到假货（跟第 6 格一个道理：不报错 ≠ 有效）
    blocks = final_state['blocks']
    fake = final_state['report'] + '\n\n这条结论没有任何出处，看校验器抓不抓得到。'
    check('校验器仍能抓到裸结论', bool(C.verify(fake, blocks)['naked']))

    # 3) 条件边真的回头过（只在演示模式下断言）
    if sabotaged:
        check('条件边生效：图确实回头重写了', final_state['rewrite'] > 0,
              '（重写 %d 次）' % final_state['rewrite'])

    print('-' * 62)
    print('  自测结果：%d/%d 通过' % (ok, total))
    print('=' * 62)
    return ok == total


# ==========================================================
# 主流程
# ==========================================================

def main():
    print('=' * 66)
    print(' 第 9 格（主线）：LangGraph 重构 —— 把手写循环改成状态机')
    print('=' * 66)

    if not os.path.exists(MATERIALS):
        print('\n ✗ 没找到 materials.json —— 先双击 step5.cmd 抓一轮材料')
        return
    with open(MATERIALS, 'r', encoding='utf-8') as f:
        data = json.load(f)
    materials = data.get('materials') or []
    if not materials:
        print(' ✗ materials.json 里没有材料')
        return

    if not P.find_key():
        print('\n ✗ 没找到大模型 key —— 这一格要调模型。双击 setup_key.cmd 配一下')
        return

    if SABOTAGE:
        print('\n ⚠ 演示模式：会故意往报告里塞一句没出处的话，')
        print('   用来验证"校验会喊 → 图会回头重写"。')

    print('\n 问题：%s' % data['question'])
    print(' 材料：%d 篇\n' % len(materials))
    print(' --- 开始跑图（每步会打印"本子上多了什么"）---')

    # 本子的初始状态：只有问题、材料、空日志
    init = {
        'question': data['question'],
        'materials': materials,
        'blocks': [],
        'evidence': '',
        'report': '',
        'vres': {},
        'rewrite': 0,
        'log': [],
        'tokens': {'in': 0, 'out': 0},
    }

    graph = build_graph()

    # ★ 跑图。注意：节点返回的 dict 会被 LangGraph 合并回本子，
    #   所以每个节点只写自己那一栏就够了 —— 这就是"状态化"的核心。
    t0 = time.time()
    # ★ 第三道保险：给图设一个"最多走多少步"的硬上限。
    #   不管逻辑写成什么样，跑超了就直接报错停下 —— 生产上绝不能有跑不完的任务。
    state = graph.invoke(init, config={'recursion_limit': 25})
    dur = time.time() - t0

    print('\n --- 图跑完了（%.1f 秒）---' % dur)
    print('\n 【本子最终长这样】（每一栏都是可追溯的证据）')
    for k in ('question', 'blocks', 'report', 'rewrite', 'tokens'):
        v = state.get(k)
        if k == 'blocks':
            v = '%d 块' % len(v or [])
        elif k == 'report':
            v = '%d 字' % len(v or '')
        elif k == 'question':
            v = v
        print('   %-10s : %s' % (k, v))

    print('\n 【流程图上发生过什么】（这就是企业级要的"可追溯"）')
    for i, x in enumerate(state['log'], 1):
        print('   %d. %s' % (i, x))

    tk = state.get('tokens') or {}
    print('\n token：输入 %s / 输出 %s' % (tk.get('in', 0), tk.get('out', 0)))

    selftest(state, SABOTAGE)

    print('\n' + '=' * 66)
    print(' 跟手写版（第 6 格）对一遍')
    print('=' * 66)
    old = os.path.join(BASE, 'report.md')
    if os.path.exists(old):
        with open(old, 'r', encoding='utf-8') as f:
            old_txt = f.read()
        with open(OUT_MD, 'r', encoding='utf-8') as f:
            new_txt = f.read()
        # ★ 两边都拿【渲染后的完整文件】比 —— 拿模型原文去比渲染稿是耍流氓
        print('   手写版   report.md        ：%d 字' % len(old_txt))
        print('   状态机版 report_graph.md  ：%d 字' % len(new_txt))
        print('   （模型原文 %d 字，加出处和证据清单后才是上面这个数）' % len(state['report']))
        print('   → 重构的原则是【只换骨架，不改行为】：')
        print('     同问题、同材料，两份应该是一路货色。字数不会一模一样（模型每次都有波动），')
        print('     但引用数、证据块数、有没有硬伤这些【结构指标】必须对得上。')
        print('     ★ 要盯的是结构，不是字数 —— 字数是最容易骗人的指标。')
    else:
        print('   （没找到 report.md，跳过对比）')

    print('\n 下一个靶子（第 10 格）：把这本"病历本"存盘 ——')
    print('   机器崩了、甚至关机了，重新打开还能从上次那一步接着跑。')


if __name__ == '__main__':
    main()
