# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 配搜索源（做什么的：给 Veritas 装上"眼睛"）
=========================================================

【一句话】
 把免费搜索 API 的 key 存进本机的 .env 文件，然后当场试一次，确认能用。

【为什么非配不可 —— 本人 2026-10-31 实测结论】

 不配 key 时，Veritas 只能去爬搜索引擎，而实测结果是：
     百度 → 只返回「百度安全验证」页（等 45 秒也不恢复）
     360  → 只返回「访问异常」页
     Bing → 活着，但问"成都 AI Agent 创业公司"，
            它把"成都"理解成旅游意图，返回的全是
            「成都市_百度百科」「成都旅游攻略」「成都市人民政府」
     Mojeek / DuckDuckGo / SearXNG → 403 或根本连不上

 也就是说：**不配 key，Veritas 拿不到靠谱的中文材料。**

【三个选一个就行（都免费、都不用信用卡）】

 ┌──────────────────────────────────────────────────────────┐
 │ ① 博查（推荐）  中文最强、国内、不用科学上网               │
 │    去 https://open.bochaai.com/  → 微信扫码登录            │
 │    → 左边「API Key 管理」→ 创建密钥 → 复制（sk- 开头）      │
 │    免费额度：量级最大，个人研究够用                        │
 ├──────────────────────────────────────────────────────────┤
 │ ② Tavily       专为 AI Agent 做的搜索，自带摘要            │
 │    去 https://tavily.com/ → 注册 → 复制（tvly- 开头）      │
 │    免费额度：1000 次/月                                    │
 ├──────────────────────────────────────────────────────────┤
 │ ③ Brave        独立索引，新闻时效好                        │
 │    去 https://brave.com/search/api/ → 注册 → 复制          │
 │    免费额度：约 2000 次/月                                 │
 └──────────────────────────────────────────────────────────┘

【注意】
 .env 只存在你自己电脑上，别发给别人、别贴进聊天窗口。
"""

import os
import io
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

BASE = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE, '.env')

CHOICES = [
    ('1', '博查', 'BOCHA_API_KEY', 'sk-', 'https://open.bochaai.com/'),
    ('2', 'Tavily', 'TAVILY_API_KEY', 'tvly-', 'https://tavily.com/'),
    ('3', 'Brave', 'BRAVE_API_KEY', '', 'https://brave.com/search/api/'),
]


def read_env():
    lines = []
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, 'r', encoding='utf-8') as f:
            lines = f.read().splitlines()
    return lines


def write_env_key(name, value):
    """把 key 写进 .env。已有的其他行原样保留，同名的只改那一行"""
    lines = read_env()
    out, done = [], False
    for ln in lines:
        if ln.strip().startswith(name + '='):
            out.append('%s=%s' % (name, value))
            done = True
        else:
            out.append(ln)
    if not done:
        if out and out[-1].strip():
            out.append('')
        out.append('%s=%s' % (name, value))
    with open(ENV_PATH, 'w', encoding='utf-8') as f:
        f.write('\n'.join(out) + '\n')


def masked(v):
    if len(v) <= 10:
        return v[:3] + '***'
    return '%s…%s（共 %d 位）' % (v[:6], v[-4:], len(v))


def main():
    print('=' * 70)
    print(' 给 Veritas 配一个搜索源（免费的）')
    print('=' * 70)
    print()
    print(' 现在这台机器上的状态：')
    import search_hub as SH
    any_ok = False
    for num, cn, kn, prefix, url in CHOICES:
        v = SH.key_of(kn)
        if v:
            any_ok = True
            print('   ✔ %-6s 已配：%s' % (cn, masked(v)))
        else:
            print('   ✘ %-6s 没配' % cn)
    print()
    if any_ok:
        print(' 已经能用了。想换/想再加一个也行，继续往下走就会覆盖。')
        print()

    print(' 你想配哪个？')
    for num, cn, kn, prefix, url in CHOICES:
        print('   [%s] %-6s  去 %s' % (num, cn, url))
    print('   [q] 先不配，直接退出')
    print()
    pick = input(' 请输入 1 / 2 / 3（或 q 退出）: ').strip()
    if pick.lower() == 'q':
        print(' 好的，没改动任何东西。')
        return

    item = None
    for c in CHOICES:
        if c[0] == pick:
            item = c
    if not item:
        print(' ✗ 没看懂你输入的是啥，退出。')
        return
    _num, cn, kn, prefix, url = item

    print()
    print(' 好，配【%s】。' % cn)
    print(' 步骤：打开 %s → 注册/扫码登录 → 找到 API Key → 复制' % url)
    print()
    key = input(' 把复制到的 key 粘在这里，然后回车：\n > ').strip()
    if not key:
        print(' ✗ 啥也没粘，退出。')
        return
    if prefix and not key.startswith(prefix):
        print(' ⚠ 一般来说 %s 的 key 是 %s 开头的，你这个是 %s 开头。'
              % (cn, prefix, key[:5]))
        sure = input('   确定要用吗？（y 继续 / 其他键放弃）: ').strip().lower()
        if sure != 'y':
            print(' 已放弃，没改动任何东西。')
            return

    write_env_key(kn, key)
    print()
    print(' ✔ 已经写进 %s' % ENV_PATH)
    print('   （这个文件只在你电脑上，别外传）')

    # 当场试一次，确认真的能用
    print()
    print(' 现在当场试一次，确认能用 ...')
    import importlib
    importlib.reload(SH)
    SH._ENV.clear()          # 让它重新读一次 .env
    t0 = time.time()
    try:
        src, rows, note = SH.search('成都 AI Agent 创业公司')
        print()
        print(' 用了 %.1f 秒，源 = %s，拿到 %d 条' % (time.time() - t0, src, len(rows)))
        if note:
            print(' 备注：%s' % note)
        for i, (t, u, s) in enumerate(rows[:5], 1):
            print('   [%d] %s' % (i, t[:58]))
            print('       %s' % u[:96])
        if rows:
            print()
            print(' ✔ 成了！现在双击【Veritas_问一个问题.cmd】，问啥都能查到材料了。')
        else:
            print()
            print(' ✗ 还是没查到。检查一下 key 有没有复制全，或者换个源试试。')
    except Exception as e:
        print(' 试的时候出错了：%s %s' % (type(e).__name__, e))


if __name__ == '__main__':
    main()
