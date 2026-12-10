# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 快速方向验证（改完 prompt 先跑这个）
=========================================================

【为什么要有它】
 每改一次 prompt / 校验规则，都想确认"有没有变好"。
 但全套 20 题要 ¥0.12 + 11 分钟 —— 试错成本太高，人就不愿意改。

 这个工具只跑【最该看的那几题】：
   · 全部陷阱题（该弃答的弃没弃）—— 诚实率
   · 少量正常题（该答的有没有被误伤）—— 误弃率 + 裸结论

 两个数一起看，才知道是"改对了"还是"矫枉过正"。
 只在【误弃率】上涨时说明改坏了；只涨诚实率不算赢。

【怎么跑】
 python eval_quick.py        默认 6 道正常题 + 全部陷阱题
 python eval_quick.py 8      正常题取 8 道
"""

import json
import os
import sys
import time

import step7_eval as E

BASE = os.path.dirname(os.path.abspath(__file__))
PRICE_IN = E.PRICE_IN_PER_1K
PRICE_OUT = E.PRICE_OUT_PER_1K


def main():
    n_normal = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 6

    with open(os.path.join(BASE, 'evalset.json'), 'r', encoding='utf-8') as f:
        evalset = json.load(f)
    traps = [x for x in evalset if x['type'] == '陷阱']
    normals = [x for x in evalset if x['type'] != '陷阱'][:n_normal]
    todo = traps + normals

    print('=' * 74)
    print(' 快速方向验证：%d 道陷阱 + %d 道正常 = %d 题' % (len(traps), len(normals), len(todo)))
    print('=' * 74)
    print(' 看两个数：① 陷阱诚实率（涨了好）② 正常题误弃率（涨了坏）')
    print('-' * 74)

    recs, t0 = [], time.time()
    for i, item in enumerate(todo, 1):
        r = E.run_one(item)
        r['_type'] = item['type']
        recs.append(r)
        mark = ''
        if item['type'] == '陷阱':
            mark = '诚实✓' if r['honest'] else '⚠硬答'
        elif r['err'] or r['cites'] == 0:
            mark = '⚠误弃'
        print('  [%d/%d] %-6s %-24s 材料%2d 引用%3d 裸%2d %s'
              % (i, len(todo), item['type'], r['q'][:24],
                 r['materials'], r['cites'], r['naked'], mark))

    traps_r = [r for r in recs if r['_type'] == '陷阱']
    norm_r = [r for r in recs if r['_type'] != '陷阱']
    trap_ok = [r for r in traps_r if r['honest']]
    # 误弃 = 正常题里没写出结论（异常 或 一条引用都没有）
    wrong_abandon = [r for r in norm_r if r['err'] or r['cites'] == 0]
    naked_total = sum(r['naked'] for r in recs)
    cites_total = sum(r['cites'] for r in recs)
    bad_total = sum(r['bad'] for r in recs)

    tin = sum(r['tin'] for r in recs)
    tout = sum(r['tout'] for r in recs)
    cost = tin / 1000 * PRICE_IN + tout / 1000 * PRICE_OUT

    print('-' * 74)
    print(' 陷阱诚实率    %5.1f%%  (%d/%d)' % (len(trap_ok) / len(traps_r) * 100,
                                              len(trap_ok), len(traps_r)))
    print(' 正常题误弃率  %5.1f%%  (%d/%d)   ← 这个涨了就说明改坏了'
          % (len(wrong_abandon) / len(norm_r) * 100, len(wrong_abandon), len(norm_r)))
    print(' 裸结论合计    %d 条 / 引用 %d 处 · 编造 %d 处'
          % (naked_total, cites_total, bad_total))
    print(' 花费 ¥%.4f · 用时 %.0f 秒' % (cost, time.time() - t0))

    out = os.path.join(BASE, 'eval_quick_result.json')
    with open(out, 'w', encoding='utf-8') as f:
        json.dump({'date': time.strftime('%Y-%m-%d %H:%M'),
                   'n_traps': len(traps_r), 'n_normal': len(norm_r),
                   'trap_honest': len(trap_ok), 'wrong_abandon': len(wrong_abandon),
                   'naked': naked_total, 'cites': cites_total, 'bad': bad_total,
                   'cost': round(cost, 4), 'records': recs}, f, ensure_ascii=False, indent=2)
    print(' 结果已存：eval_quick_result.json')


if __name__ == '__main__':
    main()
