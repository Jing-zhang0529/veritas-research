# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 第 8 格：冲突检测 + 不确定就转人工
=========================================================

【这一格要解决的问题】
 同一件事，两个来源说法打架：
     [S3] 北京具身智能相关企业 209 家
     [S7] 北京已有超过 100 家具身智能企业
 谁对？

 前七格的做法是"模型的良心 + 程序的校验"，但良心管不了这件事：
 模型遇到冲突，最常见的处理是【悄悄挑一个说】——
 报告看着干净漂亮，其实是它替您做了决定，而您毫不知情。

 【真实系统必须做到两件事】
   ① 程序先把冲突【找出来】（不能靠模型自觉）
   ② 找出来之后【交给人拍板】，不许 AI 自己拿主意

 这就是 HITL（Human-in-the-loop）。2026 年企业 AI 落地失败原因里，
 "没有人工升级路径"占 18% —— 缺的就是这一环。

【代码一共干六件事】
 ① 切证据块（复用第 6 格）
 ② 【冲突检测】程序扫描所有证据块，找"讲同一件事但数字不一样"的对
 ③ 【转人工】把冲突摆到您面前，请您拍板（直接回车 = 标"未确认"）
 ④ 【记住裁决】您的决定存进 decisions.json，下次撞见同样的冲突自动沿用
 ⑤ 【写报告】把冲突和您的裁决一起交给模型，要求它两个说法都写出来
 ⑥ 【校验 + 出稿】复用第 6 格三层校验，产出 report_review.md

【关于冲突检测为什么只用"数字"】
 因为数字是【程序能判的】：
     "209 家" vs "100 家" —— 不一样就是不一样，零误判。
 而"这家公司前景很好" vs "这家公司增长乏力"这类语义冲突，
 程序判不了（那需要理解意思），只能交给人工。
 → 所以本格【只查数字冲突】，并且会在屏幕上明说"我只查了数字"，
   绝不假装自己什么都查到了。

【怎么跑】
 双击 step8.cmd
 换问题：python step8_conflict.py 北京有多少家具身智能公司
"""

import os
import re
import sys
import json
import time

import step3_clean as v3
import step4_plan as P
import step5_parallel as S
import step6_cite as C

# ============ 旋钮 ============
MAX_ASK = 3            # 最多问您几个冲突（问太多您会烦）
SIM_THRESHOLD = 0.22   # 两句话要"像到什么程度"才算在讲同一件事
MAX_BLOCKS_PER_DOC = 2
# =============================

BASE = os.path.dirname(os.path.abspath(__file__))
DECISIONS = os.path.join(BASE, 'decisions.json')

# 【第一版踩的坑，写在这儿免得以后重犯】
# 原来只写了一个"数字+单位"的正则，结果一句话里有好几个数字
# （人气 8485 / 招聘 7271 / 工资 16.3K / 增长 -14.62%），
# 我拿"人气 8485"去跟另一句的"硕士 55"比 —— 数字当然不一样，于是
# 一次跑出 221 对"冲突"，全是假的。
# 教训：**比数字之前，必须先确认两者在说【同一个指标】。**

# ① 标签式（最可靠）：指标在冒号前 —— "招聘：7271个"、"工资：￥16.3K"
LABEL_NUM = re.compile(
    r'([一-龥A-Za-z]{2,8})\s*[：:]\s*[¥￥]?\s*(-?\d+(?:\.\d+)?)\s*'
    r'(家|亿|万|轮|%|元|台|个|人|年|月|倍|K|次)')
# ② 裸数字式（没冒号时用，可靠性低）："北京有209家企业"
BARE_NUM = re.compile(r'(-?\d+(?:\.\d+)?)\s*(家|亿|万|轮|%|元|台|个|人|年|月|倍)')


# ------------------------------------------------------------------
# ② 冲突检测（本格主角，纯程序，不靠模型）
# ------------------------------------------------------------------
def extract_claims(blocks):
    """从每块证据里抽"数字主张"：指标 + 数字 + 单位 + 原句。
    一句话里同时有标签式和裸数字时，只取标签式（它可靠得多）。"""
    claims = []
    for b in blocks:
        for sent in re.split(r'(?<=[。！？；\n])', b['text']):
            s = sent.strip()
            if len(s) < 8:
                continue
            labels = list(LABEL_NUM.finditer(s))
            # ★ 表格行陷阱：一句里挤了 3 个以上"标签：数字"（比如公司列表每行都有
            #   浏览数/规模/成立年限），那是【不同实体各自的一行数据】。
            #   拿 A 公司的规模去比 B 公司的规模，数字当然不一样 —— 但这不是"来源打架"。
            #   真实网页里表格遍地都是，这是冲突检测最大的误报源，必须整行跳过。
            if len(labels) >= 3:
                continue
            found = [{'label': m.group(1), 'num': float(m.group(2)), 'unit': m.group(3)}
                     for m in labels]
            if not found:
                found = [{'label': '', 'num': float(m.group(1)), 'unit': m.group(2)}
                         for m in BARE_NUM.finditer(s)]
            # 剩 2 个"标签：数字"的，多半还是表格的一行（比如"规模：X人 成立：Y年"）。
            # 不直接丢，但标个记号：程序得【知道自己这批可能是误报】，不能装作很确定。
            tableish = len(labels) >= 2
            for f in found:
                f.update({'sid': b['sid'], 'url': b.get('url', ''), 'sent': s,
                          'tableish': tableish})
                claims.append(f)
    return claims


def similarity(a, b):
    """两句话有多像？用第 1 格就认识的老办法：相邻两字的指纹重合率"""
    ga, gb = C.bigrams(a), C.bigrams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / min(len(ga), len(gb))


def find_conflicts(claims):
    """找出"同一个指标、同一个单位、但数字不一样"的成对主张"""
    out = []
    for i in range(len(claims)):
        for j in range(i + 1, len(claims)):
            a, b = claims[i], claims[j]
            if a['sid'] == b['sid']:        # 同一块内部不算
                continue
            # ★ 同一个网址的两块不算冲突 —— 那是同一篇被切成两块，
            #   自己跟自己对不上只说明网页本身在重复，不是"两个来源打架"
            if a.get('url') and a.get('url') == b.get('url'):
                continue
            if a['unit'] != b['unit']:      # 单位不同没有可比性
                continue
            if a['num'] == b['num']:        # 数字一样，不冲突
                continue
            # ★ 2026-11-02 修：同一句话里抽出的两个不同数字，不该互判"打架"。
            #   实测误报：「东北三省>16%，广东<6%」这一句被切成两条 claim，
            #   两个网站转载同一篇报道时句子逐字相同，于是被报成
            #   "相似度 100%、两个来源在打架" —— 其实那是一句话里的两个指标。
            #   真冲突（"100万" vs "200万"）两句字符串不同，不受影响。
            if a['sent'] == b['sent']:
                continue
            if a['label'] and b['label']:
                if a['label'] != b['label']:
                    continue                # 指标不同（人气 vs 硕士）→ 不是冲突
                sim = 0.9                   # 指标名相同，基本可以认定在讲同一件事
            else:
                # 没有指标名，只能靠句子相似兜底 —— 这类判断不可靠，阈值调高
                sim = similarity(a['sent'], b['sent'])
                if sim < SIM_THRESHOLD:
                    continue
            out.append((a, b, sim))
    # 排序：先按"是不是表格行"（非表格的排前面），再按相似度
    out.sort(key=lambda x: (x[0].get('tableish', False) or x[1].get('tableish', False), -x[2]))
    return out


def selftest_conflict():
    """跟第 6 格一样的思路：造一对【已知冲突】塞进去，看它抓不抓得到。
    理由还是那句 —— "没报冲突"不等于"检测器有效"，一个啥都不报的函数也能零误报。"""
    print('\n   冲突检测器自测（本地跑，不花钱）：')
    fake = [
        {'sid': 'T1', 'url': 'http://a.com', 'label': '企业数量', 'num': 209.0,
         'unit': '家', 'sent': '北京目前有209家具身智能相关企业'},
        {'sid': 'T2', 'url': 'http://b.com', 'label': '企业数量', 'num': 100.0,
         'unit': '家', 'sent': '北京已有超过100家具身智能企业'},
        {'sid': 'T3', 'url': 'http://a.com', 'label': '企业数量', 'num': 209.0,
         'unit': '家', 'sent': '北京目前有209家具身智能相关企业'},
    ]
    got = find_conflicts(fake)
    pairs = sorted(tuple(sorted([x[0]['sid'], x[1]['sid']])) for x in got)
    # T1/T3 同源同数字 → 必须被排除；T1-T2、T2-T3 都是真冲突 → 都应该抓到
    expect = [('T1', 'T2'), ('T2', 'T3')]
    hit = (pairs == expect)
    print('      造 3 条主张：T1 说 209 家 / T2 说 100 家 / T3 与 T1 同源同数字')
    print('      期望：抓出 T1-T2 与 T2-T3 两对，T1-T3 因同源被排除')
    print('      实测：%s → %s' % (pairs, '正确 ✓' if hit else '不对 ✗'))


def conflict_key(a, b):
    """给一对冲突起个稳定的名字，用于记住您的裁决"""
    nums = sorted([a['num'], b['num']])
    sids = sorted([a['sid'], b['sid']])
    return '%s|%s|%s|%s' % (sids[0], sids[1], nums[0], nums[1])


# ------------------------------------------------------------------
# ③ 转人工
# ------------------------------------------------------------------
def load_decisions():
    if os.path.exists(DECISIONS):
        try:
            with open(DECISIONS, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def ask_human(conflicts, decisions):
    """把冲突摆到人面前。返回 {(a,b) 的 key: 裁决}"""
    todo = []
    for a, b, sim in conflicts:
        k = conflict_key(a, b)
        if k in decisions:
            print('   冲突 %s 您上次已裁决过（%s），自动沿用'
                  % (k, decisions[k].get('label')))
            continue
        todo.append((a, b, sim, k))
    if not todo:
        return decisions

    print('\n' + '=' * 72)
    print(' ⚠ 有 %d 处说法打架，需要您拍板（不想管就直接回车，一律标"未确认"）'
          % min(len(todo), MAX_ASK))
    print('=' * 72)

    for idx, (a, b, sim, k) in enumerate(todo[:MAX_ASK], 1):
        print('\n 冲突 %d（两句话相似度 %.0f%%，单位：%s）' % (idx, sim * 100, a['unit']))
        print('   1) [%s] %s' % (a['sid'], a['sent'][:78]))
        print('   2) [%s] %s' % (b['sid'], b['sent'][:78]))
        print('   3) 都对，不冲突（一个说总数一个说 subset）')
        print('   4) 都不采信，标"未确认"')
        try:
            ans = input('\n   您的裁决 [1/2/3/4，默认 4] > ').strip()
        except Exception:
            ans = ''
        pick = {'1': 'take_a', '2': 'take_b', '3': 'both', '4': 'unknown'}.get(ans, 'unknown')
        label = {'take_a': '采信 %s' % a['sid'], 'take_b': '采信 %s' % b['sid'],
                 'both': '都成立', 'unknown': '未确认'}[pick]
        decisions[k] = {'pick': pick, 'label': label,
                        'a': a['sid'], 'b': b['sid'],
                        'a_sent': a['sent'], 'b_sent': b['sent'],
                        'when': time.strftime('%Y-%m-%d %H:%M')}
        print('   已记录：%s' % label)

    for _, _, _, k in todo[MAX_ASK:]:
        decisions[k] = {'pick': 'unknown', 'label': '未确认（未逐一询问）'}
    return decisions


# ------------------------------------------------------------------
# ⑤ 把冲突 + 裁决写进 prompt
# ------------------------------------------------------------------
CONFLICT_NOTE = """

【⚠ 已检测到的冲突（程序查出来的，不是你判断的）】
{conflicts}

【人工裁决结果】
{decisions}

写报告时必须遵守：
1. 凡是有冲突的地方，**两个说法都要写出来**，并标上 [⚠ 冲突]，不许只挑一个说。
2. 人工裁决"采信 Sx"的，以 Sx 为准，但要提一句"另有来源称…（未采信）"。
3. 裁决为"未确认"的，写"此数据存在分歧，未确认"，**不许自己选一个**。
4. 不许把冲突藏起来。藏起来 = 这份报告作废。
"""


def conflict_text(conflicts, decisions, max_show=6):
    lines = []
    for a, b, sim in conflicts[:max_show]:
        k = conflict_key(a, b)
        d = decisions.get(k, {})
        lines.append('- [%s] %s' % (a['sid'], a['sent'][:90]))
        lines.append('  [%s] %s' % (b['sid'], b['sent'][:90]))
        lines.append('  相似度 %.0f%% → 裁决：%s' % (sim * 100, d.get('label', '未裁决')))
    return '\n'.join(lines)


def decision_text(decisions):
    if not decisions:
        return '（本次没有需要裁决的冲突）'
    return '\n'.join('- %s → %s' % (k, v.get('label')) for k, v in decisions.items())


# ------------------------------------------------------------------
def main():
    print('=' * 72)
    print(' 第 8 格：冲突检测 + 不确定就转人工')
    print('=' * 72)

    if not P.find_key():
        print(' ✗ 没找到大模型 key')
        return

    q = ' '.join(sys.argv[1:]).strip()
    if q:
        # 传了新问题 → 自己跑一遍检索（复用第 5 格的并行）
        print(' 新问题，先去查材料：%s' % q)
        subs, _ = P.plan_by_llm(q, n=4)
        if subs is None:
            subs, _ = P.plan_by_rule(q)
        rows, _ = S.run_parallel(subs, 4)
        materials = P.merge([d for r in rows for d in r['docs']])
        if not materials:
            print(' ✗ 没查到材料')
            return
    else:
        mp = os.path.join(BASE, 'materials.json')
        if not os.path.exists(mp):
            print(' ✗ 没找到 materials.json，先跑 step5.cmd，或者命令行给我一个问题')
            return
        with open(mp, 'r', encoding='utf-8') as f:
            data = json.load(f)
        q, materials = data['question'], data['materials']

    print(' 问题：%s' % q)
    print(' 材料：%d 篇' % len(materials))

    # ① 切证据块
    blocks, evidence = C.build_evidence(materials)
    print(' 证据：%d 块（S1–S%d）' % (len(blocks), len(blocks)))

    # ② 冲突检测
    print('\n【第 1 步 · 程序找冲突（只看数字，看不了的如实说）】')
    claims = extract_claims(blocks)
    conflicts = find_conflicts(claims)
    print('   扫出 %d 条数字主张，比对出 %d 对可疑冲突' % (len(claims), len(conflicts)))
    if conflicts:
        for a, b, sim in conflicts[:4]:
            tag = '  ⚠疑似表格行' if (a.get('tableish') or b.get('tableish')) else ''
            print('   · [%s] %s' % (a['sid'], a['sent'][:52]))
            print('     [%s] %s' % (b['sid'], b['sent'][:52]))
            print('     相似度 %.0f%%%s' % (sim * 100, tag))
        n_tab = sum(1 for a, b, _ in conflicts if a.get('tableish') or b.get('tableish'))
        if n_tab:
            print('   （%d/%d 对被程序自己标为"疑似表格行" —— 这类多半是不同公司'
                  '各自的数据，不是来源打架。程序宁可标出来让您看，也不装作很确定）'
                  % (n_tab, len(conflicts)))
    else:
        print('   ✓ 这次没检出数字冲突')
        print('   ⚠ 但请注意：我只查了【数字】。像"前景很好"vs"增长乏力"')
        print('     这种语义层面的矛盾，程序判不了 —— 那部分只能靠人看。')

    # 自测：证明这个检测器真的会动手（跟第 6 格一个道理）
    selftest_conflict()

    # ③④ 转人工 + 记住裁决
    decisions = load_decisions()
    print('\n【第 2 步 · 转人工（AI 不替您做决定）】')
    if not conflicts:
        print('   没有冲突需要您拍板，跳过')
    else:
        decisions = ask_human(conflicts, decisions)
        with open(DECISIONS, 'w', encoding='utf-8') as f:
            json.dump(decisions, f, ensure_ascii=False, indent=1)
        print('\n   裁决已存盘：decisions.json（下次撞见同样的冲突自动沿用）')

    # ⑤ 写报告
    print('\n【第 3 步 · 让模型写（冲突必须写出来，不许藏）】')
    note = CONFLICT_NOTE.format(conflicts=conflict_text(conflicts, decisions),
                                decisions=decision_text(decisions))
    report, sec, usage = C.ask_model(q, evidence, fix_note=note)
    if not report:
        print(' ✗ 模型没返回')
        return
    print('   写完 %d 字，用时 %.1f 秒' % (len(report), sec))

    # ⑥ 校验
    res = C.verify(report, blocks)
    print('\n【第 4 步 · 校验（跟第 6 格同一套）】')
    print('   引用 %d 处 | 编造 %d | 裸结论 %d'
          % (res['total_cites'], len(res['bad_ids']), len(res['naked'])))

    # 出稿
    md = C.render_md(report, blocks, q)
    review = ['', '---', '', '## ⚠ 冲突清单与人工裁决', '']
    if conflicts:
        for a, b, sim in conflicts:
            k = conflict_key(a, b)
            d = decisions.get(k, {})
            review.append('**[%s] vs [%s]**' % (a['sid'], b['sid']))
            review.append('- [%s] %s' % (a['sid'], a['sent']))
            review.append('- [%s] %s' % (b['sid'], b['sent']))
            review.append('- 相似度 %.0f%% → **裁决：%s**' % (sim * 100, d.get('label', '未裁决')))
            review.append('')
    else:
        review.append('本次未检出数字型冲突。（语义型冲突程序查不了，需人工阅读）')
    md += '\n'.join(review)

    out = os.path.join(BASE, 'report_review.md')
    with open(out, 'w', encoding='utf-8') as f:
        f.write(md)
    print('\n   已写入 report_review.md（%d 字）' % len(md))

    print('\n' + '-' * 72)
    for line in report.split('\n'):
        if line.strip():
            print('   ' + line[:92])

    print('\n' + '=' * 72)
    print(' 这一格为什么是整个项目的"成人礼"：')
    print('   · 前七格都在让系统更聪明；这一格在承认【有些事它不该自己决定】')
    print('   · 冲突是程序查出来的（数字比对，零误判），不是模型自觉报告的')
    print('   · 裁决是人做的，并且【记下来复用】—— 人工不是一次性消耗品')
    print('   · 报告里冲突不许藏 —— 藏了就等于 AI 替您做了决定')
    print('=' * 72)


if __name__ == '__main__':
    main()
