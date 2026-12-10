# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 第 2 格：接真实互联网
=========================================================

【这一格要解决的问题】
 第 1 格只能在您自己电脑里翻文件。这一格让它真正上网：
   一句话 → 搜出 10 条真实结果 → 再把这些网页洗成干净正文。

【代码一共干四件事】
 ① 搜索   ：去搜索引擎拿结果（标题 + 网址 + 摘要）
 ② 抓网页 ：把那个网址的 HTML 原样下载回来
 ③ 洗正文 ：把 HTML 里的脚本、样式、标签全剥掉，只留下人能读的字
 ④ 兜底   ：任何一步失败都不让程序崩，降级后继续跑

【数据源（都是本人在您机器上实测过的，2026-10-27）】
 主力 = 360 搜索(so.com) ：连打 3 次全稳，中文结果最准
 备胎 = Bing            ：中文会拆成单字（查"具身智能"它去查"具"的汉语字典），
                          但英文技术词极准，所以留着当备胎
 已弃 = 搜狗            ：第一次能用，连着请求就丢反爬验证页（5444 字节全是 JS）
 已弃 = DuckDuckGo      ：您这台机器连不上（ConnectTimeout）

【怎么跑】
 双击 step2.cmd，或者命令行：python step2_web.py 您想问的话
"""

import re
import html
import sys
import time
from urllib.parse import quote
import requests

# ============ 四个可以随便改的旋钮 ============
TOP_N = 10      # 搜索返回几条
FETCH_N = 3     # 前几条要去抓正文（抓网页慢，所以少抓几条）
TIMEOUT = 12    # 每个请求最多等几秒（真实网络会卡死，必须有这个）
SNIPPET = 300   # 正文打印多少字
DEFAULT_QUERY = '具身智能 机器人公司 融资'   # 双击 .cmd 时默认查这个
# ==============================================

MAX_PAGE_CHARS = 400000   # 单个网页最多读多少字

# 伪装成浏览器。不这么做，很多网站直接 403 把我们拒之门外
UA = {
    'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                   '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'),
    'Accept-Language': 'zh-CN,zh;q=0.9',
}


def search_360(q, n=TOP_N):
    """主力搜索源：360(so.com)。返回 [(标题, 网址, 摘要), ...]"""
    url = 'https://www.so.com/s?q=' + quote(q)
    r = requests.get(url, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    # 360 的每条结果都包在 <li class="res-list ..."> 里
    blocks = re.findall(r'<li class="res-list.*?</li>', r.text, flags=re.S)
    out = []
    for b in blocks:
        m = re.search(r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, flags=re.S)
        if not m:
            continue
        title = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '', m.group(2)))).strip()
        if not title:
            continue
        # 360 把【真实网址】藏在 data-mdurl 里；href 只是它自己的跳转壳，
        # 直接抓 href 会拿到一段没内容的 JS 跳转页（本人实测：正文 0 字）
        dm = re.search(r'data-mdurl="([^"]+)"', b)
        link = html.unescape(dm.group(1) if dm else m.group(1))
        # 摘要：先找专门的摘要区，找不到就抓第一个 <p>
        sm = re.search(r'<(?:p|div)[^>]*class="[^"]*res-(?:desc|rich)[^"]*"[^>]*>(.*?)</(?:p|div)>',
                       b, flags=re.S)
        if not sm:
            sm = re.search(r'<p[^>]*>(.*?)</p>', b, flags=re.S)
        snip = ''
        if sm:
            snip = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '', sm.group(1)))).strip()
        if not link.startswith('http'):
            continue
        out.append((title, link, snip))
        if len(out) >= n:
            break
    return out


def search_bing(q, n=TOP_N):
    """备胎搜索源：Bing。中文会拆成单字，但英文技术词很准"""
    url = 'https://www.bing.com/search?q=' + quote(q) + '&setlang=zh-CN'
    r = requests.get(url, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    blocks = re.findall(r'<li class="b_algo".*?</li>', r.text, flags=re.S)
    out = []
    for b in blocks:
        m = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, flags=re.S)
        if not m:
            continue
        link = html.unescape(m.group(1))
        title = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '', m.group(2)))).strip()
        pm = re.search(r'<p[^>]*>(.*?)</p>', b, flags=re.S)
        snip = re.sub(r'\s+', ' ', html.unescape(
            re.sub(r'<[^>]+>', '', pm.group(1)))).strip() if pm else ''
        out.append((title, link, snip))
        if len(out) >= n:
            break
    return out


def search(q):
    """先试 360，360 挂了自动换 Bing —— 这一步叫【降级】，是生产系统的保命设计"""
    for name, fn in [('360 搜索', search_360), ('Bing', search_bing)]:
        try:
            res = fn(q)
            if res:
                return name, res
            print('   （%s 这次一条都没给，换下一个源）' % name)
        except Exception as e:
            print('   （%s 挂了：%s，换下一个源）' % (name, type(e).__name__))
    return None, []


def html_to_text(raw):
    """把 HTML 洗成人能读的正文。真实网页脏得超乎想象，这一步必须狠"""
    t = re.sub(r'<script[\s\S]*?</script>', ' ', raw, flags=re.I)
    t = re.sub(r'<style[\s\S]*?</style>', ' ', t, flags=re.I)
    t = re.sub(r'<noscript[\s\S]*?</noscript>', ' ', t, flags=re.I)
    t = re.sub(r'<svg[\s\S]*?</svg>', ' ', t, flags=re.I)
    t = re.sub(r'<!--[\s\S]*?-->', ' ', t)
    t = re.sub(r'<[^>]+>', ' ', t)          # 剩下的尖括号全删
    t = html.unescape(t)                    # &nbsp; &amp; 这类还原成正常字符
    t = re.sub(r'[ \t　]+', ' ', t)
    t = re.sub(r'\n\s*\n+', '\n', t)
    return t.strip()


def fetch_page(url):
    """抓一个网页，洗干净。返回 (真实网址, 正文, 原始长度)；失败返回 (url, None, 原因)"""
    try:
        r = requests.get(url, headers=UA, timeout=TIMEOUT)
        if r.status_code != 200:
            return url, None, 'HTTP %d（网站不给我们看）' % r.status_code
        # 中文网页经常不声明编码，requests 一猜错就满屏乱码，所以要兜一下
        ct = r.headers.get('content-type', '').lower()
        if 'charset' not in ct:
            r.encoding = r.apparent_encoding or r.encoding
        raw = r.text[:MAX_PAGE_CHARS]
        return r.url, html_to_text(raw), len(raw)
    except Exception as e:
        return url, None, '%s（多半是超时或网站拒绝）' % type(e).__name__


def main():
    q = ' '.join(sys.argv[1:]).strip()
    if not q:
        # 双击 .cmd 时没人能打字，所以给一个默认问题。
        # 想查别的：命令行跑 python step2_web.py 您想问的话
        q = DEFAULT_QUERY

    print('=' * 68)
    print('第 2 格：接真实互联网')
    print('=' * 68)
    print('您的问题：%s' % q)
    print('-' * 68)

    # ---------- 第 1 步：搜索 ----------
    print('【第 1 步】去搜索引擎拿结果 ...')
    src, results = search(q)
    if not results:
        print('   两个源都失败了。检查网络，或者换个说法再试。')
        return
    print('   源：%s   拿到 %d 条' % (src, len(results)))
    print('-' * 68)
    for i, (title, link, snip) in enumerate(results, 1):
        print('[%d] %s' % (i, title[:60]))
        print('    网址：%s' % link[:88])
        if snip:
            print('    摘要：%s' % snip[:100])
        print()

    # ---------- 第 2 步：抓正文 ----------
    print('=' * 68)
    print('【第 2 步】把前 %d 个网页洗成干净正文（这步慢，每条要 1-3 秒）...' % FETCH_N)
    print('=' * 68)

    ok = 0
    total_clean = 0
    for i, (title, link, snip) in enumerate(results[:FETCH_N], 1):
        real_url, text, info = fetch_page(link)
        print('[%d] %s' % (i, title[:56]))
        print('    真实网址：%s' % real_url[:88])
        if text is None:
            print('    ✗ 没抓到 —— %s' % info)
            if snip:
                print('      （降级：用搜索摘要顶上）%s' % snip[:100])
        else:
            ok += 1
            total_clean += len(text)
            cut = ''
            if isinstance(info, int) and info > 0:
                cut = '（砍掉了 %.0f%% 的垃圾）' % (100 - 100.0 * len(text) / info)
            print('    ✓ 原 HTML %s 字 → 洗干净 %d 字 %s' % (info, len(text), cut))
            print('    正文开头：%s ...' % text[:SNIPPET].replace('\n', ' '))
        print()
        time.sleep(0.5)   # 别把人家网站惹毛，真实爬虫必须限速

    print('=' * 68)
    print('成功拿到 %d/%d 篇正文，合计约 %d 字。' % (ok, FETCH_N, total_clean))
    print('现在您手上有了【真实的、今天的】材料 —— 下一格才轮到模型出场。')
    print('=' * 68)


if __name__ == '__main__':
    main()
