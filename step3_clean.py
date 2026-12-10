# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 第 3 格：把网页洗干净
=========================================================

【这一格要解决的问题】
 第 2 格的土办法只会"删尖括号"，它分不清【导航栏】和【正经文章】。
 所以东方财富那篇洗出来开头是：
     财经 焦点 股票 新股 期指 期权 行情 数据 全球 美股 ...
 全是导航。这一格我们就治这个。

【核心思路（这一格唯一要记住的一句）】
     正经文章 = 字多、链接少
     导航栏   = 字少、全是链接
 于是给每一行算一个"链接占比"，超标的整行扔掉。就这么朴素，但真的管用。

【代码一共干五件事】
 ① 搜索   ：复用第 2 格的功能（真实网址藏在 data-mdurl 里那套）
 ② 抓网页 ：下载 HTML，并且【存到本地 cache】，第二次跑不再联网
 ③ 土办法 ：第 2 格那套，留着当对照组（让您看见它有多脏）
 ④ 密度法 ：本格主角，自己手写，按"文字密度 + 链接占比"挑正文
 ⑤ 专业库 ：trafilatura（如果装上了），当标杆，看看我们差多少

【怎么跑】
 双击 step3.cmd，或者命令行：python step3_clean.py 您想问的话
"""

import os
import re
import sys
import html
import time
import hashlib
from urllib.parse import quote, urlsplit
import requests

# ============ 可以随便改的旋钮 ============
TOP_N = 8        # 搜索返回几条
FETCH_N = 3      # 抓前几篇
TIMEOUT = 12     # 每个请求最多等几秒
SHOW = 400       # 每篇正文打印多少字

# ↓↓↓ 这三个就是"密度法"的全部参数，改它们能直接看到效果变化 ↓↓↓
MIN_LINE = 12        # 少于这个字数的行，多半是导航碎片，扔掉
LINK_RATIO = 0.50    # 一行里超过 50% 的字都在链接里 → 认定是导航，扔掉
MIN_BLOCK = 120      # 连成一片的正文少于这个字数，认定为"不是正文主体"
SHORT_NO_PUNCT = 28  # 短于这个字数、又没有句号的行 → "相关推荐"这类列表，扔掉
# ==========================================

# 一句话说完了的标志。正经段落都带这个，"相关推荐"的标题从来不带
END_PUNCT = '。！？…．.!?；;'

DEFAULT_QUERY = '具身智能 机器人公司 融资'
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache')

UA = {
    'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                   '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'),
    'Accept-Language': 'zh-CN,zh;q=0.9',
}

# 这些标签出现的地方，意味着"这里换行了"
BLOCK_TAGS = r'p|div|br|li|tr|h1|h2|h3|h4|h5|h6|article|section|blockquote|td|table'

# 正文里几乎不会出现的词，出现就整段砍掉
JUNK_WORDS = [
    'var ', 'function(', 'function ()', 'document.', 'window.', 'addEventListener',
    'javascript', 'cookie', 'Copyright', '版权所有', '京ICP', '沪ICP', '粤ICP',
    '责任编辑', '上一篇', '下一篇', '分享到', '扫一扫', '点击登录', '立即下载',
    '免责声明', '返回顶部', '查看更多', '微信公众号', '举报', '不良信息',
]


# ------------------------------------------------------------------
# 第 1 步：搜索（跟第 2 格一样，360 为主、Bing 兜底）
# ------------------------------------------------------------------
def search_360(q, n=TOP_N):
    url = 'https://www.so.com/s?q=' + quote(q)
    r = requests.get(url, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    blocks = re.findall(r'<li class="res-list.*?</li>', r.text, flags=re.S)
    out = []
    for b in blocks:
        m = re.search(r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, flags=re.S)
        if not m:
            continue
        title = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '', m.group(2)))).strip()
        if not title:
            continue
        dm = re.search(r'data-mdurl="([^"]+)"', b)
        link = html.unescape(dm.group(1) if dm else m.group(1))
        if not link.startswith('http'):
            continue
        out.append((title, link))
        if len(out) >= n:
            break
    return out


def search_bing(q, n=TOP_N):
    url = 'https://www.bing.com/search?q=' + quote(q) + '&setlang=zh-CN'
    r = requests.get(url, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    out = []
    for b in re.findall(r'<li class="b_algo".*?</li>', r.text, flags=re.S):
        m = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, flags=re.S)
        if not m:
            continue
        title = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '', m.group(2)))).strip()
        out.append((title, html.unescape(m.group(1))))
        if len(out) >= n:
            break
    return out


def search(q):
    for name, fn in [('360 搜索', search_360), ('Bing', search_bing)]:
        try:
            res = fn(q)
            if res:
                return name, res
        except Exception as e:
            print('   （%s 挂了：%s，换下一个源）' % (name, type(e).__name__))
    return None, []


# ------------------------------------------------------------------
# 第 2 步：抓网页 + 本地缓存（第二次跑不再联网，秒开）
# ------------------------------------------------------------------
# 这些后缀根本不是网页 —— 下载回来是二进制，硬洗只会得到一屏乱码。
# 2026-10-31 实测踩到：博查搜到一份《中国AI Agent行业发展现状》PDF（.pdf），
# 我们把它当 HTML 洗，结果"证据块"里全是乱码字符，模型还得硬着头皮引用它。
# 真实的做法是：认怂，明确记一条"这个文件类型我们处理不了"，而不是喂垃圾下去。
BINARY_EXT = ('.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx',
              '.zip', '.rar', '.7z', '.exe', '.dmg',
              '.png', '.jpg', '.jpeg', '.gif', '.webp', '.mp4', '.mp3')


def looks_like_binary(url):
    """这个网址是不是一份文件（而不是网页）？只看后缀，够快也够准"""
    try:
        path = urlsplit(url).path.lower()
    except Exception:
        return False
    return path.endswith(BINARY_EXT)


def fetch_raw(url):
    """抓原始 HTML。抓过的存进 cache 目录，下次直接读盘。返回 (真实网址, HTML, 是否缓存命中)

    抓不到/不是网页 → 返回 (url, None, False)，让调用方决定怎么降级"""
    # 【第 4 格补的第一重保险】不是网页就直接认怂，别浪费一次请求
    if looks_like_binary(url):
        return url, None, False

    if not os.path.isdir(CACHE_DIR):
        os.makedirs(CACHE_DIR, exist_ok=True)
    key = hashlib.md5(url.encode('utf-8', 'ignore')).hexdigest()[:16]
    path = os.path.join(CACHE_DIR, key + '.html')

    if os.path.exists(path):                      # 缓存命中：不联网
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            return url, f.read(), True

    # 【第 4 格补的兜底】原来这里没有 try：抓某个网页时只要 SSL 握手失败/
    # 连接被拒/DNS 报错，异常会直接冒出去，把【整个研究任务】带崩 ——
    # 一个坏网页害死一份报告。真实网络里这种网页有两三成，必须单个吞掉。
    try:
        r = requests.get(url, headers=UA, timeout=TIMEOUT)
    except Exception:
        return url, None, False
    if r.status_code != 200:
        return url, None, False
    ct = r.headers.get('content-type', '').lower()
    if 'charset' not in ct:
        r.encoding = r.apparent_encoding or r.encoding
    raw = r.text[:400000]
    try:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(raw)
    except Exception:
        pass
    return r.url, raw, False


# ------------------------------------------------------------------
# 第 3 步：土办法（第 2 格那套）——留着当对照组
# ------------------------------------------------------------------
def naive_text(raw):
    t = re.sub(r'<script[\s\S]*?</script>', ' ', raw, flags=re.I)
    t = re.sub(r'<style[\s\S]*?</style>', ' ', t, flags=re.I)
    t = re.sub(r'<noscript[\s\S]*?</noscript>', ' ', t, flags=re.I)
    t = re.sub(r'<svg[\s\S]*?</svg>', ' ', t, flags=re.I)
    t = re.sub(r'<!--[\s\S]*?-->', ' ', t)
    t = re.sub(r'<[^>]+>', ' ', t)
    t = html.unescape(t)
    t = re.sub(r'[ \t　]+', ' ', t)
    t = re.sub(r'\n\s*\n+', '\n', t)
    return t.strip()


# ------------------------------------------------------------------
# 第 4 步：密度法（本格主角，纯手写）
# ------------------------------------------------------------------
def strip_boxes(raw):
    """先把整块的垃圾（脚本、样式、注释、图片）整个挖掉 —— 这些地方的
    文字根本不可能显示在页面上，留着只会污染统计"""
    # 先把原稿里的换行抹平！
    # 真实网页的标签经常自己带着换行（<a href="..."
    #                              style="...">），
    # 不抹平的话，一个 <a> 标签会被我们切成两"行"，两边都删不干净，
    # 于是裸标签就漏进正文里了（本人实测踩到过）。
    # HTML 根本不在乎换行，换行只应该在块级标签处产生 —— 所以抹平是安全的。
    t = raw.replace('\r', ' ').replace('\n', ' ')
    t = re.sub(r'<script[\s\S]*?</script>', ' ', t, flags=re.I)
    t = re.sub(r'<style[\s\S]*?</style>', ' ', t, flags=re.I)
    t = re.sub(r'<noscript[\s\S]*?</noscript>', ' ', t, flags=re.I)
    t = re.sub(r'<svg[\s\S]*?</svg>', ' ', t, flags=re.I)
    t = re.sub(r'<head[\s\S]*?</head>', ' ', t, flags=re.I)
    t = re.sub(r'<!--[\s\S]*?-->', ' ', t)
    return t


def to_text(s):
    """把一小段 HTML 变成纯文字"""
    s = re.sub(r'<[^>]+>', '', s)
    s = html.unescape(s)
    s = re.sub(r'[\s　]+', ' ', s)
    return s.strip()


def split_lines(t):
    """按块级标签切成一行一行。切完的每一"行"仍然带着内联标签（比如 <a>），
    因为下面要靠 <a> 来算链接占比"""
    t = re.sub(r'</?(?:%s)[^>]*>' % BLOCK_TAGS, '\n', t, flags=re.I)
    return [x.strip() for x in t.split('\n')]


def line_link_ratio(frag):
    """这一行里，有多少比例的字是被 <a> 包着的？
    导航栏整行都是链接 → 比例接近 1；正文一句里偶尔一两个链接 → 比例很低"""
    links = re.findall(r'<a\b[^>]*>([\s\S]*?)</a>', frag, flags=re.I)
    link_len = sum(len(to_text(x)) for x in links)
    all_len = len(to_text(frag))
    if all_len == 0:
        return 1.0, 0, 0
    return link_len / all_len, link_len, all_len


def is_junk(text):
    for w in JUNK_WORDS:
        if w in text:
            return True
    return False


def density_extract(raw):
    """密度法正文抽取。返回 (正文, 统计字典)"""
    t = strip_boxes(raw)
    lines = split_lines(t)

    kept = []
    dropped_tail = 0
    for idx, frag in enumerate(lines):
        text = to_text(frag)
        if len(text) < MIN_LINE:
            continue                                   # 太短 → 导航碎片
        ratio, _, _ = line_link_ratio(frag)
        if ratio > LINK_RATIO:
            continue                                   # 整行都是链接 → 导航
        if is_junk(text):
            continue                                   # 版权/JS/责编 → 垃圾
        # 网页底部的"相关推荐"全是没有句号的短标题，正经段落都以句号收尾。
        # 前两行（标题、日期）豁免，它们本来就没句号。
        if idx >= 2 and len(text) < SHORT_NO_PUNCT and not any(p in text for p in END_PUNCT):
            dropped_tail += 1
            continue
        kept.append(text)

    buf = ''
    for x in kept:
        buf = (buf + '\n' + x) if buf else x
    # 简单做法：整体拼接后，砍掉头部和尾部那些明显是残骸的短碎片
    paragraphs = [p for p in buf.split('\n') if len(p) >= 2]
    body = '\n'.join(paragraphs)
    if len(body) < MIN_BLOCK:
        body = ''
    stats = {
        'lines_total': len(lines),
        'lines_kept': len(kept),
        'dropped_tail': dropped_tail,
        'chars': len(body),
    }
    return body, stats


# ------------------------------------------------------------------
# 第 5 步：专业库（标杆）—— 装上了才用
# ------------------------------------------------------------------
def pro_extract(raw):
    try:
        import trafilatura
        txt = trafilatura.extract(raw, include_comments=False,
                                  include_tables=False, favor_recall=True)
        return txt or ''
    except Exception:
        return ''


# ==========================================
# 发布日期抽取（第 12 格 · 2026-11-09）
# ==========================================
#
# 【为什么要有它】
# 第 11 格的周报里，两条问「最近新增 / 现在」的监控任务都只能答「未确认」——
# 因为抓回来的材料没有发布日期，程序凭什么说"最近"？
# 没有日期的语料，只能谈"是什么"，不能谈"什么时候变的"。
#
# 【怎么找（优先级从高到低，仿业界通用做法）】
#   ① JSON-LD 里的 datePublished —— schema.org 标准，新闻站/大部分 CMS 都输出
#   ② <meta> 里的 article:published_time / datePublished / pubdate 等
#   ③ <time datetime="..."> —— HTML5 语义标签
#   ④ 网址里的 /2026/11/03/ —— 最弱，只在前三条都落空时用
#
# 【铁律：找不到就是找不到】
# 宁可返回 None，也绝不拿正文里随便一个年份凑数。
# 拿假日期去支撑"最近"，比没有日期更糟——那是编。

import datetime as _dt

_DATE_KEYS_HIGH = ('datePublished', 'article:published_time', 'pubdate', 'publishdate',
                   'publish_date', 'create_date', 'createdate', 'dc.date.issued')
_DATE_KEYS_LOW = ('article:modified_time', 'dateModified', 'lastmod', 'last-modified')


def _norm_date(s):
    """把各种写法归一成 YYYY-MM-DD。认不出、或离谱（未来/上古）→ None。"""
    if not s:
        return None
    s = str(s).strip()[:60]
    m = re.search(r'(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})', s)
    if m:
        y, mo, d = (int(x) for x in m.groups())
    else:
        m = re.search(r'(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)', s)
        if not m:
            return None
        y, mo, d = (int(x) for x in m.groups())
    try:
        dt = _dt.date(y, mo, d)
    except ValueError:
        return None
    today = _dt.date.today()
    # 未来 45 天以外的、2000 年以前的，一律当"这不是发布日期"（版本号/价格/编号的常见长相）
    if dt.year < 2000 or dt > today + _dt.timedelta(days=45):
        return None
    return dt.strftime('%Y-%m-%d')


def extract_date(raw, url=''):
    """从网页源码里找发布日期。返回 (YYYY-MM-DD 或 None, 来源说明)。"""
    if not raw:
        return None, ''
    head = raw[:200000]          # 日期标记总在头部；只看前 200KB，别在大文件上磨

    # ① JSON-LD（schema.org）
    for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>',
                         head, re.S | re.I):
        blob = m.group(1)
        for key in ('datePublished', 'dateCreated'):
            mm = re.search(r'"%s"\s*:\s*"([^"]+)"' % key, blob)
            if mm:
                d = _norm_date(mm.group(1))
                if d:
                    return d, 'json-ld'

    # ② <meta>：先找"发布"类，再找"修改"类
    tags = re.findall(r'<meta\b[^>]*>', head, re.I)
    for keys in (_DATE_KEYS_HIGH, _DATE_KEYS_LOW):
        for tag in tags:
            low = tag.lower()
            if not any(k.lower() in low for k in keys):
                continue
            c = re.search(r'content\s*=\s*["\']([^"\']+)', tag, re.I)
            if c:
                d = _norm_date(c.group(1))
                if d:
                    return d, 'meta' + ('(修改时间)' if keys is _DATE_KEYS_LOW else '')

    # ③ <time datetime="...">
    for m in re.finditer(r'<time\b[^>]*datetime\s*=\s*["\']([^"\']+)', head, re.I):
        d = _norm_date(m.group(1))
        if d:
            return d, 'time'

    # ④ 网址里的日期（最弱）
    d = _norm_date(url or '')
    if d:
        return d, 'url'
    return None, ''


def main():
    q = ' '.join(sys.argv[1:]).strip() or DEFAULT_QUERY

    print('=' * 70)
    print('第 3 格：把网页洗干净（土办法 vs 自己写的密度法 vs 专业库）')
    print('=' * 70)
    print('您的问题：%s' % q)
    print('-' * 70)

    src, results = search(q)
    if not results:
        print('搜索全挂了，检查网络再试。')
        return
    print('搜索源：%s   拿到 %d 条结果' % (src, len(results)))
    print('=' * 70)

    for i, (title, link) in enumerate(results[:FETCH_N], 1):
        real, raw, cached = fetch_raw(link)
        print('\n[%d] %s' % (i, title[:58]))
        print('    %s' % real[:92])
        if raw is None:
            print('    ✗ 没抓到（网站拒绝或超时）')
            continue
        print('    缓存：%s   原始 HTML %d 字' % ('读本地缓存（没联网）' if cached else '刚联网抓的', len(raw)))

        a = naive_text(raw)
        b, st = density_extract(raw)
        c = pro_extract(raw)

        print('    ┌ 土办法（第2格）：%5d 字   开头→ %s' % (len(a), a[:60].replace('\n', ' ')))
        print('    ├ 密度法（本格） ：%5d 字   开头→ %s' % (len(b), b[:60].replace('\n', ' ')))
        if c:
            print('    └ 专业库标杆   ：%5d 字   开头→ %s' % (len(c), c[:60].replace('\n', ' ')))
        print('      密度法统计：原 %d 行 → 留下 %d 行（另扔掉 %d 行没句号的短标题）'
              % (st['lines_total'], st['lines_kept'], st['dropped_tail']))
        print('    ' + '-' * 66)
        print('    【密度法洗出来的正文（最多 %d 字，按整行截断）】' % SHOW)
        used = 0
        for line in b.split('\n'):
            if used >= SHOW:
                print('      ...（后面还有 %d 字）' % (len(b) - used))
                break
            print('      ' + line)
            used += len(line) + 1
        time.sleep(0.3)

    print('\n' + '=' * 70)
    print('看明白了吗：同样的网页，三种洗法出来的东西完全不一样。')
    print('网页抓下来存在 cache\\ 里了，再跑同一个问题不会再联网。')
    print('=' * 70)


if __name__ == '__main__':
    main()
