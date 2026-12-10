# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 一体化主入口（最终要交付的东西）
=========================================================

【这是什么】

 前面第 1-10 格，每一格都是一个【单独能跑的模块】，用来教学：
   双击"第4格_拆问题接模型.cmd" → 单独看"拆问题"这一步长什么样
   双击"第10格_A_跑一半崩溃.cmd" → 单独看"存盘续跑"长什么样

 但那些不是最终交付的东西。**最终交付的是这个入口**：

   丢一句话进来 → 它自己走完全流程 → 出一份每句都带出处的报告

 ★ 关键设计：本文件【不重新实现任何功能】，全部调用前面各格已经写好的函数。
   教学脚本和最终系统用的是同一批函数 —— 这样才不会出现"教的一套、跑的一套"。

【它内部走的流程（状态机，每走一步存一次盘）】

   research ──→ write ──→ verify ──(硬伤>0 且重写<2)──→ write（带问题清单）
      │                       │
      │（0 篇材料）            │（否则）
      ▼                       ▼
   deliver ←──────────── conflicts

 每个节点调用上面已写好的函数：research() / write_report() /
 check_conflicts() / save_task() —— 教学格和本入口用的是同一批函数。

【★ 每个问题一个任务号；每走一步存一次盘】

 任务号 = 时间戳（如 20261031-143512）。
 每个任务：一份报告 tasks/任务号.md + 一条记录 tasks/index.json
          + 一张状态卡片 veritas_tasks.db（第 10 格手写的存盘函数原样复用）。
 崩了 / 断电 / 模型超时：双击【Veritas_接着上次跑.cmd】从断点续跑，
 做过的步骤（检索、调模型）不重做 —— 那些都是真金白银。

【怎么跑】
 双击【Veritas_问一个问题.cmd】→ 屏幕会问你要研究什么 → 打字 → 回车
 也可以命令行：python run_veritas.py 成都做AI Agent的公司有哪些
 参数化：python run_veritas.py 问题 --facets 5 --workers 6
 续跑：python run_veritas.py --resume（或双击【Veritas_接着上次跑.cmd】）
 看存档：python run_veritas.py --runs
 定预算：python run_veritas.py 问题 --budget 0.30（默认 ¥0.10，超了就停）
 看总账：python run_veritas.py --cost（跑了多少条 / 花了多少 / 今天花了多少）
"""

import os
import sys
import json
import time
import re

import step4_plan as P
import step5_parallel as S
import step6_cite as C
import step8_conflict as CF
import search_hub as SH
import step10_save_and_resume as CK   # 第 10 格手写的存盘函数，主入口原样复用（不新装包）

BASE = os.path.dirname(os.path.abspath(__file__))
TASKS = os.path.join(BASE, 'tasks')
LOGS = os.path.join(BASE, 'logs')
INDEX = os.path.join(TASKS, 'index.json')
STATE_DB = os.path.join(BASE, 'veritas_tasks.db')   # 生产存档（和第 10 格教学库 veritas_state.db 分开）

# 默认参数（想改就在这儿改，也可以命令行 --facets 5 --workers 6 临时改）
N_FACET = 4          # 拆几个子问题
WORKERS = 4          # 子问题并发数

# ★ 第 9 格的死循环教训：任何"打回重做"必须有次数上限 + 步数上限
MAX_REWRITE = 2      # 校验发现硬伤最多打回重写几次
MAX_STEPS = 12       # 整条流水线步数硬上限（第三道保险，跑超直接报错停下）

# 检索层最近一次的失败分类统计（0 篇材料时如实写进兜底报告）
LAST_DIAG = {}

# ★ 检索层最近一次的【真实】用量（第 4 步成本闸用；和 LAST_DIAG 同一个套路）
#   拆子问题：plan_by_llm 会把 usage 带回来（以前被丢掉了）
#   向量：search_hub.METER 是进程内计数器，前后取差值
#   为什么不做成返回值：research() 有三个调用方（主入口 + 第 7 格评测集），
#   改返回个数会把评测集弄坏 —— 用"最近一次"这种旁路记录，零侵入。
LAST_USAGE = {}

# 单价（元/千 token）。来源：阿里云百炼官方《模型价格》文档，查证 2026-10-28
#   qwen-plus，≤128K 档：输入 0.8 元 / 输出 2 元 每百万 token
PRICE_IN_PER_1K = 0.0008
PRICE_OUT_PER_1K = 0.002
# text-embedding-v3（中国内地）：0.0006 元/千 token。
# 来源：阿里云《产品定价》help.aliyun.com/document_detail/88098.html，查证 2026-11-08。
# ★ 为什么必须单独一个价：向量模型只有输入、没有输出，而且单价只有 qwen-plus 输入的 3/4。
#   拿生成模型的价格去算向量 token，账会虚高 —— 这就是"一个价套所有模型"的坑。
EMB_PRICE_PER_1K = 0.0006

# ★ 第 4 步：成本闸（2026-11-08）
#   为什么要有它：一次任务 ¥0.007 看着不多，但"打回重写 2 次 × 20 条评测 × 每天定时跑"
#   就会变成账单。企业里没人敢让一个 Agent 无限期花公司的钱 —— 必须有天花板，
#   而且必须在【动手之前】拦，不能等钱花完了再报账。
DEFAULT_BUDGET = 0.15     # 单任务预算（元）：2026-11-08 实测单任务 ¥0.02–0.04（含向量），留约 3 倍余量
DAILY_BUDGET = 2.00       # 当日提醒线（元）：超了只提醒、不硬拦（理由见 main()）
EST_WRITE_COST = 0.006    # 一次写作最坏花销预估（元）：qwen-plus 实测 ~¥0.004，留 50% 余量
EST_RESEARCH_COST = 0.003 # 检索层【动手前】的预估（元）。钱还没花，准入门只能用估数；
                          # 跑完立刻按接口返回的 usage 换成实测值（2026-11-08 起），预估只活在"动手之前"


def cost_of(tin, tout):
    """把 token 数折成钱（元）。只按官方单价算，不猜、不取整成好看的数字。"""
    return (tin or 0) / 1000.0 * PRICE_IN_PER_1K + (tout or 0) / 1000.0 * PRICE_OUT_PER_1K


def rec_cost(r):
    """一条任务记录的可核实用量：有 cost 就用（多稿累加过），没有就按 token 折算。
    （第 4 步之前跑的老任务只有 tin/tout，没有 cost 字段 —— 不能因此当它没花钱。）"""
    if isinstance(r.get('cost'), (int, float)):
        return r['cost']
    return cost_of(r.get('tin') or 0, r.get('tout') or 0)


def rec_est(r):
    """一条任务占用的预算：有 cost_est 就用，老任务按"花费 + 一次检索估算"补。"""
    if isinstance(r.get('cost_est'), (int, float)):
        return r['cost_est']
    c = rec_cost(r)
    return c + (EST_RESEARCH_COST if c > 0 else 0.0)


def spent_today():
    """今天已经花了多少（从历史任务清单里汇总，不另存一个账本文件 —— 少一个会写坏的地方）"""
    day = time.strftime('%Y-%m-%d')
    return sum(rec_est(r) for r in load_index()
               if (r.get('finished') or '').startswith(day))


def budget_gate(step, state):
    """★ 第 4 步·第一道闸：花钱的步骤动手前先问钱包。

    返回 '' = 放行；返回一段话 = 不许动手，并说明差多少钱。
    为什么在【动手前】拦：钱花出去退不回来。事后报账只能叫"账单"，不叫"预算"。"""
    if step not in ('research', 'write'):
        return ''
    budget = state.get('budget') or DEFAULT_BUDGET
    spent = state.get('cost_est') or state.get('cost') or 0.0
    est = EST_RESEARCH_COST if step == 'research' else EST_WRITE_COST
    if spent + est <= budget:
        return ''
    return ('【%s】预计还要 ¥%.4f，已花 ¥%.4f，预算只有 ¥%.4f —— 差 ¥%.4f'
            % (step, est, spent, budget, spent + est - budget))


def budget_answer(state, reason):
    """预算不够时的兜底报告：把已有的东西如实摆出来，不冒充分析。

    为什么不"硬写一稿凑合"：写一稿要花钱，而拦我们的正是"没钱了"。
    为什么不直接报错退出：任务白跑一趟，材料还在手上，至少该给她一个交代。"""
    mats = state.get('materials') or []
    spent = state.get('cost') or 0.0
    budget = state.get('budget') or DEFAULT_BUDGET
    lines = [
        '未确认（预算触顶）：本任务在动手前撞上成本上限，因此没有生成分析结论。',
        '',
        '## 撞了哪道闸（程序如实记录，不是模型自述）',
        '',
        '- %s' % reason,
        '- 本任务已花 ¥%.4f / 预算 ¥%.4f。' % (spent, budget),
        '- 手上已有可用材料 %d 篇，但程序没有继续调用模型 —— 调用就要花钱，'
        '而拦下我们的正是这一条。' % len(mats),
        '',
        '## 已经拿到这些材料（摆给您自己判断，程序不下结论）',
        '',
    ]
    for i, m in enumerate(mats[:10], 1):
        title = (m.get('title') or '(无标题)')[:80]
        lines.append('%d. %s' % (i, title))
        if m.get('url'):
            lines.append('   %s' % m['url'])
    if not mats:
        lines.append('（检索阶段也没拿到材料 —— 两件事叠在一起，更不该硬写。）')
    lines += ['', '> 想让它跑完：加预算重跑 —— python run_veritas.py "<问题>" --budget 0.30']
    return '\n'.join(lines)


def bail_out(state, reason):
    """撞了预算闸：不硬闯、不白跑 —— 出一份诚实的「未确认」报告收尾。

    ★ 已经有报告的情况：绝不覆盖。那一版是真金白银换来的，宁可带伤交，
      也不能为了"报告"两个字把已花的钱作废。"""
    print('\n ⚠ 预算闸动手前拦下：%s' % reason)
    upd = {'budget_hit': reason,
           'log': (state.get('log') or []) + ['预算触顶：%s' % reason]}
    log_line(state['task_id'], '预算触顶：%s' % reason)
    if state.get('out'):
        print('   已经有报告了 → 不再重写，直接交付这一版（质检行会标出预算触顶）')
        return upd
    print('   还没有报告 → 出一份「未确认」报告，把已有材料和原因摆出来')
    hits = len(state.get('materials') or [])
    upd['out'] = {'report': budget_answer(state, reason), 'blocks': [],
                  'res': {'total_cites': 0, 'bad_ids': [], 'naked': [],
                          'weak': [], 'cited': []},
                  'usage': {'in': 0, 'out': 0}, 'secs': 0.0,
                  # warnings 专门留给"结论段校验"，别混进来 ——
                  # 预算触顶这件事在报告正文和成本段都已经写清楚了。
                  'warnings': [],
                  'signals': {'hosts': 0, 'hits': 0, 'sim': None}}
    return upd


# ==========================================================
# 检索层（第 1-5 格）—— 接口：问题 → 材料
# ==========================================================
def research(question, n_facet=N_FACET, workers=WORKERS):
    """一句话进去，一堆材料出来。

    材料长这样：[{'title': 标题, 'url': 网址, 'text': 正文, 'chars': 字数}, ...]
    ★ 这个格式就是检索层和推理层之间约定的"接口"，两边都认它。"""
    # ① 拆子问题：模型版优先，失败自动退规则版（生产铁律：外部依赖必须可降级）
    tok0 = SH.METER['tokens']            # ★ 向量计量的起点（下面算差值）
    subs, note = P.plan_by_llm(question, n=n_facet + 1)
    # ★ plan_by_llm 一直把 usage 带回来了，只是以前没人接（失败时 note 是一句话，不是字典）
    plan_usage = (note or {}).get('usage') if isinstance(note, dict) else None
    if subs is None:
        print('   （模型拆问题没成，退回规则版：%s）' % (note or ''))
        subs, _ = P.plan_by_rule(question)

    print('   拆出 %d 个子问题：' % len(subs))
    for i, s in enumerate(subs, 1):
        print('     %d. %s' % (i, s))

    # ★ 把【原问题】交给检索层。
    #   为什么：子问题是模型自己编的，可能跑偏 ——
    #   实测问"有多少叫陶芮的人"，模型编出"陶芮 微博 数量"，
    #   结果"微博"被当成钥匙词，搜回来的全是抖音快手封号新闻。
    #   所以【挑钥匙词】必须用您亲口问的那句，不能用模型编的那句。
    P.set_root(question)

    # ② 并行去抓（第 5 格）
    t0 = time.time()
    rows, secs = S.run_parallel(subs, workers)
    # ★ 顺手把失败原因分类累加下来 —— 0 篇材料时要如实写进兜底报告，
    #   不能只丢一句"查不到"就完事（真实项目要能事后翻账）。
    diag = {'subs': len(subs), 'found': 0, 'fetch': 0, 'file': 0,
            'wall': 0, 'thin': 0, 'off': 0}
    for r in rows:
        line = r.get('line', '')
        print(line)
        m = re.search(r'搜到\s*(\d+)\s*条', line)
        if m:
            diag['found'] += int(m.group(1))
        for key, word in (('fetch', '抓失败'), ('file', '非网页'),
                          ('wall', '墙'), ('thin', '太短'), ('off', '跑题')):
            mm = re.search(word + r'\s*(\d+)', line)
            if mm:
                diag[key] += int(mm.group(1))
    LAST_DIAG.clear()
    LAST_DIAG.update(diag)

    docs = [d for r in rows for d in r['docs']]
    materials = P.merge(docs)          # 按网址去重

    # ★ 第 4 步：把检索层的【真实】用量记下来（不再靠拍一个 ¥0.003 的估数）
    #   拆子问题的 token 来自模型返回的 usage；向量 token 来自 METER 的前后差值。
    emb_tokens = SH.METER['tokens'] - tok0
    LAST_USAGE.clear()
    LAST_USAGE.update({
        'in': (plan_usage or {}).get('in', 0) + emb_tokens,
        'out': (plan_usage or {}).get('out', 0),
        'plan_in': (plan_usage or {}).get('in', 0),
        'plan_out': (plan_usage or {}).get('out', 0),
        'embed_tokens': emb_tokens,
        'embed_calls': SH.METER['calls'],
        'measured': bool(plan_usage or emb_tokens),   # 一个数都没拿到 = False，只能退回估算
    })
    return materials, subs, secs


# ==========================================================
# 推理层（第 6 格）—— 接口：问题 + 材料 → 报告 + 证据块 + 校验结果
# ==========================================================
_FUT_YEAR = re.compile(r'(20\d{2})\s*年')
_FUT_WORDS = ('明天', '明日', '后天', '大后天', '下周', '下个星期',
              '下个月', '下月', '明年', '后年')


def future_signal(question):
    """★ 2026-11-09：机械判断「这问题是不是指向一个还没发生的时间点」。

    为什么要有它：4 道陷阱题里有 2 道是"未来事件"（2027 年图灵奖 / 明天收盘点位），
    模型全拿"往年材料"硬答了 —— 因为它手上只有一把尺子「证据里有没有相关内容」，
    而这类题永远有相关内容（往届获奖名单、历史点位）。

    为什么只算日期、不下结论：
      "2027 年春节是哪天"也是未来，但它**有可核验来源**（日历）。
      所以程序只负责提供【机械事实】「这个时点还没到」，能不能答交给 prompt 第 7 条判。
      —— 一半机器一半模型，不越界。

    返回 (是否指向未来, 一句人话理由)。"""
    today = time.localtime()
    hits = [w for w in _FUT_WORDS if w in question]
    for m in _FUT_YEAR.finditer(question):
        y = int(m.group(1))
        if y > today.tm_year:
            hits.append('%d 年' % y)
    if not hits:
        return False, ''
    return True, '问句里的「%s」晚于今天（%s）' % (
        '、'.join(sorted(set(hits))), time.strftime('%Y-%m-%d'))


def evidence_signals(question, materials, blocks):
    """★ 三层设计的第 ① 层：程序【只算可机械统计的信号】，不下"能不能答"的判决。

    为什么不给程序判可回答性（2026-11-02 她质疑后改）：
      「这段材料能不能回答问题」是语义判断，程序判不准 ——
      实测检索候选里有「全国叫汤瑞的有 2576 人」（有数字、极像答案，却答的是别人），
      而一份 13 篇材料的好报告却没有一句「成都有 X 家公司」。
      程序硬判会分别造成假阳性、假阴性。
      → 正解：把这些信号喂给模型当参考，由模型判断并写明依据；
        程序最后只校验【输出格式与出处】。

    这些都是可机械算的，不是语义判断：篇数、站点数、实体命中篇数、含数字块数、
    以及一块证据跟问题的向量相似度（数值计算，服务挂了就降级为 None）。"""
    keys, _how = SH.must_terms(question)
    hits = sum(1 for d in materials
               if any(SH.term_hit(k, d.get('text', '')) for k in keys))
    hosts = len({SH.host_of(d.get('url', '')) for d in materials if d.get('url')})
    num_blocks = sum(1 for b in blocks if re.search(r'\d', b['text']))

    # 上下文相关度（RAGAS 的 context relevancy 思路）：最贴题的一块证据有多像问题
    sim = None
    try:
        texts = [question] + [b['text'][:300] for b in blocks[:12]]
        vs = SH.embed(texts)
        if vs and len(vs) == len(texts):
            sim = max(SH.cos(vs[0], v) for v in vs[1:])
    except Exception:
        sim = None

    # ★ 第 12 格：材料新鲜度（可机械算，不是语义判断）
    #   为什么要有这一条：问"最近新增了什么"时，材料全是三年前的转载也照样能凑出
    #   一份漂亮的综述。日期是唯一能让"最近"站得住的硬证据 —— 所以必须先把
    #   "有几篇带日期、最早最新是哪天"摊给模型看，让它自己知道能不能下这个结论。
    dated = [d['date'] for d in materials if d.get('date')]
    if dated:
        d_txt = ('%d / %d 篇带可核验日期，最早 %s，最新 %s'
                 % (len(dated), len(materials), min(dated), max(dated)))
    else:
        d_txt = ('0 / %d 篇带可核验日期 —— 无法判断材料新鲜度，'
                 '「最近/最新/现在」这类结论不得据此下判断' % len(materials))

    # ★ 指向未来的题放在【第一条】：这是最容易被模型忽略、后果最严重的一条信号
    is_future, future_why = future_signal(question)
    lines = []
    if is_future:
        lines.append('- ⚠ 本题指向未来：%s —— 这个时间点不存在可核验的既成事实，'
                     '按写作约束第 7 条处理' % future_why)
    lines += [
        '- 材料 %d 篇，来自 %d 个独立站点（站点越少越无法交叉验证）'
        % (len(materials), hosts),
        '- 证据 %d 块，其中 %d 块含数字' % (len(blocks), num_blocks),
        '- 发布时间：%s' % d_txt,
        '- 必含实体【%s】：%d / %d 篇材料的正文里出现'
        % ('、'.join(keys) or '未挑出', hits, len(materials)),
        '- 最贴题的一块证据与问题的语义相似度：%s'
        % ('%.2f' % sim if sim is not None else '没算出来（向量服务不可用）'),
    ]
    return '\n'.join(lines), {'hosts': hosts, 'hits': hits,
                              'sim': round(sim, 4) if sim is not None else None,
                              'dated': len(dated), 'd_new': max(dated) if dated else None,
                              'future': is_future}


def write_report(question, materials, fix_note=None):
    """让模型写，然后让程序查它有没有撒谎。这两件事必须分开。

    fix_note：被打回重写时，把上一稿的问题清单一起交给模型（第 9 格状态机的"回头"）。
    默认 None = 首次写，不传时行为和以前完全一样（评测集 step7 就靠这个不变）。"""
    blocks, evidence = C.build_evidence(materials)
    print('   切出 %d 块证据（S1–S%d），合计 %d 字'
          % (len(blocks), len(blocks), sum(len(b['text']) for b in blocks)))
    if not blocks:
        return None

    signals, sig = evidence_signals(question, materials, blocks)
    print('   证据信号：%d 篇 / %d 个站点 / 实体命中 %d 篇 / 带日期 %d 篇 / 最像 %.2f'
          % (len(materials), sig['hosts'], sig['hits'], sig['dated'], sig['sim'] or 0))

    if fix_note:
        print('   [写] 被打回重写，带上次的问题清单（%d 字）一起交给模型' % len(fix_note))
    report, secs, usage = C.ask_model(question, evidence, fix_note=fix_note, signals=signals)
    if not report:
        return None

    res = C.verify(report, blocks)
    keys, _ = SH.must_terms(question)
    warns = C.check_answer(report, keys)
    if warns:
        print('   ⚠ 程序校验提示 %d 条（只提示，不改结论）：%s'
              % (len(warns), '；'.join(warns[:2])))
    return {'report': report, 'blocks': blocks, 'res': res,
            'usage': usage or {'in': 0, 'out': 0}, 'secs': secs,
            'warnings': warns, 'signals': sig}


def empty_answer(question, diag):
    """★ 检索层 0 篇材料时的兜底（业界叫 zero-result fallback / empty retrieval handling）。

    为什么不让模型对着空气写：没有证据块，模型只能靠常识编 —— 这正是本项目最忌讳的。
    这里由【程序如实报告一个可机械确认的事实】（材料数 = 0 及失败原因分类），
    不冒充模型分析，也不替业务方下"这个问题本身没有答案"的判断。
    对应业界 RAG 的显式弃答在【检索层】的那一半。"""
    parts = [
        '未确认：检索阶段没有拿到任何可用材料，因此本次无法回答「%s」。'
        '缺什么数据：需要能直接给出该数字、且可核验的权威公开来源。' % question,
        '',
        '## 检索层发生了什么（程序如实记录）',
        '',
        '- 拆出 %d 个子问题，共搜到 %d 条候选，但洗成可用正文 0 篇。'
        % (diag.get('subs', 0), diag.get('found', 0)),
        '- 失败分类：抓失败 %d / 非网页 %d / 反爬墙 %d / 正文太短 %d / 跑题被扔 %d。'
        % (diag.get('fetch', 0), diag.get('file', 0), diag.get('wall', 0),
           diag.get('thin', 0), diag.get('off', 0)),
        '- 没有证据块就没有可引用的出处。程序不会让模型在无材料时硬写报告 —— '
        '那只会生成编造；本次「引用编号校验」因此不适用。',
        '',
        '> 建议：换一个更具体的说法再试，或配置更多搜索源（双击【工具_配搜索源.cmd】）。',
    ]
    return '\n'.join(parts)


# ==========================================================
# 治理层之一（第 8 格）：冲突检测 —— 两个来源打架不许模型偷偷选一个
# ==========================================================
def dedup_conflicts(conflicts):
    """同一个指标只留【最可疑的那一对】。

    ★ 为什么必须收敛：政策/报表类文本里数字密集，
      "2026年""10%""3万元"这类词在十几句话里反复出现，两两一比就炸出几百条假警报
      （2026-10-31 实测：一次报了 405 处）。
      几百条警报 = 等于没有警报 —— 真正要紧的那条会被淹得找不着。
      所以按【指标 + 单位】归堆，每堆只留相似度最高的那一对。"""
    best, seen_pair = {}, set()
    for a, b, sim in conflicts:
        # ① 完全一样的"这一对材料"只算一次（同一对证据里可能有好几个不同数字）
        pk = (a['sid'], b['sid'])
        if pk in seen_pair:
            continue
        seen_pair.add(pk)
        # ② 再按【指标 + 单位】归堆，每堆只留相似度最高的一对
        k = '%s|%s' % (a.get('label') or '', a.get('unit') or '')
        if k.strip('|') == '':                 # 连指标名都没有的裸数字，
            k = (a.get('sent') or '')[:24]     # 就拿句子开头当它的归类
        if k not in best or sim > best[k][2]:
            best[k] = (a, b, sim)
    return sorted(best.values(), key=lambda x: -x[2])


def check_conflicts(blocks):
    """找出"同一个指标、数字不一样"的成对主张。

    ★ 企业级要点：这里【不问人】。
      第 8 格教学脚本里是会当场问您拍板的（ask_human），
      但主入口要能无人值守地跑（以后做定时自动跑），input() 会把程序卡死。
      所以这里的做法是：只负责【挑出来 + 存档】，等人回头看报告时再拍板。
      —— 绝不偷偷替业务方选一个，也不假装没看见。"""
    claims = CF.extract_claims(blocks)
    raw = CF.find_conflicts(claims)      # 第 8 格原始输出
    conflicts = dedup_conflicts(raw)     # 生产层收敛：每个指标只留最可疑的一对
    decisions = CF.load_decisions()

    settled, todo = [], []
    for a, b, sim in conflicts:
        k = CF.conflict_key(a, b)
        (settled if k in decisions else todo).append((a, b, sim, k))
    return conflicts, settled, todo, len(claims), len(raw)


def conflict_md(conflicts, decisions, todo):
    """把冲突写成报告里的一节。没裁决的必须原样摆出来，两个说法都写"""
    if not conflicts:
        return '这次没发现两个来源打架的地方。\n'
    # 2026-10-31 踩到的坑：政策类文本里数字极多，一次能报出 691 处"冲突"。
    # 全塞进报告 = 用噪音淹没人。真实做法是【只报最可疑的前几条 + 说清总数】，
    # 并坦白告诉业务方"数量异常时多半是检测器在误报，请抽查"。
    n_show = 6
    # ★ 2026-11-02 调低：纯数字比对在报表/政策类文本里天然容易误报，
    #   实测一次报 6 处、抽查全是假警报。5 处以上就主动提醒"多半是误报，请抽查"，
    #   别让一堆假冲突装成严谨。
    too_many = len(conflicts) >= 5
    lines = ['> 以下每条都是**两个不同来源**在同一个指标上数字不一致。',
             '> 程序不会替您选一个 —— 没有出处支撑的选择，就是编。\n']
    if too_many:
        lines.append('> ⚠ 本次共报出 **%d 处**，数量偏多。政策/报表类文本里数字密集，'
                     '这种时候大概率是检测器在误报。下面只列最可疑的 %d 处，'
                     '建议**抽查验证**，别尽信。\n' % (len(conflicts), n_show))
    for i, (a, b, sim) in enumerate(conflicts[:n_show], 1):
        k = CF.conflict_key(a, b)
        d = decisions.get(k, {})
        tag = '已裁决' if k in decisions else '**待拍板**'
        lines.append('**冲突 %d**（相似度 %.0f%%，%s）' % (i, sim * 100, tag))
        lines.append('- [%s] %s' % (a['sid'], a['sent'][:120]))
        lines.append('- [%s] %s' % (b['sid'], b['sent'][:120]))
        lines.append('- 裁决：%s\n' % d.get('label', '尚未裁决'))
    if len(conflicts) > n_show:
        lines.append('（还有 %d 处未列出，完整清单在 decisions.json）\n'
                     % (len(conflicts) - n_show))
    return '\n'.join(lines)


# ==========================================================
# 交付层：存报告 + 记任务
# ==========================================================
def load_index():
    if not os.path.exists(INDEX):
        return []
    try:
        with open(INDEX, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return []          # 文件坏了就当空清单，不能让整个程序起不来


def save_task(task_id, question, out, materials, secs_total, cf=None, rewrite=0, money=None):
    """报告写进 tasks/任务号.md，任务记进 index.json

    cf = (conflicts, settled, todo)：第 8 格查出来的"来源打架"清单
    rewrite = 被校验打回重写过几次（记进清单，面试时这是"质量闭环"的证据）
    money = 第 4 步记的账（cost / cost_est / budget / budget_hit / usages）"""
    os.makedirs(TASKS, exist_ok=True)

    md = C.render_md(out['report'], out['blocks'], question, out.get('warnings'))
    if cf:
        conflicts, decisions, todo = cf
        md += '\n\n---\n\n## 来源打架的地方（第 8 格 · 冲突检测）\n\n'
        md += conflict_md(conflicts, decisions, todo)
    md_path = os.path.join(TASKS, task_id + '.md')
    with open(md_path, 'w', encoding='utf-8') as f:
        f.write(md)

    rec = {
        'task_id': task_id,
        'question': question,
        'finished': time.strftime('%Y-%m-%d %H:%M:%S'),
        'secs': round(secs_total, 1),
        'materials': len(materials),
        'blocks': len(out['blocks']),
        'cites': out['res']['total_cites'],
        'bad': len(out['res']['bad_ids']),
        'naked': len(out['res']['naked']),
        'weak': len(out['res']['weak']),
        'tin': out['usage'].get('in', 0),
        'tout': out['usage'].get('out', 0),
        'report_file': 'tasks/%s.md' % task_id,
        'warnings': len(out.get('warnings') or []),
        'signals': out.get('signals') or {},
        'rewrite': rewrite,
    }
    if cf:
        rec['conflicts'] = len(cf[0])
        rec['settled'] = len(cf[1])
        rec['todo'] = len(cf[2])
    if money:
        # ★ 以前 tin/tout 只记最后一稿 —— 打回重写那一稿的 token 直接蒸发。
        #   现在把每一稿的 token 累加，账才对得上。
        us = money.get('usages') or []
        if us:
            rec['tin'] = sum(u.get('in', 0) for u in us)
            rec['tout'] = sum(u.get('out', 0) for u in us)
        rec.update(money)          # ★ 第 4 步：账跟在任务记录上，`--list` / `--cost` 才查得到
    idx = load_index()
    idx.append(rec)
    with open(INDEX, 'w', encoding='utf-8') as f:
        json.dump(idx, f, ensure_ascii=False, indent=2)
    return md_path, rec


# ==========================================================
# 日志：不只打在屏幕上，也写进文件（企业级要能事后翻账）
# ==========================================================
def log_line(task_id, text):
    os.makedirs(LOGS, exist_ok=True)
    path = os.path.join(LOGS, task_id + '.log')
    with open(path, 'a', encoding='utf-8') as f:
        f.write('[%s] %s\n' % (time.strftime('%H:%M:%S'), text))
    print(text)


# ==========================================================
# 历史任务清单（企业级要能翻旧账）
# ==========================================================
def show_tasks():
    idx = load_index()
    print('=' * 78)
    print(' 跑过的任务（共 %d 条）' % len(idx))
    print('=' * 78)
    if not idx:
        print(' 还没跑过。双击【Veritas_问一个问题.cmd】先跑一条。')
        return
    print(' %-16s %-22s %4s %4s %4s %7s %8s %s'
          % ('任务号', '问题', '材料', '引用', '编造', '耗时', '花费', '报告文件'))
    print(' ' + '-' * 92)
    for r in idx:
        q = r['question']
        if len(q) > 20:
            q = q[:18] + '…'
        c = rec_est(r)
        ctext = ('¥%.4f' % c) if c > 0 else '—'
        print(' %-16s %-22s %4d %4d %4d %6.1fs %8s %s'
              % (r['task_id'], q, r['materials'], r['cites'],
                 r['bad'], r['secs'], ctext, r['report_file']))
    print('\n 提示：花费 = 预算占用（含检索层估算；第 4 步之前的老任务按 token 折算）。看总账：--cost')


def show_cost():
    """★ 第 4 步：总账。跑了多少任务、烧了多少钱、今天花了多少、平均一条多少。

    为什么要有这一屏：单个任务 ¥0.007 没人有感觉，
    "今天 ¥0.14 / 这个月 ¥1.83 / 平均一条 ¥0.0063" 才有感觉 —— 这才是成本管理的起点。"""
    idx = load_index()
    print('=' * 66)
    print(' 求真 Veritas · 成本总账')
    print('=' * 66)
    if not idx:
        print(' 还没跑过任务 —— 没有账可算。')
        return
    known = [r for r in idx if isinstance(r.get('cost_est'), (int, float))]
    total = sum(rec_est(r) for r in idx)
    real = sum(rec_cost(r) for r in idx)
    tin = sum(r.get('tin') or 0 for r in idx)
    tout = sum(r.get('tout') or 0 for r in idx)
    today = spent_today()
    print(' 任务总数 ：%d 条（其中 %d 条是第 4 步之后跑的，带预算记录）' % (len(idx), len(known)))
    print(' token    ：入 %s / 出 %s' % (format(tin, ','), format(tout, ',')))
    print(' 可核实花费：¥%.4f（有 token 数的都算进来了，含老任务）' % real)
    print(' 预算占用 ：¥%.4f（新任务全是实测；老任务当时没记用量，按每次 ¥%.4f 补估）'
          % (total, EST_RESEARCH_COST))
    print(' 今日已花 ：¥%.4f / 提示线 ¥%.4f %s'
          % (today, DAILY_BUDGET, '⚠ 已超，注意' if today > DAILY_BUDGET else '✓'))
    print(' 平均一条 ：¥%.4f（按全部 %d 条算）' % (total / len(idx), len(idx)))
    hit = [r for r in idx if r.get('budget_hit')]
    if hit:
        print('\n 撞过预算闸的任务：%d 条' % len(hit))
        for r in hit[-5:]:
            print('   %s  %s' % (r['task_id'], r['budget_hit']))
    print('\n 单价来源：阿里云百炼 qwen-plus ≤128K 档，入 ¥0.8 / 出 ¥2.0 每百万 token')
    print(' 说明：检索层（拆子问题 + embedding）自 2026-11-08 起按接口返回的 usage 实测记账；')
    print('       只有"规则版拆问题 + 向量不可用"时才退回每次 ¥%.4f 估算。' % EST_RESEARCH_COST)


# ==========================================================
# 开工前先看看：材料能从哪儿来（可观测性 —— 跑之前就知道走哪条路）
# ==========================================================
def show_sources():
    has = []
    for name, k in [('博查(中文最强)', 'BOCHA_API_KEY'),
                    ('Tavily', 'TAVILY_API_KEY'),
                    ('Brave', 'BRAVE_API_KEY')]:
        v = SH.key_of(k)
        has.append('✔ %s' % name if v else '✘ %s（没配）' % name)
    print(' 材料来源：%s' % ' ｜ '.join(has))
    if not any(SH.key_of(k) for k in ('BOCHA_API_KEY', 'TAVILY_API_KEY', 'BRAVE_API_KEY')):
        print(' ⚠ 一个搜索 API 都没配 → 只能爬搜索引擎兜底，'
              '而搜索引擎随时会返回答非所问的结果或把我们拒之门外。')
        print('   想让它真能用：双击【工具_配搜索源.cmd】（免费的，一分钟的事）')


# ==========================================================
# 状态机（主线第 3 步：把第 9/10 格挂进主入口）
# ==========================================================
#
#   research ──→ write ──→ verify ──(硬伤>0 且重写<2)──→ write（带问题清单）
#      │                       │
#      │（0 篇材料）            │（否则）
#      ▼                       ▼
#   deliver ←──────────── conflicts
#
# ★ 节点全部调用本文件上面已有的函数，一行逻辑都不重新实现
#   （教学与生产同一批函数 —— 才不会"教的一套、跑的一套"）。
# ★ 存盘复用第 10 格手写的 save/load：每走一步抄一份到 veritas_tasks.db。
#   进程崩了、机器关了，下次双击【Veritas_接着上次跑.cmd】从断点接上，
#   做过的步骤（检索/调模型）一律不重做 —— 那是真金白银。
# ★ 为什么不装 LangGraph 官方 SqliteSaver：要额外装包，而且第 10 格
#   手写的存盘函数已经过真进程 A/B 验证。看懂了再用 —— 这里直接用自己写的。

def fresh_state(task_id, question, facets, workers, budget=DEFAULT_BUDGET):
    """造一张全新的任务卡片（第 9 格的"病历本"，生产版）

    ★ 钱也要记在卡片上（cost / cost_est / budget）：
      续跑时进程是新的，内存空空 —— 钱只能从卡片里读回来，否则续跑等于重新开始烧。"""
    return {'task_id': task_id, 'question': question,
            'facets': facets, 'workers': workers,
            'subs': [], 'materials': [], 'secs_search': 0.0, 'secs_write': 0.0,
            'diag': {}, 'out': None, 'vres': {}, 'rewrite': 0,
            'fix_note': None, 'route': '', 'cf': None, 'rec': None, 'log': [],
            # ↓ 第 4 步：成本闸
            'cost': 0.0,          # 可核实的真实花费（只算拿得到 token 数的调用）
            'cost_est': 0.0,      # 计入预算的估算总额（真实 + 检索层估算）
            'budget': budget,     # 本任务天花板
            'budget_hit': '',     # 撞了哪道闸（空 = 没撞）
            'usages': []}         # 每次写作的原始 token（打回重写那一稿的钱不再被吞）


def st_research(state):
    """节点 1：检索层。0 篇材料不撂挑子 —— 备好「未确认」报告直接奔交付。"""
    q = state['question']
    print(' 【检索层】拆问题 → 并行抓 → 洗正文 → 去重')
    materials, subs, secs = research(q, n_facet=state['facets'], workers=state['workers'])
    print('   → 拿到 %d 篇材料，用时 %.1f 秒' % (len(materials), secs))
    log_line(state['task_id'], '检索完成：%d 篇材料，%.1f 秒' % (len(materials), secs))
    # ★ 第 4 步：检索层也调模型（拆子问题 + embedding），现在按【实测 token】记账。
    #   历史：2026-11-08 之前这里是按 ¥0.003/次 拍脑袋估的，理由写成"接口不给 token"，
    #   这是错的 —— 实测两个接口都返回 usage，是我们没读。已改成真数。
    lu = dict(LAST_USAGE or {})
    if lu.get('measured'):
        # ★ 两种模型两个价：拆问题用 qwen-plus（入/出分别计价），向量只算输入
        r_cost = (cost_of(lu.get('plan_in', 0), lu.get('plan_out', 0))
                  + (lu.get('embed_tokens', 0) or 0) / 1000.0 * EMB_PRICE_PER_1K)
        print('   → 检索层实测：拆问题 入%d/出%d + 向量 %d token（%d 次调用，缓存命中 %d 条）≈ ¥%.4f'
              % (lu.get('plan_in', 0), lu.get('plan_out', 0), lu.get('embed_tokens', 0),
                 lu.get('embed_calls', 0), SH.METER['hit_texts'], r_cost))
        r_usages = [dict(lu, stage='research')]
    else:
        # 一个数都没拿到（规则版 + 向量服务挂了）→ 只能退回估算，并在日志里写明
        r_cost = EST_RESEARCH_COST
        r_usages = []
        print('   → 检索层用量拿不到（规则版拆问题 + 向量不可用）→ 按 ¥%.4f 估算'
              % EST_RESEARCH_COST)
    log_line(state['task_id'], '检索层成本：¥%.4f（%s）'
             % (r_cost, '实测' if lu.get('measured') else '估算'))

    upd = {'subs': subs, 'materials': materials, 'secs_search': secs,
           'diag': dict(LAST_DIAG),
           'cost': (state.get('cost') or 0.0) + r_cost,
           'cost_est': (state.get('cost_est') or 0.0) + r_cost,
           'usages': (state.get('usages') or []) + r_usages,
           'log': state['log'] + ['检索：%d 篇材料，%.1f 秒' % (len(materials), secs)]}
    if not materials:
        # ★ zero-result fallback：照样交付一份明确的「未确认」报告，把失败原因摆出来
        print('\n ⚠ 检索层 0 篇可用材料 → 仍出一份明确的「未确认」报告（不撂挑子）')
        rep = empty_answer(q, LAST_DIAG)
        upd['out'] = {'report': rep, 'blocks': [],
                      'res': {'total_cites': 0, 'bad_ids': [], 'naked': [],
                              'weak': [], 'cited': []},
                      'usage': {'in': 0, 'out': 0}, 'secs': 0.0,
                      'warnings': [], 'signals': {'hosts': 0, 'hits': 0, 'sim': None}}
        log_line(state['task_id'], '检索 0 篇 → 出未确认报告')
    return upd


def st_write(state):
    """节点 2：推理层。被校验打回时，fix_note 里带着上一稿的问题清单。"""
    fix = state.get('fix_note')
    print('\n 【推理层】切证据 → 模型写 → 程序查%s'
          % ('（第 %d 次重写，带问题清单）' % (state['rewrite'] + 1) if fix else ''))
    tok0 = SH.METER['tokens']          # ★ 这一步里"证据相似度"会调向量，也要算钱
    hit0 = SH.METER['hit_texts']       # 缓存命中数（算本步增量，别拿累计的数糊弄人）
    out = write_report(state['question'], state['materials'], fix_note=fix)
    if out is None:
        raise RuntimeError('模型没写出东西 —— 双击【工具_检查大模型连接.cmd】看看')
    res = dict(out['res'])
    res['cited'] = sorted(res.get('cited') or [])   # set → list，才能存盘
    out = dict(out, res=res)
    print('   → 报告 %d 字，引用 %d 处，用时 %.1f 秒'
          % (len(out['report']), res['total_cites'], out['secs']))
    log_line(state['task_id'], '报告完成：%d 字，%d 处引用%s'
             % (len(out['report']), res['total_cites'], '（重写）' if fix else ''))
    # ★ 第 4 步：这一稿花掉多少，当场记进卡片
    #   —— 以前只留 out['usage']（最后一稿），打回重写那一稿的钱被吞掉，账面比实际少。
    u = out.get('usage') or {'in': 0, 'out': 0}
    emb = SH.METER['tokens'] - tok0          # 本步"证据相似度"用掉的向量 token
    add = cost_of(u.get('in') or 0, u.get('out') or 0) + emb / 1000.0 * EMB_PRICE_PER_1K
    spent = (state.get('cost') or 0.0) + add
    print('   → 这一稿花了 ¥%.4f（模型 入%d/出%d + 向量 %d token，命中缓存 %d 条；本任务累计 ¥%.4f / 预算 ¥%.4f）'
          % (add, u.get('in') or 0, u.get('out') or 0, emb, SH.METER['hit_texts'] - hit0, spent,
             state.get('budget') or DEFAULT_BUDGET))
    log_line(state['task_id'], '成本：本稿 ¥%.4f，本任务累计 ¥%.4f' % (add, spent))
    return {'out': out, 'vres': res,
            'secs_write': (state.get('secs_write') or 0) + out['secs'],
            # ★ 带上问题清单的这次才算"重写"（第 9 格死循环教训：不 +1 会被一直打回）
            'rewrite': (state.get('rewrite') or 0) + (1 if fix else 0),
            'fix_note': None,
            'cost': spent,
            'cost_est': (state.get('cost_est') or 0.0) + add,
            'usages': (state.get('usages') or []) + [{'in': (u.get('in') or 0) + emb,
                                                      'out': u.get('out') or 0,
                                                      'stage': 'write'}],
            'log': state['log'] + ['写报告：%d 字，引用 %d 处%s'
                                   % (len(out['report']), res['total_cites'],
                                      '，第 %d 次重写' % (state['rewrite'] + 1) if fix else '')]}


def st_verify(state):
    """节点 3：纯程序路由判断，不调模型（查撒谎 write_report 里已经做过了）。
    这里只干一件事：看硬伤数，决定【放行】还是【打回重写】—— 第 9 格条件边同款。"""
    res = state['vres']
    # 编造引用 + 裸结论 = 硬伤。
    # ★ 2026-11-09：「口径句占比超限」也算一处硬伤 —— 否则模型给每句话加「口径：」
    #   就能零引用通关，把"声明式口径"变成万能后门。
    abuse = 1 if res.get('meta_abuse') else 0
    trunc = 1 if res.get('truncated') else 0
    hard = len(res['bad_ids']) + len(res['naked']) + abuse + trunc
    done = state.get('rewrite') or 0
    print('\n 【校验】引用 %d 处 / 编造 %d / 裸结论 %d / 张冠李戴 %d（只提示）'
          % (res['total_cites'], len(res['bad_ids']), len(res['naked']), len(res['weak'])))
    if res.get('truncated'):
        print('          ⚠ 报告末尾被截断（最后一句没写完）→ 计入硬伤，要求重写')
    if res.get('meta') or abuse:
        print('          口径句 %d 条，占断言+口径的 %.0f%%%s'
              % (len(res['meta']), res.get('meta_ratio', 0) * 100,
                 '  ⚠ 超 45% 判不合格' if abuse else ''))
    if hard > 0 and done < MAX_REWRITE:
        # ★ 第 4 步·第二道闸：打回重写 = 再花一次钱，动手前先问钱包
        spent = state.get('cost') or 0.0
        budget = state.get('budget') or DEFAULT_BUDGET
        if spent + EST_WRITE_COST > budget:
            print('   [预算] 再写一稿约 ¥%.4f，累计 ¥%.4f 会顶破预算 ¥%.4f'
                  % (EST_WRITE_COST, spent + EST_WRITE_COST, budget))
            print('          → 不打回重写，带伤出稿（报告里会如实标出这 %d 处硬伤）' % hard)
            log_line(state['task_id'],
                     '预算触顶：放弃第 %d 次重写（累计 ¥%.4f / 预算 ¥%.4f），带伤出稿'
                     % (done + 1, spent, budget))
            return {'route': 'conflicts', 'budget_hit': '重写超预算(%.4f/%.4f)' % (spent, budget),
                    'log': state['log'] + ['预算触顶：不打回，带伤出稿']}
        note = C.problems_text(res, len(state['out']['blocks']))
        print('   [路由] 有 %d 处硬伤，且重写 %d/%d 次 → 打回【写】' % (hard, done, MAX_REWRITE))
        # ★ 2026-11-09 补的可观测性：以前日志只记"2 处硬伤"，事后根本查不出是哪两句 ——
        #   周报上看到"重写 1 次"，人一定会问"为什么重写"。现在把【原因】也写进日志。
        log_line(state['task_id'], '校验：%d 处硬伤（编造编号 %d / 裸结论 %d）→ 打回重写（%d/%d）'
                 % (hard, len(res['bad_ids']), len(res['naked']), done, MAX_REWRITE))
        if res['bad_ids']:
            log_line(state['task_id'], '   编造的编号：%s' % '、'.join(res['bad_ids'][:6]))
        for s in res['naked'][:3]:
            log_line(state['task_id'], '   没出处的结论：%s' % s.strip()[:60])
        # ★ 2026-11-09：以前 payload 里只留"1 处硬伤"这种没头没脑的一句，
        #   事后想知道"为什么重写"只能去翻屏幕。现在把三类硬伤分开记。
        return {'fix_note': note, 'route': 'write',
                'log': state['log'] + ['校验：%d 处硬伤（编造 %d / 裸结论 %d / 口径滥用 %d）→ 打回'
                                       % (hard, len(res['bad_ids']), len(res['naked']), abuse)]}
    if hard > 0:
        print('   [路由] 重写次数用完了（%d 次）→ 带伤出稿，质检行会如实标出来' % MAX_REWRITE)
    else:
        print('   [路由] 没硬伤 → 往下走')
    return {'route': 'conflicts',
            'log': state['log'] + ['校验：硬伤 %d 处 → 放行' % hard]}


def st_conflicts(state):
    """节点 4：治理层（第 8 格）。冲突检测是加分项，挂了不赔进整份报告。"""
    print('\n 【治理层】查有没有两个来源在打架')
    out = state['out']
    try:
        conflicts, settled, todo, n_claims, n_raw = check_conflicts(out['blocks'])
        cf = (conflicts, CF.load_decisions(), todo)
        print('   → 从 %d 块证据里抽出 %d 条带数字的说法' % (len(out['blocks']), n_claims))
        if n_raw != len(conflicts):
            print('     原始疑似打架 %d 处 → 按指标收敛后 %d 处（同一指标只留最可疑的一对）'
                  % (n_raw, len(conflicts)))
        else:
            print('     其中 %d 处互相打架' % len(conflicts))
        print('     （已拍板 %d / 待拍板 %d）' % (len(settled), len(todo)))
        if todo:
            show = min(len(todo), 6)
            print('   ⚠ 这 %d 处程序不敢替您选 —— 已在报告里列出最可疑的 %d 处，等您拍板'
                  % (len(todo), show))
        log_line(state['task_id'], '冲突检测：%d 处（待拍板 %d）' % (len(conflicts), len(todo)))
        return {'cf': cf,
                'log': state['log'] + ['冲突检测：%d 处' % len(conflicts)]}
    except Exception as e:
        print('   （冲突检测这一步出错了：%s，不影响报告）' % type(e).__name__)
        return {'cf': None, 'log': state['log'] + ['冲突检测：出错跳过']}


def st_deliver(state):
    """节点 5：交付。存报告 + 记任务 + 打印质检和成本。"""
    out = state['out']
    # ★ 耗时按各阶段累加，不用墙钟 —— 续跑可能隔了一夜，墙钟没意义
    secs_total = (state.get('secs_search') or 0) + (state.get('secs_write') or 0)
    money = {'cost': round(state.get('cost') or 0.0, 6),
             'cost_est': round(state.get('cost_est') or 0.0, 6),
             'budget': state.get('budget') or DEFAULT_BUDGET,
             'budget_hit': state.get('budget_hit') or '',
             'usages': state.get('usages') or []}
    md_path, rec = save_task(state['task_id'], state['question'], out,
                             state['materials'], secs_total, state.get('cf'),
                             rewrite=state.get('rewrite') or 0, money=money)

    cost = money['cost']            # ★ 多稿累加的真实花费（以前取最后一稿，会少算）
    cost_est = money['cost_est']
    budget = money['budget']
    budget_hit = money['budget_hit']

    print('\n' + '=' * 66)
    print(' 质检报告（程序查的，不是模型自查）')
    print('=' * 66)
    print('   编造的引用   ：%d 处 %s' % (rec['bad'], '✓' if rec['bad'] == 0 else '✗ 有编造！'))
    print('   没出处的结论 ：%d 条 %s' % (rec['naked'], '✓' if rec['naked'] == 0 else '⚠'))
    print('   疑似张冠李戴 ：%d 条（只提示，不判死）' % rec['weak'])
    print('   结论段校验   ：%d 条提示（只提示，不改结论）' % rec['warnings'])
    sig = rec.get('signals') or {}
    if sig:
        print('   证据信号     ：%d 个独立站点 / 实体命中 %d 篇 / 最像 %s'
              % (sig.get('hosts', 0), sig.get('hits', 0),
                 ('%.2f' % sig['sim']) if sig.get('sim') is not None else '没算出来'))
    if state.get('cf'):
        print('   来源打架     ：%d 处（待拍板 %d 处）' % (rec['conflicts'], rec['todo']))
    if rec.get('rewrite'):
        print('   打回重写     ：%d 次（校验发现硬伤后模型重写过 —— 质量闭环的证据）' % rec['rewrite'])

    print('\n' + '=' * 66)
    print(' 这一趟花了多少（预算闸 · 第 4 步）')
    print('=' * 66)
    print('   总耗时 %.1f 秒（检索 %.1f / 写作 %.1f）'
          % (secs_total, state.get('secs_search') or 0, state.get('secs_write') or 0))
    print('   token：入 %d / 出 %d（写作 %d 稿，已含打回重写；检索层另计）'
          % (rec['tin'], rec['tout'], (state.get('rewrite') or 0) + 1))
    print('   可核实花费 ：¥%.4f（有 token 数、按官方单价算）' % cost)
    print('   预算占用   ：¥%.4f（检索层已按实测 usage 计入，不再是拍脑袋的估数）' % cost_est)
    if budget_hit:
        print('   ✗ 预算触顶 ：%s' % budget_hit)
        print('      → 这一版是预算内能给出的最好结果；要更完整就加预算重跑：')
        print('        python run_veritas.py "<同一个问题>" --budget %.2f'
              % max(budget * 3, 0.10))
    else:
        print('   预算       ：¥%.4f，还剩 ¥%.4f ✓' % (budget, budget - cost_est))

    print('\n 报告写到：%s' % md_path)
    print(' 任务已记进：%s（现在共 %d 条）' % (INDEX, len(load_index())))
    log_line(state['task_id'], '任务完成：%.1f 秒，¥%.4f' % (secs_total, cost))
    return {'rec': rec, 'log': state['log'] + ['交付：%s' % os.path.basename(md_path)]}


def next_step(step, state):
    """走完这一步，下一步去哪（第 9 格是连线连出来的，这里写成一张表 —— 第 10 格同款）"""
    if step == 'research':
        return 'deliver' if state.get('out') else 'write'   # 0 材料 → 兜底报告直接交付
    if step == 'write':
        return 'verify'
    if step == 'verify':
        return state.get('route') or 'conflicts'            # ★ 那条"回头"的线，在这儿
    if step == 'conflicts':
        return 'deliver'
    return 'DONE'


def run_graph(step, state, crash_after=None):
    """执行器：跟第 10 格同一个 pattern —— 每走一步，抄一份到硬盘。"""
    tid = state['task_id']
    nodes = {'research': st_research, 'write': st_write, 'verify': st_verify,
             'conflicts': st_conflicts, 'deliver': st_deliver}
    steps = 0
    while step != 'DONE':
        steps += 1
        if steps > MAX_STEPS:                       # ★ 步数硬上限（死循环保险）
            raise RuntimeError('跑超了 %d 步，强制停下' % MAX_STEPS)
        why = budget_gate(step, state)              # ★ 第 4 步：花钱的步骤，动手前先问钱包
        if why:
            state.update(bail_out(state, why))
            CK.save(tid, 'deliver', state, path=STATE_DB, drop=())
            step = 'deliver'
            continue
        state.update(nodes[step](state))            # 执行这一步（干活）
        nxt = next_step(step, state)                # 下一步去哪
        CK.save(tid, nxt, state, path=STATE_DB, drop=())   # ★★ 全存：materials 也跟着卡片走
        if crash_after and step == crash_after:     # 测试钩子：存完盘才崩，所以能续
            print('\n  💥 测试钩子：刚做完【%s】就崩了（进程真的退出，退出码 1）。' % step)
            print('     存档已落盘 → 双击【Veritas_接着上次跑.cmd】从断点接着跑。')
            sys.stdout.flush()
            sys.exit(1)
        step = nxt
    return state


# ==========================================================
# 主流程
# ==========================================================
def main():
    if '--list' in sys.argv:
        show_tasks()
        return
    if '--cost' in sys.argv:
        show_cost()
        return
    if '--eval' in sys.argv:
        # 第 7 格：跑评测集给整个系统打分。
        # 延迟 import 是为了不和 step7 形成循环导入（step7 反过来要用本文件的函数）。
        sys.argv = [sys.argv[0]] + [a for a in sys.argv[1:] if a != '--eval']
        import step7_eval
        step7_eval.main()
        return
    if '--runs' in sys.argv:
        # 看看生产存档：每个任务一张卡片，崩了能从断点续跑
        print('=' * 66)
        print(' 求真 Veritas · 任务存档（每走一步存一次）')
        print('=' * 66)
        CK.show_db(STATE_DB)
        return

    print('=' * 66)
    print(' 求真 Veritas · 一体化入口')
    print('=' * 66)

    # ① 参数解析：位置参数 = 问题；--resume 续跑；--facets/--workers 参数化；
    #    --budget 本任务预算（元）；--crash-after 测试钩子（验证断点续跑用，正常跑别加）
    resume = '--resume' in sys.argv
    crash_after = None
    facets, workers = N_FACET, WORKERS
    budget = DEFAULT_BUDGET
    pos = []
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        a = args[i]
        if a in ('--facets', '--workers', '--crash-after', '--budget') and i + 1 < len(args):
            v = args[i + 1]
            i += 2
            if a == '--facets':
                facets = int(v)
            elif a == '--workers':
                workers = int(v)
            elif a == '--budget':
                budget = float(v)
            else:
                crash_after = v
        elif a.startswith('--'):
            i += 1
        else:
            pos.append(a)
            i += 1

    if not P.find_key():
        print('\n ✗ 没找到大模型 key —— 双击【工具_配置大模型key.cmd】配一下')
        sys.exit(2)      # ★ 退出码分开：1 = 任务出错 / 2 = 环境没配好（运维一眼能分清）

    # ② 拿状态：续跑 → 从硬盘读；新任务 → 造新卡片
    if resume:
        tid = CK.latest_unfinished(STATE_DB)
        if not tid:
            print('\n 没有半成品任务 —— 所有任务都跑完了。')
            print(' 想开新的：双击【Veritas_问一个问题.cmd】')
            return
        step, state = CK.load(tid, STATE_DB)
        task_id = tid
        print('\n 本次运行的进程号 PID = %d（全新进程，内存空空如也）' % os.getpid())
        print(' ★ 从硬盘读到任务 %s 的存档：上次停在【%s】' % (task_id, step))
        print('   已检索 %d 篇材料 / 报告 %d 字 / 已重写 %d 次'
              % (len(state.get('materials') or []),
                 len((state.get('out') or {}).get('report') or ''),
                 state.get('rewrite') or 0))
        print('   → 从断点接着跑，做过的不重做（检索和模型调用都是真金白银）')
        print(' 问题：%s' % state['question'])
        # ★ 旧存档（第 4 步之前的）没有这些字段 —— 补默认值，别让老任务跑不起来
        state.setdefault('budget', DEFAULT_BUDGET)
        state.setdefault('cost', 0.0)
        state.setdefault('cost_est', state.get('cost') or 0.0)
        state.setdefault('budget_hit', '')
        state.setdefault('usages', [])
        if '--budget' in sys.argv:                  # 续跑时允许临时加预算
            state['budget'] = budget
        print(' 预算：¥%.4f（已花 ¥%.4f）'
              % (state['budget'], state.get('cost_est') or 0.0))
        log_line(task_id, '断点续跑：从【%s】接上（PID %d，预算 ¥%.4f）'
                 % (step, os.getpid(), state['budget']))
    else:
        question = ' '.join(pos).strip()
        if not question:
            print()
            question = input(' 你想研究什么？（打字后回车）\n > ').strip()
        if not question:
            print(' ✗ 没输入问题，退出')
            return
        task_id = time.strftime('%Y%m%d-%H%M%S')
        print('\n 任务号：%s' % task_id)
        print(' 问题：%s' % question)
        if facets != N_FACET or workers != WORKERS:
            print(' 参数：拆 %d 个子问题 / 并发 %d（命令行临时指定）' % (facets, workers))
        print(' 预算：¥%.4f（超了就停，不会闷头烧钱；想调大：--budget 0.30）' % budget)
        # ★ 第 4 步·第三道闸：日提醒线。只提醒、不硬拦 ——
        #   为什么不做硬拦：单人本地使用，"今天额度用完就不许研究"太容易误伤正常需求；
        #   真正会失控的是"单个任务停不下来"，那个由任务级预算硬拦。两个闸各管一件事。
        today = spent_today()
        if today >= DAILY_BUDGET:
            print(' ⚠ 今天已经花了 ¥%.4f（提示线 ¥%.4f）—— 别忘了看一眼总账：--cost'
                  % (today, DAILY_BUDGET))
        show_sources()
        print()
        log_line(task_id, '任务开始：%s（预算 ¥%.4f）' % (question, budget))
        state = fresh_state(task_id, question, facets, workers, budget=budget)
        step = 'research'

    # ③ 跑状态机。中途出错也不怕：存档停在最后完成的一步，修好后续跑
    try:
        run_graph(step, state, crash_after=crash_after)
    except Exception as e:
        print('\n ✗ 任务中断：%s' % e)
        print('   已存盘到出错前最后完成的一步 —— 修好问题后双击【Veritas_接着上次跑.cmd】')
        print('   接着跑，做过的（检索/调模型）不会重做。')
        log_line(task_id, '出错中断：%s' % e)
        # ★★ 2026-11-08 第 11 格修的真 bug：以前这里 return，退出码 = 0。
        #   退出码 0 的意思是"一切顺利" —— 定时任务和任何脚本都会把"挂了"当"成功"，
        #   于是没人知道今天白跑了。无人值守的第一前提：失败必须能被机器看见。
        sys.exit(1)

    print('\n ▶ 想看跑过哪些任务：双击【Veritas_查历史任务.cmd】')


if __name__ == '__main__':
    main()
