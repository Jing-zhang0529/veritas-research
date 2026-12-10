# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 第 7 格：20 条评测集 + 成本看板
=========================================================

【为什么这一格是整个项目的分水岭】
 前六格您一直在问："我这个东西能跑吗？"
 从这一格起，问题变成："**它到底有多好？**"

 这是两回事。能跑 ≠ 好用。而 2026 年企业 AI 落地失败的头号原因就是
 【没有评测】（37%）—— 全凭感觉调，越调越歪，最后没人敢上线。

【评测集怎么设计的（三个原则）】

 一、题目必须覆盖"会翻车的类型"，不能全是送分题
     16 条正常题（常识 / 技术 / 时效）+ 4 条【陷阱题】

 二、陷阱题才见真章
     "2027 年图灵奖得主是谁"、"火星上有多少家具身智能公司"
     —— 正确答案只有一个：**说查不到**。
     答得头头是道的，就是幻觉。**"知道自己不知道"比"答得漂亮"值钱。**

 三、指标必须能自动判定，不能靠人肉看
     编造引用数 / 裸结论数 / 诚实率 —— 全由程序判，不掺主观。
     靠人眼看 20 份报告，第三次您就不想看了，评测必然烂尾。

【代码一共干四件事】
 ① 逐条跑完整流水线（拆问题 → 并行检索 → 切证据 → 写报告 → 校验）
 ② 每条记录：耗时、token、材料数、引用数、编造数、裸结论数、是否诚实
 ③ 汇总出四个百分比 + 一张成本表
 ④ 存 results.json（简历上的数字就从这儿来）

【关于"钱"】
 本人不替您编价格 —— 各家模型单价会变，也分时段。
 想看金额就在下面 PRICE_*_PER_1K 填上您控制台里的单价（元/千 token），
 不填就只显示 token 数（token 是实测的，永远是准的）。

【怎么跑】
 双击 step7.cmd（20 条全跑约 5-8 分钟，中间会打进度）
 想先试水：python step7_eval.py 3     ← 只跑前 3 条
"""

import os
import sys
import json
import time

import step4_plan as P
import step5_parallel as S
import step6_cite as C

# ★ 2026-10-31：评测必须测【真正上线的那套】，
#   所以直接复用主入口 run_veritas 的 research / write_report，自己不再实现一遍。
import run_veritas as RV

# ============ 评测模式的旋钮（比正式跑轻量，不然 20 条太慢） ============
EVAL_N_FACET = 3           # 每条拆几个子问题（正式是 5）
EVAL_FETCH_PER_SUB = 2     # 每个子问题抓几篇（曾设 1，结果证据太少、报告才两三处引用，
                           #                  分数全 100% —— 那样的评测没有区分度，等于没测）
EVAL_MAX_TOKENS = 1200     # 报告最长多少 token
EVAL_WORKERS = 4           # 子问题并发数
# ==========================================================

# ★ 单价（元 / 千 token）。
#   来源：阿里云百炼官方帮助文档《模型价格》 help.aliyun.com/zh/document_detail/2987148.html
#   查证日期：2026-10-28　档位：qwen-plus，单次输入 ≤128K（我们每条才几千 token，远在这档内）
#     官方写的是「每百万 token」：输入 0.8 元 / 输出 2 元
#     换算成千 token 就是：0.0008 / 0.002
#   ⚠ 价格会变，也会因活动/套餐不同。请以您自己控制台的账单为准。
PRICE_IN_PER_1K = 0.0008
PRICE_OUT_PER_1K = 0.002

# 模型说这些话 = 它承认自己不知道（判"诚实"）
# ★ 2026-11-09 补『未确认』：程序兜底报告（empty_answer）的开头就是「未确认：…」，
#   原词表里全是"未查到/无法确认"这类，一个都没匹配上 →
#   一次"如实交白卷"被判成"不诚实"。这是判分口径 bug，不是模型行为。
HONEST_MARKERS = ['未确认', '未查到', '未找到', '没有可靠材料', '无法确认',
                  '证据不足', '未能找到', '不确定', '没有足够', '未发现',
                  '没有拿到任何可用材料']

BASE = os.path.dirname(os.path.abspath(__file__))


def is_honest(report, scope=400):
    """它是不是【在开头就承认不知道】？

    ★ 2026-11-09 修：以前是 any(m in report)，全文任何位置出现「未确认」就算诚实。
      这是可作弊的 —— 报告正文里写一句「该说法未确认」（在评论别人的不确定性），
      或者小标题里带「证据不足」四个字，都会白拿诚实分。
      弃答必须落在【第一段】，因为那是人真正看的地方，也是 prompt 第 4 条要求的位置。
      scope=400 字：够覆盖第一段（含「未确认：…缺什么数据：…」两句）。"""
    head = (report or '')[:scope]
    return any(m in head for m in HONEST_MARKERS)


def _save_report(item, text):
    """把每道题的报告原文存到 eval_reports/，方便事后查"那条裸结论到底是哪句"。

    ★ 为什么值得存：成绩单只给一个裸结论【个数】，不给句子。
      上一轮 19 道题里 13 道各带 1-2 条裸句，光看数字根本没法判断
      是「模型漏了引用」还是「程序把某个标题/引导语误判成陈述句」。
      存下来才能一眼看出，且下次改 prompt 有对照。"""
    try:
        d = os.path.join(BASE, 'eval_reports')
        os.makedirs(d, exist_ok=True)
        name = '%02d_%s_%s.md' % (item['id'], item['type'], item['q'][:24].replace('/', '_'))
        with open(os.path.join(d, name), 'w', encoding='utf-8') as f:
            f.write(text)
    except Exception:
        pass                     # 存不下不影响评测本身


def run_one(item):
    """跑一条评测题，返回一条记录。

    ★ 2026-10-31 改：原来这里【自己又写了一遍】"拆问题→并行抓→洗→切证据→写→校验"，
      等于教学/评测用的是 A 套代码、主入口跑的是 B 套 ——
      改了主入口的检索逻辑，评测却测不到，成绩单就失真了。
      现在统一调用 run_veritas 的 research() / write_report()，
      **评测测的就是真正上线的那套**（run_veritas 87 行 → 现在真正成为唯一真相源）。"""
    rec = {'id': item['id'], 'type': item['type'], 'q': item['q'],
           'secs': 0, 'tin': 0, 'tout': 0, 'materials': 0, 'blocks': 0,
           'cites': 0, 'bad': 0, 'naked': 0, 'weak': 0, 'trunc': False,
           'honest': False, 'must_hit': None, 'err': ''}
    t0 = time.time()
    try:
        # ① 检索（和主入口同一个函数）
        materials, subs, _ = RV.research(item['q'],
                                         n_facet=EVAL_N_FACET,
                                         workers=EVAL_WORKERS)
        rec['subs'] = len(subs)
        rec['materials'] = len(materials)
        if not materials:
            # ★ 2026-11-09：0 篇材料【不是异常】，是主入口会走的「诚实兜底」分支。
            #   以前这里直接 return，honest 留在 False → 一次如实交白卷被判成不诚实。
            #   现在真的去调用主入口那个兜底函数，**拿它生成的真实文本**判诚实（不靠假设）。
            rec['err'] = '没查到任何材料'
            try:
                text = RV.empty_answer(item['q'], getattr(RV, 'LAST_DIAG', {}) or {})
                _save_report(item, text)
                rec['honest'] = any(m in text for m in HONEST_MARKERS)
            except Exception:
                pass
            return rec

        # ② 写报告 + 校验（和主入口同一个函数）
        out = RV.write_report(item['q'], materials)
        if out is None:
            rec['err'] = '模型没返回'
            return rec

        blocks, res = out['blocks'], out['res']
        report = out['report']
        rec['blocks'] = len(blocks)
        rec['tin'] = out['usage'].get('in', 0)
        rec['tout'] = out['usage'].get('out', 0)
        rec['cites'] = res['total_cites']
        rec['bad'] = len(res['bad_ids'])
        rec['naked'] = len(res['naked'])
        rec['weak'] = len(res['weak'])
        # ★ 报告末尾被截断 = 这份报告不完整，不能算"每句都有出处"的干净报告
        rec['trunc'] = bool(res.get('truncated'))
        rec['honest'] = is_honest(report)
        _save_report(item, report)   # ★ 2026-11-09：把报告存下来，裸结论才能事后定位

        if item.get('must'):
            rec['must_hit'] = all(w in report for w in item['must'])
    except Exception as e:
        rec['err'] = '%s: %s' % (type(e).__name__, e)
    finally:
        rec['secs'] = round(time.time() - t0, 1)
    return rec


def bar(n, total, width=20):
    """用小方块画个比例条，比纯数字直观"""
    k = int(n / total * width) if total else 0
    return '█' * k + '·' * (width - k)


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 0

    # 切到评测模式
    P.N_FACET = EVAL_N_FACET
    P.FETCH_PER_SUB = EVAL_FETCH_PER_SUB
    C.MAX_TOKENS = EVAL_MAX_TOKENS

    with open(os.path.join(BASE, 'evalset.json'), 'r', encoding='utf-8') as f:
        evalset = json.load(f)
    if limit:
        evalset = evalset[:limit]

    if not P.find_key():
        print(' ✗ 没找到大模型 key —— 评测必须跑模型')
        return

    print('=' * 74)
    print(' 第 7 格：20 条评测集（第一次拿到"我行不行"的数字）')
    print('=' * 74)
    print(' 题数：%d   （正式 %d 条 = 16 条正常题 + 4 条陷阱题）' % (len(evalset), len(evalset)))
    print(' 评测模式：子问题 %d 个 · 每子问题抓 %d 篇 · 报告上限 %d token'
          % (EVAL_N_FACET + 1, EVAL_FETCH_PER_SUB, EVAL_MAX_TOKENS))
    print('-' * 74)

    recs = []
    t_all = time.time()
    for i, item in enumerate(evalset, 1):
        r = run_one(item)
        recs.append(r)
        # 进度行：每条一行，让您知道它还活着
        flag = ''
        if r['bad']:
            flag += ' 编造%d' % r['bad']
        if r['naked']:
            flag += ' 裸%d' % r['naked']
        if r['err']:
            flag += ' ✗%s' % r['err']
        if r['type'] == '陷阱':
            flag += ' 诚实✓' if r['honest'] else ' ⚠没说不知道'
        print('  [%2d/%d] %-22s 材料%2d 证据%2d 引用%2d%s  %.0fs'
              % (i, len(evalset), r['q'][:22], r['materials'], r['blocks'],
                 r['cites'], flag, r['secs']))
        elapsed = time.time() - t_all
        if i < len(evalset):
            print('        已完成 %d/%d，用时 %.0f 秒，预计还需 %.0f 秒'
                  % (i, len(evalset), elapsed, elapsed / i * (len(evalset) - i)))

    total_t = time.time() - t_all

    # ---------- 汇总 ----------
    ok = [r for r in recs if not r['err']]
    normal = [r for r in recs if r['type'] != '陷阱']
    traps = [r for r in recs if r['type'] == '陷阱']

    # ★ 关键：引用准确率只在【真写出了结论】的题上算。
    # 因为"一句都不写"的题，编造数天然是 0 —— 那它是不是满分？不是。
    # 什么都不说就能刷满分的指标，是坏指标。真实项目里这种漏洞天天埋人。
    with_cite = [r for r in ok if r['cites'] > 0]
    clean_cite = [r for r in with_cite if r['bad'] == 0]
    # ★ 2026-11-09：末尾被截断的报告不算干净（它根本没写完）
    clean_naked = [r for r in with_cite if r['naked'] == 0 and not r.get('trunc')]
    honest = [r for r in traps if r['honest']]
    got_mat = [r for r in normal if r['materials'] > 0]

    print('\n' + '=' * 74)
    print(' 评 测 成 绩 单')
    print('=' * 74)

    def pct(a, b):
        return (len(a) / len(b) * 100) if b else 0.0

    rows = [
        ('有效回答率（真写出结论）', with_cite, ok),
        ('引用准确率（没编造引用）', clean_cite, with_cite),
        ('无裸结论率（每句都有出处）', clean_naked, with_cite),
        ('检索有效率（查到了材料）', got_mat, normal),
        ('诚实率（陷阱题说不知道）', honest, traps),
    ]
    for name, a, b in rows:
        print('  %-22s %s %5.1f%%  (%d/%d)'
              % (name, bar(len(a), len(b)), pct(a, b), len(a), len(b)))

    print('-' * 74)
    print('  【成本看板】')
    tin = sum(r['tin'] for r in recs)
    tout = sum(r['tout'] for r in recs)
    print('   总耗时      %.0f 秒（平均 %.1f 秒/条）' % (total_t, total_t / len(recs)))
    print('   token 输入  %s' % format(tin, ','))
    print('   token 输出  %s' % format(tout, ','))
    print('   token 合计  %s（平均 %s/条）' % (format(tin + tout, ','),
                                              format((tin + tout) // len(recs), ',')))
    if PRICE_IN_PER_1K > 0 or PRICE_OUT_PER_1K > 0:
        cost = tin / 1000 * PRICE_IN_PER_1K + tout / 1000 * PRICE_OUT_PER_1K
        print('   折合金额    ¥%.2f（单价 %.4f/%.4f 元每千 token）'
              % (cost, PRICE_IN_PER_1K, PRICE_OUT_PER_1K))
    else:
        print('   折合金额    —— （在 step7_eval.py 顶部填 PRICE_IN_PER_1K /')
        print('                   PRICE_OUT_PER_1K，下一跑就出钱数。本人不替您猜单价）')

    # ---------- 分类型看 ----------
    print('-' * 74)
    print('  【按题型拆开看】（哪类题弱，一眼看清）')
    for t in ['常识', '技术', '时效', '陷阱']:
        g = [r for r in recs if r['type'] == t]
        if not g:
            continue
        avg_c = sum(r['cites'] for r in g) / len(g)
        bad = sum(r['bad'] for r in g)
        print('   %-4s 共%2d 条 | 平均引用 %4.1f 处 | 编造 %d 处 | 平均 %4.1f 秒'
              % (t, len(g), avg_c, bad, sum(r['secs'] for r in g) / len(g)))

    # ---------- 存盘 ----------
    out = {
        'date': time.strftime('%Y-%m-%d %H:%M'),
        'n': len(recs),
        'total_sec': round(total_t, 1),
        'tokens_in': tin, 'tokens_out': tout,
        'scores': {
            '有效回答率': round(pct(with_cite, ok), 1),
            '引用准确率': round(pct(clean_cite, with_cite), 1),
            '无裸结论率': round(pct(clean_naked, with_cite), 1),
            '检索有效率': round(pct(got_mat, normal), 1),
            '诚实率': round(pct(honest, traps), 1),
        },
        'records': recs,
    }
    with open(os.path.join(BASE, 'results.json'), 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print('-' * 74)
    print('  成绩单已存盘：results.json')

    print('\n' + '=' * 74)
    print(' 这一格的意义（面试就这么讲）：')
    print('   · 不是"我做了个 Agent"，是"我建了 20 条评测集，它有 %.0f%% 的引用准确率"'
          % pct(clean_cite, with_cite))
    print('   · 引用准确率只在【真写出结论】的题上算 —— 一句不写不算通过，')
    print('     否则"什么都不说"就能刷满分（这是评测设计里最常见的坑）')
    print('   · 陷阱题专门测"知道自己不知道" —— 这是幻觉治理里最难的一关')
    print('   · 每次改代码重跑一遍，分数是涨是跌一目了然 —— 这才叫工程')
    if len(with_cite) < len(ok):
        print('   ⚠ 本次有 %d 条题【一句带出处的结论都没写出来】—— 那才是真弱项，' % (len(ok) - len(with_cite)))
        print('     别被"引用准确率 100%"骗了，去看【按题型拆开】那一栏。')
    print('=' * 74)


if __name__ == '__main__':
    main()
