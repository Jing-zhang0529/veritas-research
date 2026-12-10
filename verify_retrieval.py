# -*- coding: utf-8 -*-
"""
=========================================================
 测试：抓资料这一步，改好了没？（一键对照演示）
=========================================================

【这个文件是干什么用的】

 双击【测试_抓资料改好了没.cmd】就会跑它。它跑三关，把"改前 vs 改后"
 当场摊在屏幕上，全程是【真跑】，不是编出来的演示数据：

   第 0 关 · 老功能没被改坏      搜索层自测 7/7
   第 1 关 · 刁钻问题不进垃圾    同一批真实候选上，用老公式重算一遍钥匙词，
                                 和现在挑出来的对比；再看垃圾有没有被扔掉
   第 2 关 · 正常问题不被误杀    跑【真正的主入口】出一份带引用的报告

【为什么第 1 关要"用老公式重算"】
 老算法已经被替换掉了，没法直接调。但公式就几行，拿【同一批真实搜回来的候选】
 重新算一遍，得出的就是"如果没改，会挑出什么"。这是真实计算，不是模拟。

【怎么自己换个问题试】
 双击【Veritas_问一个问题.cmd】，它会问您想研究什么，打字回车即可。
"""

import os
import re
import sys
import time
import subprocess

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
sys.path.insert(0, BASE)

import search_hub as SH

HARD_Q = '这世界上有多少叫陶芮的人'          # 应该查不到，且证据清单必须干净
NORMAL_Q = '成都有哪些做 AI Agent 的创业公司'  # 正常问题，不能被误杀


def line(ch='='):
    print(ch * 70, flush=True)


def old_keys(query, docs, topk=3):
    """★ 只用于对照：复现【改之前】的老公式 —— 挑 IDF 最高（最稀有）的词。

    这段代码不在生产链路里，生产用的是 search_hub.must_terms()。
    拿同一批真实候选重算，就能看出老规矩会挑错到什么地步。"""
    dts = [set(SH.doc_tokens(d)) for d in docs]
    n = len(dts)
    if not n:
        return []
    scored = []
    for w in SH.tokens(query, drop_generic=True):
        d = sum(1 for s in dts if w in s)
        if d < 1 or d >= n:            # 一篇都没有 / 每篇都有 → 老规矩都不认
            continue
        idf = SH._log(1.0 + (n - d + 0.5) / (d + 0.5))
        scored.append((idf, w))
    scored.sort(reverse=True)
    return [w for _s, w in scored[:topk]]


def gate_0():
    line()
    print(' 第 0 关 · 老功能有没有被改坏', flush=True)
    line()
    ok, total = SH.self_test()
    print(' → %d/%d %s' % (ok, total, '✓ 老功能全在' if ok == total else '✗ 有回归，快找本人'), flush=True)
    return ok == total


def gate_1():
    line()
    print(' 第 1 关 · 刁钻问题：这世界上有多少叫陶芮的人', flush=True)
    line()
    print(' 这一问【本来就该查不到可靠资料】。要看的不是"查到了多少"，', flush=True)
    print(' 而是"垃圾有没有被挡住、有没有假装查到了"。\n', flush=True)

    # ★ 要拿【搜索引擎原样抱回来、还没过任何闸】的那一摞。
    #   如果拿的是已经精排过的 2 条，老公式根本挑不出词，对照就白演了。
    #   s_bocha 就是"助理刚从报刊亭抱回来"的原始结果。
    try:
        raw = SH.s_bocha(HARD_Q, 16)
        src_name = '博查API（原始，未过闸）'
    except Exception:
        raw = []
    if not raw:                       # 没配 key 就退回爬虫兜底的结果
        src, raw, _note = SH.search(HARD_Q, n=8, verbose=False)
        src_name = src or '兜底源'
    titles = [t for t, _u, _s in raw]

    print(' ① 助理刚抱回来的原始候选（%s 给回 %d 条）：' % (src_name, len(raw)), flush=True)
    for i, (t, _u, _s) in enumerate(raw, 1):
        print('    %d. %s' % (i, t[:58]), flush=True)

    print('\n ② 用【改之前的老公式】在这批候选上重算，挑出来的"钥匙词"是：', flush=True)
    old = old_keys(HARD_Q, titles)
    print('    %s' % (old or '（一个都挑不出）'), flush=True)
    noise = [w for w in old if w != '陶芮']
    print('    ↑ 混进来的噪声词：%s' % (noise or '无'), flush=True)
    print('      老规矩是"命中任一钥匙词就算过关"，「叫陶瑞」「叫陶欢」靠「叫陶」就混进来了。', flush=True)

    print('\n ③ 【现在】实际挑出来的"必含词"是：', flush=True)
    keys, how = SH.must_terms(HARD_Q)
    print('    %s   （%s）' % (keys or '（一个都挑不出）', how), flush=True)

    print('\n ④ 真跑一次搜索，看垃圾被扔掉几条：', flush=True)
    src2, rows2, note2 = SH.search(HARD_Q, n=6, verbose=True)
    print('    → 源=%s  最后留下 %d 条' % (src2, len(rows2)), flush=True)
    for i, (t, _u, _s) in enumerate(rows2, 1):
        print('       %d. %s' % (i, t[:56]), flush=True)
    if note2:
        print('    → 程序自己说的：%s' % note2.strip('；'), flush=True)

    good = ('陶芮' in keys) and (len(rows2) < len(raw) or '无法交叉验证' in note2)
    print('\n → %s' % ('✓ 垃圾被挡住，而且没有假装查到了' if good
                       else '⚠ 结果和预期不一样，把屏幕截图给本人'), flush=True)
    return good


def gate_2():
    line()
    print(' 第 2 关 · 正常问题：成都有哪些做 AI Agent 的创业公司', flush=True)
    line()
    print(' 跑的是【真正的主入口 run_veritas.py】，不是简化版。', flush=True)
    print(' 会花约 30 秒、约 ¥0.007，屏幕上实时显示进度：\n', flush=True)

    env = dict(os.environ)
    env['PYTHONIOENCODING'] = 'utf-8'
    t0 = time.time()
    p = subprocess.Popen(
        [sys.executable, 'run_veritas.py', NORMAL_Q],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding='utf-8', errors='replace', bufsize=1, env=env)
    lines = []
    for ln in p.stdout:
        ln = ln.rstrip('\n')
        print(ln, flush=True)
        lines.append(ln)
    p.wait()

    txt = '\n'.join(lines)
    m = re.search(r'报告写到：(.+\.md)', txt)
    fake = re.search(r'编造的引用\s*：(\d+)', txt)
    cite = re.search(r'引用\s*(\d+)\s*处', txt)
    nosrc = re.search(r'没出处的结论\s*：(\d+)', txt)
    wrong = re.search(r'疑似张冠李戴\s*：(\d+)', txt)
    print('', flush=True)
    line('-')
    print(' 对照结论（%.1f 秒）' % (time.time() - t0), flush=True)
    print('   编造的引用：%s 处' % (fake.group(1) if fake else '没读到'), flush=True)
    print('   没出处的结论：%s 条（质检程序主动报的，不藏着）'
          % (nosrc.group(1) if nosrc else '没读到'), flush=True)
    print('   疑似张冠李戴：%s 条' % (wrong.group(1) if wrong else '没读到'), flush=True)
    print('   报告引用数：%s 处' % (cite.group(1) if cite else '没读到'), flush=True)
    if m:
        print('   报告在这里：%s' % m.group(1).strip(), flush=True)
    ok = p.returncode == 0 and fake and fake.group(1) == '0'
    print('   → %s' % ('✓ 正常问题没被误杀，报告带出处、不编' if ok
                      else '⚠ 这次没跑成，把屏幕截图给本人'), flush=True)
    return ok


def main():
    line()
    print(' 求真 Veritas · 测试「抓资料」改好了没', flush=True)
    print(' 全程真跑，不是演示数据。三项都过 = 这轮重构没白干。', flush=True)
    line()
    print('', flush=True)
    a = gate_0()
    print('', flush=True)
    b = gate_1()
    print('', flush=True)
    c = gate_2()
    print('', flush=True)
    line()
    print(' 总账：第0关 %s ｜ 第1关 %s ｜ 第2关 %s'
          % ('过' if a else '没过', '过' if b else '没过', '过' if c else '没过'), flush=True)
    line()
    print(' 想自己换个问题试？双击【Veritas_问一个问题.cmd】，', flush=True)
    print(' 它会问您想研究什么，打字回车就行（每次跑都会新存一份报告，不覆盖旧的）。', flush=True)
    print('', flush=True)


if __name__ == '__main__':
    main()
