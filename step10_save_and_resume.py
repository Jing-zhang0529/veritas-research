# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 第 10 格：断点续跑（把"病历本"存到硬盘上）
=========================================================

【这一格解决什么】

 第 9 格做完状态化之后您问了个特别准的问题：
 **"为什么我跑两次，第二次还是显示首次？"**

 答案是：那张卡片只活在【内存】里，程序一退出就蒸发。
 第 10 格干的就是：**每走一步，就把卡片抄一份存到硬盘上。**
 这样机器崩了、甚至关机，下次打开还能从上次那一步接着跑。

【★ 内存 vs 磁盘，代码上到底差在哪 —— 就差一行】

 内存版（第 9 格）：
     state = nodes[step](state)        # 算完直接传给下一步，只在内存里

 磁盘版（本格）：
     state = nodes[step](state)
     save(thread_id, next_step, state)   # ★ 就多了这一行：抄一份到硬盘

 但这一行背后有件必须做的事 —— **序列化**：
   内存里的 state 是个 Python 字典，硬盘只认"字节"。
   存：json.dumps(state)   把字典变成一串文字（像把想的说出口）
   读：json.loads(文字)    把文字变回字典（像看着字读懂意思）
 这一步不做，字典是根本塞不进文件的。

【核心概念：thread_id = 这次任务的身份证】

 同一个 thread_id → 同一条存档线 → 能接着上次跑
 换个 thread_id   → 一条全新的线 → 从头开始

 就像医院病历号：同一个号，医生翻到的就是同一本病历。

【★ 本格怎么演示"断点续跑"（两次双击，两个真进程）】

 用户 2026-10-31 一针见血地指出：
 **"应该是第一次跑崩溃了、程序退出，我再点一次，程序能接着跑 ——
   而不是都放在一次跑里面，区分不出来是缓存还是内存。"**

 说得对。放在同一个进程里跑两趟，内存的 state 还在手上，
 根本证明不了第二趟是【从硬盘读回来的】。所以改成真来真的：

   双击 A：从头跑，做完【写报告】就**真的崩掉退出**（进程结束，内存全清）
   双击 B：**全新的进程**启动 —— 内存空空如也，只能去硬盘读
           → 读到上次存档 → 从"校验"接着跑 → 不重切证据、不重调模型

 ★ 铁证：两次运行的【进程号 PID 不一样】。
   两个不同的进程，内存是不可能共享的 —— 能接着跑，只能是硬盘的功劳。

【★ 为什么本人手写一个，而不用现成的】

 LangGraph 官方有 checkpointer 干这件事（InMemorySaver 内存版、
 SqliteSaver 磁盘版），但磁盘版要额外装包。
 更重要的是：**手写一遍，您才看得见"存盘"到底是怎么回事。**
 咱们的路线一直是"先手写，后框架" —— 看懂了再用现成的，才叫会用。

【怎么跑（按 A → B 的顺序双击）】
 双击【第10格_A_跑一半崩溃.cmd】         ← 跑一半，真的崩掉退出
 双击【第10格_B_接着上次跑.cmd】         ← 新进程，从硬盘读回，接着跑完
 双击【第10格_查看存档.cmd】             ← 只看硬盘上存了什么，不跑
 双击【第10格_清空存档.cmd】             ← 清掉存档，回到最初状态
"""

import os
import sys
import json
import time
import sqlite3

import step4_plan as P
import step9_langgraph as G          # 第 9 格的四个节点，直接拿来用

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, 'veritas_state.db')
MATERIALS = os.path.join(BASE, 'materials.json')

DEFAULT_THREAD = 'task-001'          # 默认的任务身份证

SHOW = '--show' in sys.argv
FRESH = '--fresh' in sys.argv


# ==========================================================
# 一、存盘的三个动作：建表 / 存 / 读
# ==========================================================

def open_db(path=DB_PATH):
    """连上那个 .db 文件（没有就自动建一个）。
    path 参数：主入口（run_veritas）把存档写到自己的库文件，和本格教学库分开。"""
    con = sqlite3.connect(path)
    con.execute('''CREATE TABLE IF NOT EXISTS runs (
        thread_id TEXT PRIMARY KEY,   -- 任务身份证
        step      TEXT,               -- 下一步该干什么
        payload   TEXT,               -- 整张卡片（已经变成文字了）
        updated   TEXT                -- 最后存盘时间
    )''')
    return con


def _jsonable(o):
    """json 不认识的类型在这儿兜底：set 排序后变 list（校验结果里的 cited 就是 set）"""
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    return str(o)


def save(thread_id, step, state, path=DB_PATH, drop=('materials',)):
    """把卡片抄到硬盘上。
    drop = 哪些栏不存。本格教学版 materials 太大不存（每次从 materials.json 现读）；
    主入口传 drop=() 全存 —— 每个任务的材料都不一样，必须跟着卡片走。"""
    # ★ 序列化：字典 → 文字。materials 太大不存（每次从 materials.json 现读）
    payload = json.dumps({k: v for k, v in state.items() if k not in drop},
                         ensure_ascii=False, default=_jsonable)
    con = open_db(path)
    con.execute('INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?)',
                (thread_id, step, payload, time.strftime('%Y-%m-%d %H:%M:%S')))
    con.commit()
    con.close()


def load(thread_id, path=DB_PATH):
    """从硬盘把卡片读回来。没存档就返回 (None, None)"""
    if not os.path.exists(path):
        return None, None
    con = open_db(path)
    row = con.execute('SELECT step, payload FROM runs WHERE thread_id = ?',
                      (thread_id,)).fetchone()
    con.close()
    if not row:
        return None, None
    state = json.loads(row[1])          # ★ 反序列化：文字 → 字典
    # 教学格的卡片没存 materials，从 materials.json 补回来；
    # 主入口的卡片自己已经带着 materials，不补。
    if 'materials' not in state and os.path.exists(MATERIALS):
        state['materials'] = load_materials()
    return row[0], state


def latest_unfinished(path=DB_PATH):
    """找最近一个还没跑完的任务号（主入口 --resume 用）。没有半成品就返回 None。"""
    if not os.path.exists(path):
        return None
    con = open_db(path)
    row = con.execute("SELECT thread_id FROM runs WHERE step != 'DONE' "
                      "ORDER BY updated DESC LIMIT 1").fetchone()
    con.close()
    return row[0] if row else None


def show_db(path=DB_PATH):
    """把硬盘上存的东西摊开给您看"""
    if not os.path.exists(path):
        print('  （还没有存档文件）')
        return
    con = open_db(path)
    rows = con.execute('SELECT thread_id, step, updated, length(payload) FROM runs').fetchall()
    con.close()
    if not rows:
        print('  （存档表是空的）')
        return
    print('  存档文件：%s（%d 字节）' % (path, os.path.getsize(path)))
    print('  %-12s %-10s %-20s %s' % ('任务号', '下一步', '最后存盘', '卡片大小'))
    print('  ' + '-' * 56)
    for tid, step, upd, size in rows:
        print('  %-12s %-10s %-20s %d 字' % (tid, step, upd, size))


# ==========================================================
# 二、执行器（就是上一轮给您看的那个"步数上限"循环，加了存盘）
# ==========================================================

NODES = {
    'evidence': G.n_evidence,
    'write': G.n_write,
    'verify': G.n_verify,
    'finish': G.n_finish,
}

MAX_STEPS = 25


def next_step(step, state):
    """走完这一步，下一步去哪（第 9 格里这张图是连线连出来的，这里写成一张表）"""
    if step == 'evidence':
        return 'write'
    if step == 'write':
        return 'verify'
    if step == 'verify':
        return G.route_after_verify(state)      # ★ 那条"回头"的线，在这儿
    return 'DONE'


def fresh_init():
    """造一张全新的空卡片"""
    with open(MATERIALS, 'r', encoding='utf-8') as f:
        data = json.load(f)
    return {
        'question': data['question'],
        'materials': data['materials'],
        'blocks': [], 'evidence': '', 'report': '', 'vres': {},
        'rewrite': 0, 'log': [], 'tokens': {'in': 0, 'out': 0},
    }


def load_materials():
    with open(MATERIALS, 'r', encoding='utf-8') as f:
        return json.load(f)['materials']


def run(thread_id, crash_after=None):
    """跑一次。crash_after=某步 → 那一步【存盘之后】故意崩掉"""
    if not os.path.exists(MATERIALS):
        print(' ✗ 没找到 materials.json —— 先双击 step5.cmd 抓一轮材料')
        return None
    if not P.find_key():
        print(' ✗ 没找到大模型 key —— 双击 setup_key.cmd 配一下')
        return None

    print('  本次运行的进程号 PID = %d' % os.getpid())
    print('  （每次双击都是一个新的 PID —— 两个进程的内存是彻底隔离的）')

    # ★ 关键一步：本进程刚启动，内存里什么都没有，只能去硬盘上翻
    step, state = load(thread_id)
    resumed = state is not None
    if resumed:
        print('  ★ 内存是空的（进程刚起来），卡片是从【硬盘】读回来的')
        print('    读到：上次停在【%s】，已切 %d 块证据、报告 %d 字'
              % (step, len(state.get('blocks') or []), len(state.get('report') or '')))
        print('    → 从这儿接上，前面做过的不再重做')
    else:
        state = fresh_init()
        step = 'evidence'
        print('  硬盘上没找到存档 → 从头开始')

    # ★ 记下进门的基线：用来算"这一遍自己新花了多少"，别把上一遍的旧账算进来
    tok_before = dict(state.get('tokens') or {'in': 0, 'out': 0})
    log_before = len(state['log'])

    steps = 0
    while step != 'DONE':
        steps += 1
        if steps > MAX_STEPS:                       # ★ 步数硬上限（第 9 格那道闸）
            raise RuntimeError('跑超了 %d 步，强制停下' % MAX_STEPS)

        state = dict(state, **NODES[step](state))   # 执行这一步（干活）
        nxt = next_step(step, state)                # 下一步去哪

        save(thread_id, nxt, state)                 # ★★ 就这一行：抄一份到硬盘

        if crash_after and step == crash_after:     # 存完盘才崩 —— 所以能续
            print('\n  💥 崩溃：刚做完【%s】就断电了。' % step)
            print('     注意：崩溃【之前】已经存盘了，所以做过的事没丢。')
            print('     现在进程真的退出（退出码 1），内存全部清空 ——')
            print('     想接着跑，就再双击一次【第10格_B_接着上次跑.cmd】。')
            sys.stdout.flush()
            sys.exit(1)                            # ★ 真的退出，不是 break
        step = nxt

    # 这一遍自己新花的（用跑完的数减去进门时的数）
    tok_after = state.get('tokens') or {'in': 0, 'out': 0}
    spent = {
        'in': tok_after.get('in', 0) - tok_before.get('in', 0),
        'out': tok_after.get('out', 0) - tok_before.get('out', 0),
    }
    new_log = state['log'][log_before:]
    writes = sum(1 for x in new_log if x.startswith('写报告'))

    print('  ✓ 跑完了（本进程调模型 %d 次）' % writes)
    return {'state': state, 'resumed': resumed,
            'spent': spent, 'writes': writes,
            'new_log': new_log,                      # 这次做的
            'old_log': state['log'][:log_before]}    # 上次那个进程做的


# ==========================================================
# 三、主流程：一次运行只跑一趟（崩就是真的退出）
# ==========================================================

def main():
    print('=' * 66)
    print(' 第 10 格：断点续跑（把卡片存到硬盘上）')
    print('=' * 66)

    if SHOW:
        print('\n --- 硬盘上现在存了什么 ---')
        show_db()
        return

    if FRESH:
        if os.path.exists(DB_PATH):
            os.remove(DB_PATH)
            print('\n 已清掉存档，回到最初状态。')
        else:
            print('\n 本来就没有存档。')
        print(' ▶ 现在双击【第10格_A_跑一半崩溃.cmd】从头来。')
        return

    if not P.find_key():
        print('\n ✗ 没找到大模型 key —— 双击【工具_配置大模型key.cmd】配一下')
        return

    CRASH = '--crash' in sys.argv
    print('\n 【%s】%s' % ('A 模式' if CRASH else 'B 模式',
                          '从头跑，做完【写报告】就真的崩掉退出' if CRASH else '接着上次跑'))
    print(' ' + '-' * 60)

    r = run(DEFAULT_THREAD, crash_after='write' if CRASH else None)
    if r is None:
        return

    print('\n' + '=' * 66)
    print(' 谁做了什么（★ 两个进程，内存不共享）')
    print('=' * 66)
    if r['old_log']:
        print('  上次那个进程（已经退出、内存已清空）做完的：')
        for x in r['old_log']:
            print('     · %s' % x)
    else:
        print('  上次那个进程：不存在（这是第一次跑）')
    print()
    print('  这次这个进程（PID %d）做的：' % os.getpid())
    if r['new_log']:
        for x in r['new_log']:
            print('     · %s' % x)
    else:
        print('     （什么都没做 —— 活儿上次已经干完了）')
    print()
    print('  本进程调模型 %d 次，新花 token：入 %s / 出 %s'
          % (r['writes'], r['spent']['in'], r['spent']['out']))
    if r['resumed'] and r['writes'] == 0:
        print('  ★ 一次模型都没重调 —— 能接上，全靠硬盘上那份存档。')

    print('\n' + '=' * 66)
    print(' 硬盘上现在存了什么')
    print('=' * 66)
    show_db()
    print('\n  （它是个 SQLite 数据库，用 DB Browser for SQLite 能直接打开看表）')

    if CRASH:
        print('\n ▶ 下一步：双击【第10格_B_接着上次跑.cmd】')
    else:
        print('\n ▶ 想重来一遍：先双击【第10格_清空存档.cmd】，再双击 A')


if __name__ == '__main__':
    main()
