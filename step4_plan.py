# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 第 4 格：让它学会"拆问题"
=========================================================

【这一格要解决的问题】
 前三格我们只会干一件事：您给一句话，它原封不动拿去搜。
 但真实的研究型问题从来不是一句话能搜明白的 —— 比如
     "北京做具身智能的公司有哪些，融到第几轮，招什么岗"
 这么一句直接丢给搜索引擎，它只能给您一堆泛泛而谈的清单页。

 人是怎么干的？先把它拆成几个小问题：
     ① 北京具身智能公司有哪些（名单）
     ② 各自融到第几轮、估值多少（数字）
     ③ 最近半年有什么新动态（时效）
     ④ 在招什么岗、门槛卡在哪（落地）
 每个小问题单独去搜，搜得又深又准，最后拼起来。

 这一格就干这个：先拆，再逐个查，最后汇总去重。

【代码一共干四件事】
 ① 拆问题 plan()      ：一句话 → N 个子问题
 ② 逐个查             ：每个子问题走一遍"搜索→抓网页→洗正文"（第2、3格的活）
 ③ 汇总去重           ：不同子问题会撞到同一篇，按网址合并
 ④ 存盘               ：结果写进 materials.json，下一格（并行）要拿它做对比

【关于"谁来拆" —— 本格最重要的一个设计】
 拆问题有两条路，这条岔路在真实项目里天天要选：

   规则版（本格默认）：套模板。零成本、不看任何人脸色、永远有结果。
                       但它【不理解】您在问什么 —— 见下面"它的蠢"。
   模型版（写好了）  ：把问题交给大模型去拆。聪明、会因地制宜。
                       但要 key、要花钱、会超时、偶尔返回鬼东西。

 本格默认跑规则版。您哪天把 key 填进下面 LLM_API_KEY，
 它会自动改用模型版，规则版就退居二线当"模型挂了时的替补"。
 这叫【降级】，是生产系统的标配动作。

【怎么跑】
 双击 step4.cmd，或者命令行：python step4_plan.py 您的问题
"""

import os
import re
import sys
import json
import time
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

# 复用第 2、3 格已经跑通的三个零件（搜索 / 抓网页 / 洗正文）
import step3_clean as v3

# ★ 搜索改走【搜索层】search_hub：正经搜索 API 打主力、爬虫兜底、结果还要过相关性闸。
#   第 2/3 格那套纯爬虫留给教学单独看；生产链路一律走 search_hub，
#   这样才不会出现"教学一套、跑的又是另一套"。
import search_hub as SH


def load_env_file():
    """key 来源 ③：同目录下的 .env 文件（一行一条 KEY=VALUE）。
    注意用 setdefault —— 系统环境变量优先，.env 只做兜底，绝不覆盖。"""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')
    if not os.path.exists(p):
        return
    try:
        with open(p, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                k, v = line.split('=', 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except Exception:
        pass


def load_reg_key():
    """key 来源 ④：Windows 注册表里的用户级环境变量。

    ★ 为什么必须加这一层：用 setx / 系统"环境变量"窗口配的 key 是写进注册表的，
      配完之后如果没注销重登，新开的命令行窗口【根本读不到】。
      表现就是"我明明配了 key，程序还说没配" —— 本人实测踩到过，必须兜住。"""
    if os.name != 'nt':
        return
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment')
        for name in ('DASHSCOPE_API_KEY', 'OPENAI_API_KEY',
                     'BOCHA_API_KEY', 'TAVILY_API_KEY', 'BRAVE_API_KEY'):
            if os.environ.get(name):
                continue
            try:
                v, _t = winreg.QueryValueEx(k, name)
                if v:
                    os.environ[name] = v.strip()
            except FileNotFoundError:
                continue
    except Exception:
        pass


load_env_file()
load_reg_key()

# ============ 可以随便改的旋钮 ============
DEFAULT_QUERY = '北京 具身智能 公司 有哪些'
N_FACET = 5          # 拆出几个"角度"（再加上原问题本身，一共 N_FACET+1 条查询）
FETCH_PER_SUB = 2    # （旧常量，已不用）每个子问题抓前几篇网页
WANT_PER_SUB = 3     # ★ 每个子问题【想要】几篇正文 —— 够了就停，不再浪费
MAX_TRY_PER_SUB = 6  # ★ 但最多试几条 —— 这是闸，防止抓起来没完
TOP_N = 8            # 每个子问题搜索返回几条
SHOW_DOC = 3         # 最后展示几篇"重点材料"
MIN_CHARS = 120      # 洗出来少于这个字数的网页，判定"这篇没抓到正文"，丢弃
# ==========================================

# ------------------------------------------------------------------
# ★ 模型版的开关：找到 key 就用模型拆，找不到就降级规则拆
# ------------------------------------------------------------------
# key 的三个来源，按顺序找（都不要在聊天里贴，见 setup_key.cmd）：
#   ① 下面这行常量
#   ② 系统环境变量 DASHSCOPE_API_KEY（推荐：双击 setup_key.cmd 存进去）
#   ③ 本目录下的 .env 文件（格式：DASHSCOPE_API_KEY=sk-xxxx）
LLM_API_KEY = ''                                              # ① 一般留空
LLM_BASE_URL = 'https://dashscope.aliyuncs.com/compatible-mode/v1'   # 阿里云百炼（OpenAI 兼容口）
LLM_MODEL = 'qwen-plus'          # 百炼可选：qwen-turbo(最省) / qwen-plus(均衡) / qwen-max(最强)

# ------------------------------------------------------------------
# 规则版的"角度模板"
# ------------------------------------------------------------------
# 这是真实做研究的方法论：任何话题都能从这几个角度切。
# 注意 —— 它就是一张死表，不理解您问的是什么。这一点很重要，见 main() 末尾。
FACETS = [
    ('是什么', ['是什么', '定义', '概念', '背景']),
    ('最新动态', ['2026', '最新', '进展', '新消息']),
    ('名单', ['有哪些', '公司', '名单', '排行']),
    ('数字', ['融资', '规模', '数据', '估值']),
    ('怎么进', ['招聘', '岗位', '要求', '门槛']),
]

# 这些词在问题里只是"怎么问"，不代表问的是什么 —— 拆主题词时要剔掉
STOP_WORDS = [
    '请', '帮我', '我想', '想', '了解', '一下', '知道', '查', '查一下', '告诉我',
    '哪些', '怎么', '如何', '为什么', '是什么', '有没有', '有哪些', '吗', '呢',
    '的', '了', '和', '与', '及', '在', '是', '有', '做', '对于', '关于',
    '一个', '一些', '具体', '详细', '大概', '到底',
]


# ------------------------------------------------------------------
# 第 1 步：拆问题 —— 规则版
# ------------------------------------------------------------------
def topic_of(q):
    """从问题里抠出"主题词"。做法很土：把那些只表示怎么问的虚词删掉，
    剩下的就是主题。比如"北京做具身智能的公司有哪些" → "北京 具身智能 公司" """
    s = re.sub(r'[^\w\u4e00-\u9fff]+', ' ', q).strip()
    words = [w for w in s.split() if w]
    kept = []
    for w in words:
        # 逐个删停用词（长词优先删，避免"有哪些"被"有"抢先切碎）
        rest = w
        for bad in sorted(STOP_WORDS, key=len, reverse=True):
            rest = rest.replace(bad, ' ')
        rest = re.sub(r'\s+', ' ', rest).strip()
        if rest:
            kept.append(rest)
    topic = ' '.join(kept).strip()
    return topic or q


def plan_by_rule(q):
    """规则版拆问题：主题词 + 角度词。返回子问题列表"""
    topic = topic_of(q)
    subs = [q]                                    # 第 1 条永远是原问题（保底）
    for name, words in FACETS[:N_FACET]:
        extra = [w for w in words if w not in topic]     # 主题里已经有了就别重复
        subs.append('%s %s' % (topic, ' '.join(extra)))
    return subs, {'topic': topic, 'engine': '规则版（模板套主题词）'}


# ------------------------------------------------------------------
# 第 1 步（另一条路）：拆问题 —— 模型版
# ------------------------------------------------------------------
# 下面这段 prompt 就是您课 3（Prompt）学的那套结构：
#   角色 → 任务 → 硬约束 → 输出格式 → 给个例子
# 您完全可以直接改这段文字，改完立刻能看到拆出来的子问题变了。
PLANNER_SYSTEM = """你是一个深度研究助手的"规划员"。
你的唯一工作：把一个复杂的研究问题，拆成若干个可以独立拿去搜索的子问题。

硬约束：
1. 每个子问题必须能独立成立 —— 单独丢进搜索引擎就能搜到东西，不要出现"它""这个""上述"这类指代。
2. 子问题之间不要重叠 —— 每个负责一个角度。
3. 必须保留原问题里的关键实体（公司名、地名、技术名、时间范围），不要泛化掉。
4. 只输出子问题本身，一行一条，前面加序号。不要解释、不要前言、不要总结。
"""

PLANNER_USER = """原始问题：{q}

请拆成 {n} 个子问题（含最核心的那一个）。只输出这 {n} 行，别的什么都不要写。

示例（不是本次任务，只是格式示范）：
原始问题：北京做具身智能的公司有哪些
1. 北京具身智能机器人公司名单 2026
2. 北京具身智能公司融资轮次与估值
3. 北京具身智能公司最新动态与新品发布
4. 北京具身智能公司在招岗位与要求
5. 北京具身智能产业政策与园区分布
"""


def find_key():
    """按 ①②③ 的顺序找 key"""
    return (LLM_API_KEY
            or os.environ.get('DASHSCOPE_API_KEY')
            or os.environ.get('OPENAI_API_KEY'))


def plan_by_llm(q, n=N_FACET + 1):
    """模型版拆问题。没 key / 调用失败 → 返回 None，交给调用方降级到规则版。
    生产铁律：外部依赖必须可降级 —— 模型挂了，活还得照样干完。"""
    key = find_key()
    if not key:
        return None, ('没找到 key（双击 setup_key.cmd 存一个，'
                      '或在 step4_plan.py 里填 LLM_API_KEY，或建 .env 文件）')
    try:
        from openai import OpenAI
        client = OpenAI(api_key=key, base_url=LLM_BASE_URL)
        t0 = time.time()
        resp = client.chat.completions.create(
            model=LLM_MODEL,
            messages=[
                {'role': 'system', 'content': PLANNER_SYSTEM},
                {'role': 'user', 'content': PLANNER_USER.format(q=q, n=n)},
            ],
            temperature=0.2,
            timeout=30,
        )
        text = resp.choices[0].message.content or ''

        # 模型爱加序号、加粗、加空行 —— 全都剥掉，只要那一行正文
        subs = []
        for line in text.split('\n'):
            line = re.sub(r'^\s*\d+[\.、\)]\s*', '', line)      # "1. " / "1、" / "1)"
            line = re.sub(r'^\s*[-*#]\s*', '', line)            # "- " / "* " / "# "
            line = line.replace('**', '').strip()
            if len(line) >= 4:
                subs.append(line)
        if len(subs) < 2:
            return None, '模型返回的内容解析不出子问题（原文前 80 字：%s）' % text[:80]

        # 顺手记一下这次花了多少 token —— 第 7 格的成本看板要靠它
        try:
            u = resp.usage
            usage = {'in': u.prompt_tokens, 'out': u.completion_tokens,
                     'total': u.total_tokens}
        except Exception:
            usage = None

        return subs[:n], {'topic': q,
                          'engine': '模型版（%s @ 阿里云百炼）' % LLM_MODEL,
                          'llm_sec': round(time.time() - t0, 1),
                          'usage': usage}
    except Exception as e:
        return None, '模型调用失败 → 自动降级：%s: %s' % (type(e).__name__, e)


# ------------------------------------------------------------------
# 反爬墙识别（2026-10-27 实测加的，看完下面注释您就知道为什么要它）
# ------------------------------------------------------------------
# 第 4 格第一次跑完，6 个子问题里 2 个颗粒无收。查下来发现：
# 网页【抓回来了】，但里面根本没有正文 ——
#   爱企查   ：15645 字 HTML，剥完只剩 3 个字（内容全靠 JS 现渲染）
#   雪球     ：110310 字，开头是 {"_waf_bd8ce2ce37":"XlURfvHl..."}（WAF 加密响应）
#   智联招聘 ：2112 字，正文是 "Security Verification Protected by Tencent Cloud EdgeOne"
# 注意：**专业抽取库对这三种也全是 0 字**。因为库洗的是 HTML，
# 而 HTML 里压根没有内容 —— 这不是"洗得干不干净"的问题，是"根本没拿到"的问题。
# 所以必须单独识别出来，否则您会以为是自己的代码写得烂。
WALL_SIGNS = [
    'Security Verification', 'Protected by', 'Access Denied', 'enable JavaScript',
    'Please enable', '_waf_', 'WAF', 'antispider', 'anti-spider',
    '验证码', '人机验证', '滑动验证', '请开启JavaScript', '请在浏览器中打开',
    '请求过于频繁', '403 Forbidden',
]


def looks_like_wall(raw):
    """看 HTML 头部有没有反爬特征。返回命中的特征词，没有就返回 None"""
    head = raw[:4000]
    for s in WALL_SIGNS:
        if s in head:
            return s
    # 另一种：整页几乎没有中文字，却有大量 JS 变量 —— 多半是 JS 渲染的空壳
    try:
        chinese = len(re.findall(r'[\u4e00-\u9fff]', head))
        if chinese < 20 and ('<script' in head.lower()):
            return '疑似 JS 渲染空壳（中文极少）'
    except Exception:
        pass
    return None


# ------------------------------------------------------------------
# 第 3 步用的小工具：网址归一化（同一篇网页可能有多种写法）
# ------------------------------------------------------------------
def norm_url(u):
    """把网址洗干净用于判重：去掉 # 后面、去掉 utm 之类跟踪参数、去掉末尾斜杠。

    ★ 2026-10-31 补：还要认出【同一个页面的几个分身】。
      真实世界里一个网页常有这些马甲：
          m.cd.bendibao.com  vs  cd.bendibao.com     （手机版 / 电脑版）
          http://x.com/a     vs  https://x.com/a     （协议不同）
          www.x.com          vs  x.com               （带不带 www）
      不认出来的话，同一篇会被当成【两篇独立材料】，后果有两个：
        ① 白抓一遍、白烧 token；
        ② 更坏 —— 模型会以为"两个来源都这么说"，其实是同一个来源算了两次，
           这在"交叉验证"里是致命的假象。"""
    try:
        p = urlsplit(u)
        netloc = p.netloc.lower()
        for pre in ('www.', 'm.', 'mobile.', 'wap.'):
            if netloc.startswith(pre):
                netloc = netloc[len(pre):]
                break
        if netloc.startswith('www.'):
            netloc = netloc[4:]
        q = [(k, v) for k, v in parse_qsl(p.query) if not k.lower().startswith('utm_')]
        return urlunsplit(('https', netloc, p.path.rstrip('/'), urlencode(q), ''))
    except Exception:
        return u


# ★ 原问题（您亲口问的那句）。拆出来的子问题是模型自己编的，可能跑偏；
#   所以【选钥匙词】一律以原问题为准 —— 用一把正尺子，不用模型编的歪尺子。
ROOT_Q = ''


def set_root(q):
    global ROOT_Q
    ROOT_Q = (q or '').strip()


# ------------------------------------------------------------------
# 第 2 步：一个子问题 → 搜 → 抓 → 洗
# ------------------------------------------------------------------
def do_search(q):
    """搜一次。走 search_hub（API 主力 + 爬虫兜底 + 相关性闸）。

    返回 (源名, [(标题, 网址), ...]) —— 保持和第 3 格一样的格式，
    这样下面的抓网页、洗正文代码一行都不用改。"""
    # ★ 把【原问题】传下去当尺子 —— 搜索层挑必含词时不用模型编的子问题。
    #   子问题是模型自己写的，可能跑偏（实测"陶芮 微博 数量"→把"微博"当主题，
    #   搜回来的全是抖音快手封号新闻）。两道闸必须用同一把正尺子。
    src, rows, note = SH.search(q, verbose=False, root=ROOT_Q or None)
    return src, [(t, u) for t, u, _s in rows]


def research_one(sub, idx):
    """跑完一个子问题的全流程。返回 (本条查到的材料列表, 一行状态文字)"""
    t0 = time.time()
    src, results = do_search(sub)
    if not results:
        return [], '   %d. %s\n      没搜到沾边的东西（跳过）' % (idx, sub[:52])

    # ★ 正文闸用【和搜索层完全同一批必含词】（缓存命中，不额外花钱）。
    #   以前这里是自己又算了一遍覆盖率，等于两道闸用两把尺子 ——
    #   这关放进来、下关又扔掉的事就会发生。现在统一：同一批词、同一个函数。
    #   为什么正文还要再查一次：标题写"陶芮"、正文其实是别人的情况太常见了
    #   （实测：李芮、冯国瑞都混进来过）。
    keys, key_how = SH.must_terms(ROOT_Q or sub, [t for t, _l in results])

    got = []
    fail_fetch = 0      # 网页根本没抓回来（SSL 失败 / 403 / 超时）
    fail_file = 0       # 不是网页（PDF / Word 这类），我们明确处理不了，不硬洗
    fail_wall = 0
    fail_thin = 0
    fail_off = 0        # 标题看着沾边，正文其实在讲别的（跑了题）
    # ★ 自适应抓取：以前是写死"只抓前 2 条"—— 搜到 10 条，剩下 8 条连看都不看，
    #   好材料经常就躺在第 3、4 条。现在改成：按精排分数从高到低挨个试，
    #   【抓够 WANT_PER_SUB 篇就停】，最多试 MAX_TRY_PER_SUB 条（防止没完没了）。
    #   这叫 budgeted fetching，是生产爬虫的常规做法。
    for title, link in results[:MAX_TRY_PER_SUB]:
        if len(got) >= WANT_PER_SUB:
            break
        if v3.looks_like_binary(link):
            fail_file += 1
            continue
        real, raw, cached = v3.fetch_raw(link)
        if raw is None:
            fail_fetch += 1
            continue
        body, _ = v3.density_extract(raw)
        if len(body) < MIN_CHARS:
            if looks_like_wall(raw):
                fail_wall += 1
            else:
                fail_thin += 1
            continue                       # 这篇不算数
        # ★ 正文闸：标题沾边不代表正文沾边。
        #   实测踩过：查"有多少叫陶芮的人"，标题写着陶芮、正文却是"李芮""冯国瑞"；
        #   还搜到过「优秀毕业生风采 陶芮」，标题有"陶芮"，正文是某学生获奖事迹。
        #   所以抓下来的正文要拿【钥匙词】再查一遍，查不到就扔。
        if keys:
            if not any(SH.term_hit(k, body) for k in keys):
                fail_off += 1
                continue
        elif not SH.body_ok(sub, body):      # 挑不出必含词时，退回按词数兜底
            fail_off += 1
            continue
        # ★ 第 12 格：顺手记下这篇材料的发布日期（没有就 None，绝不猜）
        #   为什么要在这一层抽：只有这里手上还有原始 HTML；洗完正文就没日期线索了。
        pub, pub_src = v3.extract_date(raw, real)
        got.append({
            'url': norm_url(real),
            'title': title,
            'text': body,
            'chars': len(body),
            'from': sub,
            'date': pub,
            'date_src': pub_src,
        })
    sec = time.time() - t0
    chars = sum(d['chars'] for d in got)
    # 失败原因一定要分开打印：真实项目里"抓不到"和"洗不出"是两回事，
    # 解法也完全不同（前者换源/重试，后者换抽取策略）。混在一起就没法优化。
    line = ('   %d. %s\n      搜到 %-2d 条 → 洗出 %-2d 篇 → 正文 %-6d 字'
            '   （抓失败 %d / 非网页 %d / 墙 %d / 太短 %d / 跑题 %d，%.1f 秒）'
            % (idx, sub[:52], len(results), len(got), chars,
               fail_fetch, fail_file, fail_wall, fail_thin, fail_off, sec))
    return got, line


# ------------------------------------------------------------------
# 第 3 步：汇总 + 去重
# ------------------------------------------------------------------
def title_key(t):
    """把标题压成一把"钥匙"，用来认出换了马甲的同一篇。

    为什么光比网址不够：有些站的手机版连路径都不一样
        http://cd.bendibao.com/job/2026331/206645.shtm   （电脑版）
        https://m.cd.bendibao.com/job/206645.shtm        （手机版）
    两条路径八竿子打不着，但【标题一字不差】—— 那就是同一篇。"""
    t = re.sub(r'[\s\-_|—–·、,，。!！?？:：]+', '', (t or '').lower())
    return '' if t in ('首页', 'home') else t


def merge(docs):
    """按网址合并：同一篇被多个子问题命中 → 记下来，它多半是重点材料。

    ★ 两把钥匙一起用：① 网址 ② 标题。
      只用网址，会漏掉"手机版换了路径"的马甲。
      漏了不只是多一篇材料 —— 模型会以为【两个独立来源互相印证】，
      其实是同一篇算了两次，这是交叉验证里最要命的假象。"""
    pool = {}        # 网址 → 条目
    by_title = {}    # 标题钥匙 → 条目
    for d in docs:
        key = d['url']
        if key in pool:
            item = pool[key]
            item['hits'] += 1
            item['froms'].append(d['from'])
            continue
        tk = title_key(d.get('title'))
        if tk and len(tk) >= 6 and tk in by_title:
            item = by_title[tk]           # 换了马甲的同一篇：并到已有那条上
            item['hits'] += 1
            item['froms'].append(d['from'])
            item['aliases'] = item.get('aliases', []) + [key]
            continue
        item = dict(d)
        item['hits'] = 1
        item['froms'] = [d['from']]
        pool[key] = item
        if tk and len(tk) >= 6:
            by_title[tk] = item
    return list(pool.values())


def main():
    q = ' '.join(sys.argv[1:]).strip() or DEFAULT_QUERY

    print('=' * 70)
    print(' 第 4 格：一句话 → 拆成若干子问题 → 各自去查 → 汇总成一份材料包')
    print('=' * 70)
    print(' 您的问题：%s' % q)
    print('-' * 70)

    # ---------- 第 1 步：拆问题（模型优先，失败降级规则） ----------
    print('\n【第 1 步 · 拆问题】')
    subs, info = plan_by_llm(q)
    llm_ok = subs is not None          # 记一下：这次到底是不是模型拆的
    if subs is None:
        print('   ⚠ 模型版没跑起来：%s' % info)
        subs, info = plan_by_rule(q)
        print('   → 自动降级到【%s】' % info['engine'])
        print('   主题词：%s' % info['topic'])
    else:
        u = info.get('usage') or {}
        print('   【%s】  耗时 %s 秒   token：输入 %s / 输出 %s'
              % (info['engine'], info.get('llm_sec'), u.get('in'), u.get('out')))

    for i, s in enumerate(subs, 1):
        mark = '   ← 原问题（保底）' if i == 1 else ''
        print('   %d. %s%s' % (i, s, mark))

    # 模型版跑起来的时候，顺手把规则版拆的结果打出来做对照（不额外花钱）
    if subs is not None and '模型版' in str(info.get('engine')):
        r_subs, _ = plan_by_rule(q)
        print('   ┄┄ 对照（规则版会拆成啥，一眼看出差距）┄┄')
        for s in r_subs[1:3]:
            print('      · %s' % s)

    # ★ 把原问题存进全局 —— 下面挑【钥匙词】时要用它，不用模型编的子问题。
    set_root(q)

    # ---------- 第 2 步：逐个子问题去查 ----------
    print('\n【第 2 步 · 逐个子问题去查】')
    all_docs = []
    empty_subs = 0                          # 一个字都没查到的子问题有几个
    t_all = time.time()
    for i, s in enumerate(subs, 1):
        got, line = research_one(s, i)
        print(line)
        if not got:
            empty_subs += 1
        all_docs.extend(got)
        time.sleep(0.2)                     # 对人家网站客气一点，别把人搞限流了
    elapsed = time.time() - t_all

    # ---------- 第 3 步：汇总去重 ----------
    print('\n【第 3 步 · 汇总去重】')
    merged = merge(all_docs)
    merged.sort(key=lambda d: (-d['hits'], -d['chars']))
    total_chars = sum(d['chars'] for d in merged)
    print('   查回 %d 篇次 → 按网址去重后 %d 篇 → 正文合计 %d 字'
          % (len(all_docs), len(merged), total_chars))
    if empty_subs:
        # 生产上这条必须打出来：子问题空手而归，说明"拆的角度不对"或者"这个角度网上没料"。
        # 不报出来，最后报告就会缺一块，而您还以为查全了。
        print('   ⚠ %d / %d 个子问题颗粒无收（上面标着"洗出 0 篇"的）'
              % (empty_subs, len(subs)))

    multi = [d for d in merged if d['hits'] > 1]
    if multi:
        print('   被多个子问题同时命中的（这种多半是重点材料）：')
        for d in multi[:SHOW_DOC]:
            print('      · 命中 %d 次 | %s' % (d['hits'], d['title'][:44]))
            print('        %s' % d['url'][:78])

    # ---------- 第 4 步：存盘 ----------
    out = {
        'question': q,
        'planner': info.get('engine'),
        'topic': info.get('topic'),
        'sub_questions': subs,
        'materials': merged,
        'elapsed_sec': round(elapsed, 1),
    }
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'materials.json')
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print('\n   材料已存盘：materials.json（第 5 格要用它做并行对比）')
    except Exception as e:
        print('\n   存盘失败：%s' % e)

    # ---------- 收尾 ----------
    print('\n' + '=' * 70)
    print(' 总耗时 %.1f 秒   ← 记住这个数！第 5 格改成"一起跑"之后要跟它比' % elapsed)
    print('-' * 70)
    if llm_ok:
        print(' ✓ 本轮用的是【真实大模型】拆的子问题。')
        print('   注意上面那行 token 数 —— 这就是一次"思考"的代价，')
        print('   第 7 格我们会把所有调用的 token 攒起来，做成一张成本表。')
    else:
        print(' ⚠ 本轮用的是规则版。它的天花板一眼可见（这就是"为什么得请模型"）：')
        print('   它根本不知道您在问什么，只会拿主题词去套那张角度表。')
        print('   您换个问题试试：')
        print('       python step4_plan.py Milvus 中文路径为什么会报错')
        print('   它会拆出"Milvus 中文路径 融资 规模 估值"这种鬼东西 ——')
        print('   同样的病，第 1 格那个"换个词就搜不到"也是一类：都不理解语义。')
        print('   → 想看模型怎么拆：双击 setup_key.cmd 把阿里云 key 存进去，再跑一次。')
    print('=' * 70)


if __name__ == '__main__':
    main()
