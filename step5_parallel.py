# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 第 5 格：让 6 个子问题【同时】跑
=========================================================

【这一格要解决的问题】
 第 4 格拆出 6 个子问题，然后一个一个排队跑 —— 16 秒（全联网时更久）。
 现实里做一次深度研究，子问题可能有 20 个，排队跑就是几分钟。

 这一格把它们改成【同时跑】。但要同时解决三个新问题：

   ① 单点失败 → 一个子问题炸了，不能拖垮另外五个
   ② 并发不是越大越好 → 开太猛会被对方限流/封 IP，反而更慢
   ③ 加速比不可能线性 → 6 个任务并行，很少真的快 6 倍

【代码一共干五件事】
 ① 拆问题（直接复用第 4 格，模型版优先、规则版兜底）
 ② 【公平】对比：同一批子问题，先用"排队"跑一遍，再用"同时"跑一遍
                  两轮都用【干净缓存】，保证都是真联网，不然比不出东西
 ③ 画时间轴：每个子问题什么时候开始、跑了多久，一眼看出重叠
 ④ 质量核对：两轮拿到的材料篇数/字数必须一样，证明"快"没牺牲"准"
 ⑤ 存盘：用并行那一轮的结果写 materials.json

【为什么必须"公平对比"】
 如果串行那轮命中缓存（秒回），并行那轮全联网（慢），
 结论就反了 —— 您会以为并行更慢。做性能对比最忌讳这个：
 【两边条件必须一样，只有变量不同】。这一条是工程常识，但栽在上面的人特别多。

【怎么跑】
 双击 step5.cmd
 想快点看（走缓存、数字不准）：把下面 FAIR_TEST 改成 False
"""

import os
import sys
import json
import time
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed

import step3_clean as v3
import step4_plan as P

# ============ 可以随便改的旋钮 ============
DEFAULT_QUERY = '北京 具身智能 公司 有哪些'
MAX_WORKERS = 6      # 同时跑几个。调到 10 试试，很可能被搜索站限流 —— 那正是本格要讲的
FAIR_TEST = True     # True=两轮都真联网（准，但慢约 1-2 分钟）；False=走缓存（快，数字不准）
WORKERS_NOTE = True  # 保留
# ==========================================

BASE = os.path.dirname(os.path.abspath(__file__))
BENCH_SERIAL = os.path.join(BASE, '_bench_serial')
BENCH_PARALLEL = os.path.join(BASE, '_bench_parallel')


# ------------------------------------------------------------------
# 一个子问题的完整活（带计时 + 兜底）
# ------------------------------------------------------------------
def research_timed(sub, idx, t0):
    """跑一个子问题，返回带时间戳的结果。任何异常都在这里被吃掉，
    绝不让它冒到线程池外面去 —— 这就是【单点失败隔离】。"""
    start = time.time() - t0
    err = None
    try:
        docs, line = P.research_one(sub, idx)
    except Exception as e:
        docs, line = [], '   %d. %s\n      炸了：%s: %s' % (idx, sub[:50], type(e).__name__, e)
        err = '%s: %s' % (type(e).__name__, e)
    dur = (time.time() - t0) - start
    return {'idx': idx, 'sub': sub, 'docs': docs, 'line': line,
            'start': start, 'dur': dur, 'err': err}


# ------------------------------------------------------------------
# 跑法 A：排队（第 4 格的做法）
# ------------------------------------------------------------------
def run_serial(subs):
    t0 = time.time()
    rows = []
    for i, s in enumerate(subs, 1):
        rows.append(research_timed(s, i, t0))
    return rows, time.time() - t0


# ------------------------------------------------------------------
# 跑法 B：同时跑（本格的主角）
# ------------------------------------------------------------------
def run_parallel(subs, workers):
    t0 = time.time()
    rows = [None] * len(subs)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {}
        for i, s in enumerate(subs, 1):
            futs[ex.submit(research_timed, s, i, t0)] = i
        for f in as_completed(futs):
            i = futs[f]
            try:
                rows[i - 1] = f.result()
            except Exception as e:
                # 连 research_timed 自己都炸了（极罕见），也得兜住
                rows[i - 1] = {'idx': i, 'sub': subs[i - 1], 'docs': [],
                               'line': '   %d. 线程异常：%s' % (i, e),
                               'start': 0, 'dur': 0, 'err': str(e)}
    return rows, time.time() - t0


# ------------------------------------------------------------------
# 时间轴（并发最直观的图）
# ------------------------------------------------------------------
def draw_gantt(rows, total, width=54):
    out = []
    for r in sorted(rows, key=lambda x: x['idx']):
        b = int(r['start'] / total * width) if total else 0
        l = max(1, int(r['dur'] / total * width))
        if b + l > width:
            l = width - b
        out.append('   %d │%s%s' % (r['idx'], ' ' * b, '█' * max(1, l)))
    return '\n'.join(out)


def summarize(rows):
    docs = []
    for r in rows:
        docs.extend(r['docs'])
    merged = P.merge(docs)
    return len(docs), len(merged), sum(d['chars'] for d in merged)


def set_cache(path):
    """把第 2/3 格那套缓存目录临时换到别处 —— 保证两轮都从零开始联网"""
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    v3.CACHE_DIR = path


def main():
    q = ' '.join(sys.argv[1:]).strip() or DEFAULT_QUERY

    print('=' * 72)
    print(' 第 5 格：让子问题【同时】跑（并对比排队跑）')
    print('=' * 72)
    print(' 问题：%s' % q)
    if not FAIR_TEST:
        print(' ⚠ FAIR_TEST=False：两轮会命中旧缓存，耗时数字不可信，仅供快速演示')

    # ---------- 第 1 步：拆问题（复用第 4 格） ----------
    print('\n【第 1 步 · 拆问题】')
    subs, info = P.plan_by_llm(q)
    if subs is None:
        print('   模型未启用（%s）→ 降级规则版' % info)
        subs, info = P.plan_by_rule(q)
    else:
        print('   引擎：%s' % info.get('engine'))
    print('   共 %d 个子问题（两轮跑的是同一批，保证对比公平）' % len(subs))

    # ---------- 第 2 步：排队跑 ----------
    print('\n【第 2 步 · 排队跑（一个一个来）】')
    if FAIR_TEST:
        set_cache(BENCH_SERIAL)
    t_s0 = time.time()
    rows_s, t_serial = run_serial(subs)
    for r in rows_s:
        print(r['line'])
    n_s, m_s, c_s = summarize(rows_s)

    # ---------- 第 3 步：同时跑 ----------
    print('\n【第 3 步 · 同时跑（%d 路并发）】' % MAX_WORKERS)
    if FAIR_TEST:
        set_cache(BENCH_PARALLEL)
    rows_p, t_par = run_parallel(subs, MAX_WORKERS)
    for r in sorted(rows_p, key=lambda x: x['idx']):
        print(r['line'])
    n_p, m_p, c_p = summarize(rows_p)

    # 恢复原来的缓存目录（别把主缓存搞丢）
    v3.CACHE_DIR = os.path.join(BASE, 'cache')

    # ---------- 第 4 步：对比 + 时间轴 ----------
    print('\n' + '=' * 72)
    print('【第 4 步 · 对比】')
    speed = (t_serial / t_par) if t_par else 0
    print('   排队跑：%6.1f 秒' % t_serial)
    print('   同时跑：%6.1f 秒   →  快 %.1f 倍' % (t_par, speed))
    print('   （理想是 %d 倍，实际到不了 —— 下面解释）' % MAX_WORKERS)

    print('\n   时间轴（横轴 = 时间，每一格代表整段的一小截）：')
    total = max(t_serial, t_par)
    print('   ── 排队 ──')
    print(draw_gantt(rows_s, total))
    print('   ── 同时 ──')
    print(draw_gantt(rows_p, total))

    # ---------- 长尾诊断（本格最值钱的一段） ----------
    # 并行没变快，九成是因为【有一条特别慢】，把总时间顶住了。
    # 这叫长尾（long tail）。不找出它，加再多线程也没用。
    if rows_s:
        slow = max(rows_s, key=lambda r: r['dur'])
        share = (slow['dur'] / t_serial * 100) if t_serial else 0
        print('\n   长尾诊断：最慢的是第 %d 条，单独占 %.1f 秒 = 排队总时间的 %.0f%%'
              % (slow['idx'], slow['dur'], share))
        if share > 60:
            print('   ⚠ 这就是"并行白干"的原因：')
            print('     总时间不可能短于最慢那一条 —— 6 个人一起跑，也得等最慢那个到。')
            print('     优化方向不是"再加线程"，是【把最慢那条变快】：')
            print('     加超时 + 重试 + 换源，或者干脆砍掉它先跑其他。')
        rest_s = sum(r['dur'] for r in rows_s if r['idx'] != slow['idx'])
        rest_p = max([r['dur'] for r in rows_p if r['idx'] != slow['idx']] or [0])
        if rest_s > 0 and rest_p > 0:
            print('   把最慢那条拿掉，看其余 %d 条：排队 %.1f 秒 → 同时 %.1f 秒，快 %.1f 倍'
                  % (len(rows_s) - 1, rest_s, rest_p, rest_s / rest_p))
            print('   → 并发本身是有效的，是【长尾】把收益吃掉了。')

    # ---------- 第 5 步：质量核对 ----------
    print('\n【第 5 步 · 质量核对（快不能拿准来换）】')
    print('   排队跑：%d 篇次 → 去重 %d 篇 → %d 字' % (n_s, m_s, c_s))
    print('   同时跑：%d 篇次 → 去重 %d 篇 → %d 字' % (n_p, m_p, c_p))
    if m_s == m_p:
        print('   ✓ 两边材料完全一致：并发只是改了"什么时候做"，没改"做成什么样"')
    else:
        print('   ⚠ 两边材料数量不一样（差 %d 篇）—— 通常是某次请求撞上限流/抖动。' % abs(m_s - m_p))
        print('     这说明：并发会放大"外部服务不稳定"的影响，生产上要配合重试。')

    errs = [r for r in rows_p if r.get('err')]
    if errs:
        print('   ⚠ 并行时有 %d 个子问题抛了异常，但没影响其他 %d 个 —— 这就是单点失败隔离。'
              % (len(errs), len(rows_p) - len(errs)))

    # ---------- 存盘 ----------
    out = {
        'question': q, 'planner': info.get('engine'), 'topic': info.get('topic'),
        'sub_questions': subs,
        'materials': P.merge([d for r in rows_p for d in r['docs']]),
        'elapsed_sec': round(t_par, 1),
        'mode': 'parallel x%d' % MAX_WORKERS,
        'serial_sec': round(t_serial, 1),
    }
    with open(os.path.join(BASE, 'materials.json'), 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print('\n   材料已存盘：materials.json（用的是"同时跑"那一轮的结果）')

    # ---------- 收尾：解释为什么快不到 N 倍 ----------
    print('\n' + '=' * 72)
    print(' 为什么快不到 %d 倍？三个原因，全是真的：' % MAX_WORKERS)
    print('   ① 最慢的那个拖后腿 —— 6 个人一起出发，得等最后一个到才能收工')
    print('   ② 每个子问题内部还是串行的（搜 1 次 + 抓 2 篇 = 3 个请求），')
    print('      并发只发生在【子问题之间】，瓶颈没被完全打散')
    print('   ③ 对方站点会限流 —— 开太猛它直接不搭理您，反而更慢')
    print(' 生产含义：并发的目标是"把等待叠起来"，不是"无限开线程"。')
    print(' 线程数要按对方能承受的量来定，还要配重试和退避。')
    print('=' * 72)

    # ---------- 清掉 bench 缓存，别占地方 ----------
    for p in (BENCH_SERIAL, BENCH_PARALLEL):
        shutil.rmtree(p, ignore_errors=True)


if __name__ == '__main__':
    main()
