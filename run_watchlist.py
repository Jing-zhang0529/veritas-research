# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 第 11 格：每周自动跑（监控清单）
=========================================================

【这一格解决什么】

 前面十格做出来的东西，都要您想起来点一下才会跑。
 可有些问题是【答案会变】的：岗位在变、薪资在变、技术在变 ——
 靠"想起来"去问，您永远在用过期的地图找路。

 这一格干三件事：
   ① 按 watchlist.json 里固定的几条问题，自动逐条跑
   ② 一条挂了不影响别的（隔离），并且【失败能被机器看见】（退出码 + 告警文件）
   ③ 把结果汇总成一份周报，落盘给您的眼睛看

【★ 为什么"定时"不是最难的部分】

 定时器本身 5 行代码（Windows 任务计划程序更是一行命令）。
 难的是【无人值守】带来的三件事，这一格的代码全在治它们：

   无人值守 → 1. 抛异常没人管      → 每条独立子进程 + try/except + 退出码
              2. 挂了没人重新点    → 复用第 10 格的存档（续跑），不是从头再烧钱
              3. 花超了没人拦      → 单条预算 + 整体预算，两道都拦（第 4 步的闸）

【★ 为什么用子进程跑，而不是在本进程里直接调 run_veritas.main()】

 三年后您会感谢这个决定：
   · 一条任务把内存吃爆 / 卡死 → 子进程被杀掉，其余两条照跑
   · run_veritas 自己的存档、日志、退出码，全都是现成的，不用另造一套
   · 定时任务里出问题，日志里能看到"是第几条挂的、退出码几"，能定位

【怎么跑】

 双击【Veritas_跑监控清单.cmd】        ← 手动跑一遍（调试用）
 双击【Veritas_注册每周五定时.cmd】    ← 注册进 Windows 任务计划程序（每周五 07:00）
 命令行：
   python run_watchlist.py              ← 全跑
   python run_watchlist.py --dry-run     ← 只显示"会跑什么"，一分钱不花
   python run_watchlist.py --only chengdu_ai_jobs
"""

import os
import re
import sys
import json
import time
import subprocess

BASE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(BASE, 'watchlist.json')
INDEX = os.path.join(BASE, 'tasks', 'index.json')
LOGS = os.path.join(BASE, 'logs')
REPORTS = os.path.join(BASE, 'reports')

PY = sys.executable          # 用"正在跑本脚本的解释器"去跑子进程，环境不会错配


def load_cfg(path=None):
    with open(path or CFG, 'r', encoding='utf-8') as f:
        return json.load(f)


def load_index():
    try:
        with open(INDEX, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return []


def log_open():
    os.makedirs(LOGS, exist_ok=True)
    path = os.path.join(LOGS, 'watchlist_%s.log' % time.strftime('%Y-%m-%d'))
    return path, open(path, 'a', encoding='utf-8')


def say(f, text):
    """既打屏幕也写日志 —— 定时任务运行时没人看屏幕，只能事后翻日志"""
    print(text)
    f.write(text + '\n')
    f.flush()


def run_one(item, d, f):
    """跑一条。返回结果字典（成功失败都返回，失败不抛异常 —— 一条挂不能拖累全队）"""
    cmd = [PY, os.path.join(BASE, 'run_veritas.py'), item['question'],
           '--facets', str(d['facets']),
           '--workers', str(d['workers']),
           '--budget', str(d['budget'])]
    env = dict(os.environ)
    env['PYTHONIOENCODING'] = 'utf-8'      # 定时任务里的控制台编码常常不对，显式指定

    n0 = len(load_index())                 # 跑之前记一下"已有几条任务"
    t0 = time.time()
    say(f, '\n' + '-' * 70)
    say(f, '▶ [%s] %s' % (item['id'], item['question']))
    say(f, '  预算 ¥%.2f / 拆 %d 个子问题 / 并发 %d' % (d['budget'], d['facets'], d['workers']))

    try:
        r = subprocess.run(cmd, cwd=BASE, env=env, capture_output=True,
                           text=True, encoding='utf-8', errors='replace',
                           timeout=3600)
        code = r.returncode
        tail = (r.stdout or '')[-1500:]
    except subprocess.TimeoutExpired:
        code = 124                        # 124 = 超时（沿用 Unix 惯例）
        tail = '子进程超过 3600 秒没跑完，已强制结束'
    except Exception as e:
        code = 1
        tail = '启动子进程失败：%s: %s' % (type(e).__name__, e)

    secs = time.time() - t0
    idx = load_index()
    rec = idx[-1] if len(idx) > n0 else None      # 这次跑出来的那条任务记录

    ok = (code == 0) and bool(rec)
    say(f, '  %s 退出码 %d，用时 %.1f 秒' % ('✓ 成功' if ok else '✗ 失败', code, secs))
    if rec:
        say(f, '  任务 %s：材料 %d 篇 / 引用 %d 处 / 编造 %d / 花费 ¥%.4f'
            % (rec['task_id'], rec.get('materials', 0), rec.get('cites', 0),
               rec.get('bad', 0), rec.get('cost', 0) or 0))
    if not ok:
        say(f, '  失败原因（尾巴）：')
        for line in (tail or '').strip().split('\n')[-6:]:
            say(f, '    | %s' % line)

    return {'id': item['id'], 'question': item['question'], 'ok': ok,
            'code': code, 'secs': secs, 'rec': rec, 'tail': tail}


def first_paragraph(md_path):
    """取报告的第一段（就是"结论"那一段）。取不到返回一句话，不抛异常。

    ★ 为什么只取第一段：weekly 周报是给人扫的，不是给人读的。
      要读全文就点进 tasks/ 里那份报告 —— 链接会附上。"""
    try:
        with open(md_path, 'r', encoding='utf-8') as f:
            text = f.read()
    except Exception:
        return '（报告文件读不到）'
    body = text.split('\n')
    # 跳过标题行和分隔线，直到正文
    out, started = [], False
    for line in body:
        s = line.strip()
        if not started:
            if s and not s.startswith('#') and not s.startswith('>') and s != '---':
                started = True
        if started:
            if s.startswith('## ') or s == '---':
                break
            out.append(line)
    para = '\n'.join(out).strip()
    # ★ 把正文里的引用角标去掉 —— 周报是给人扫的，
    #   想看出处就点进 tasks/ 里那份全文，那里一个编号都没少。
    #   （第 12 格起角标从 <sub>标题+网址</sub> 改成 <sup>[编号](网址)</sup>，两种都清）
    para = re.sub(r'<(sub|sup)>.*?</\1>', '', para, flags=re.S)
    para = re.sub(r'[（(]\s*[）)]', '', para)        # 引用角标删掉后留下的空括号
    para = re.sub(r'[ \t]{2,}', ' ', para)
    para = re.sub(r'[ \t]+([，。；：、])', r'\1', para)   # 标点前的多余空格
    para = para.strip()
    if len(para) > 600:
        para = para[:600].rstrip() + '……'
    return para or '（这段报告没有结论段）'


def write_report(results, total_cost, cfg, log_path):
    """周报落盘。为什么要写文件而不是只看屏幕：屏幕内容关了窗口就没了，
    而"上周 vs 这周"的对比，必须靠文件留着。"""
    os.makedirs(REPORTS, exist_ok=True)
    day = time.strftime('%Y-%m-%d')
    path = os.path.join(REPORTS, 'watchlist_%s.md' % day)

    okn = sum(1 for r in results if r['ok'])
    lines = ['# Veritas 每周监控 · %s' % day, '',
             '- 跑于 %s' % time.strftime('%H:%M'),
             '- 共 %d 条：成功 %d / 失败 %d' % (len(results), okn, len(results) - okn),
             '- 花费 ¥%.4f / 本周上限 ¥%.4f' % (total_cost, cfg.get('budget_total', 0)),
             '']

    for i, r in enumerate(results, 1):
        lines.append('## %d · %s %s' % (i, r['id'], '' if r['ok'] else '❌ 失败'))
        lines.append('')
        lines.append('> %s' % r['question'])
        lines.append('')
        if r['ok'] and r['rec']:
            rec = r['rec']
            lines.append('**本周结论**（报告第一段，全文见 `%s`）' % rec.get('report_file', ''))
            lines.append('')
            lines.append(first_paragraph(os.path.join(BASE, rec.get('report_file', ''))))
            lines.append('')
            lines.append('| 材料 | 引用 | 编造 | 冲突待拍板 | 重写 | 花费 |')
            lines.append('|---|---|---|---|---|---|')
            lines.append('| %d 篇 | %d 处 | %d | %d | %d 次 | ¥%.4f |'
                         % (rec.get('materials', 0), rec.get('cites', 0), rec.get('bad', 0),
                            rec.get('todo', 0), rec.get('rewrite', 0), rec.get('cost', 0) or 0))
        else:
            lines.append('**失败**：退出码 %d（1 = 任务出错 / 2 = 环境没配好 / 124 = 超时）' % r['code'])
            lines.append('')
            lines.append('```')
            lines.append((r.get('tail') or '').strip()[-600:])
            lines.append('```')
        lines.append('')

    lines += ['## 跟上周比', '',
              '上周周报：`reports/watchlist_%s.md`（没有就是第一次跑）'
              % time.strftime('%Y-%m-%d', time.localtime(time.time() - 7 * 86400)),
              '',
              '> 程序只负责把两周的结论摆在一起，**不做语义判断**（"哪句变了"要人看）。',
              '> 这不是偷懒：让程序判断"这周和上周的结论有什么不同"，误判率比人高得多。',
              '',
              '---', '',
              '日志：`%s`' % log_path]

    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    return path


def write_alert(results, log_path):
    """有失败就写一个显眼的告警文件。

    ★ 为什么不发邮件：本地单机、没有可用的发信凭据。发不出去的告警等于没有告警，
      所以选一个【一定会被看见】的方式：项目根目录下一个大写的 txt。
      真上线到服务器时，这里换成企业微信/邮件 webhook 即可（接口留好了）。"""
    day = time.strftime('%Y-%m-%d')
    path = os.path.join(BASE, '告警_%s.txt' % day)
    bad = [r for r in results if not r['ok']]
    with open(path, 'w', encoding='utf-8') as f:
        f.write('Veritas 每周监控有 %d 条失败（%s）\n\n' % (len(bad), day))
        for r in bad:
            f.write('- [%s] 退出码 %d\n  %s\n' % (r['id'], r['code'], r['question']))
        f.write('\n怎么处理：\n'
                '1) 看日志：%s\n'
                '2) 常见原因：大模型 key 过期/欠费、搜索 API 额度用完、网络不通\n'
                '3) 修好后可手动补跑：双击【Veritas_跑监控清单.cmd】\n' % log_path)
    return path


def main():
    dry = '--dry-run' in sys.argv
    only = None
    if '--only' in sys.argv:
        i = sys.argv.index('--only')
        if i + 1 < len(sys.argv):
            only = sys.argv[i + 1]
    cfg_path = None
    if '--cfg' in sys.argv:                 # 换一份清单（以后想做"求职清单""技术清单"两份就跑两次）
        i = sys.argv.index('--cfg')
        if i + 1 < len(sys.argv):
            cfg_path = sys.argv[i + 1]

    cfg = load_cfg(cfg_path)
    d = dict(cfg.get('defaults') or {})
    d.setdefault('facets', 3)
    d.setdefault('workers', 3)
    d.setdefault('budget', 0.15)
    items = [x for x in cfg.get('items', []) if x.get('enabled', True)]
    if only:
        items = [x for x in items if x['id'] == only]
    total_budget = cfg.get('budget_total', d['budget'] * len(items))

    print('=' * 70)
    print(' 求真 Veritas · 每周监控清单')
    print('=' * 70)
    print(' 配置：%s' % cfg.get('schedule', {}))
    print(' 本次要跑 %d 条，整体上限 ¥%.2f' % (len(items), total_budget))
    for x in items:
        print('   · [%s] %s' % (x['id'], x['question']))
    if dry:
        print('\n --dry-run：只看清单，不跑、不花钱。')
        return 0

    log_path, f = log_open()
    say(f, '\n===== watchlist 开始 %s =====' % time.strftime('%Y-%m-%d %H:%M:%S'))
    t0 = time.time()
    results, cost = [], 0.0

    for x in items:
        # ★ 整体预算闸：一条还没跑但钱已经不够了 → 剩下的不跑，如实记下来
        if cost + d['budget'] > total_budget:
            say(f, '\n ⚠ 整体预算不够了（已花 ¥%.4f / 上限 ¥%.2f）→ 跳过剩余任务'
                % (cost, total_budget))
            results.append({'id': x['id'], 'question': x['question'], 'ok': False,
                            'code': 3, 'secs': 0.0, 'rec': None,
                            'tail': '整体预算不足，未执行'})
            continue
        r = run_one(x, d, f)
        cost += (r['rec'].get('cost') or 0) if r['rec'] else 0
        results.append(r)

    secs = time.time() - t0
    okn = sum(1 for r in results if r['ok'])
    say(f, '\n%s' % ('=' * 70))
    say(f, ' 汇总：%d/%d 成功，总花费 ¥%.4f，用时 %.1f 秒' % (okn, len(results), cost, secs))
    say(f, '%s' % ('=' * 70))

    path = write_report(results, cost, cfg, log_path)
    say(f, ' 周报：%s' % path)

    bad = [r for r in results if not r['ok']]
    if bad:
        ap = write_alert(results, log_path)
        say(f, ' ⚠ 有 %d 条失败 → 告警文件：%s' % (len(bad), ap))
    say(f, ' 日志：%s' % log_path)
    f.close()

    # ★ 退出码：定时任务靠它判断"这次要不要喊人"
    return 0 if not bad else 1


if __name__ == '__main__':
    sys.exit(main())
