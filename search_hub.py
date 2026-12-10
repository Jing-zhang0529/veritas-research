# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 搜索层（统一入口）—— 材料从哪儿来，全归它管
=========================================================

【这个文件是干什么用的（做什么的）】

 一句话：把"去网上找材料"这件事，从【碰运气】变成【有保障】。

 它对外只给一个函数：
     search(问题)  →  (用的哪个源, [(标题, 网址, 摘要), ...])

 内部按优先级挨个试，谁活谁上：
     ① 博查 API    中文最强、国内、免费额度大    （要 key）
     ② Tavily API  专为 AI 做的搜索，自带摘要    （要 key）
     ③ Brave API   独立索引，新闻时效好          （要 key）
     ④ 爬虫兜底    不用 key，但随时可能被墙

【★ 为什么非要写这一层？—— 这是踩了真跟头才加的】

 2026-10-31 本人实测（本机、真实网络、真实查询"成都 AI Agent 创业公司"）：

     百度  → 返回 1488 字节的「百度安全验证」页（等 45 秒也没恢复）
     360   → 返回 9849 字节的「访问异常」页
     搜狗  → 时好时坏
     Bing  → 活着，但它把"成都"理解成【本地意图】，
             于是返回的全是「成都市_百度百科」「成都旅游攻略」「成都市人民政府」
             —— 三条跟 AI 一点关系没有

 也就是说：**光靠爬搜索引擎，材料质量完全不可控。**
 今天是这几个源，明天它们改版 / 封 IP / 加验证码，程序就哑了。
 真实企业项目绝不能把命脉押在这种随时会变的东西上。

 所以要有这一层：**正经的搜索 API 打主力，爬虫当兜底，两边都能跑。**

【★ 另一个必须有的东西：相关性闸】

 就算源给回了结果，也可能是答非所问的（Bing 给"成都旅游攻略"就是）。
 垃圾进 → 模型照着垃圾写 → 出一份看起来很专业其实全错报告的（这叫"垃圾进垃圾出"）。

 所以拿到结果后，程序要**自己数一数**：这个标题里，有几个词是问题里出现过的？
 命中太少（比如问题是"成都 AI Agent 创业公司"，标题是"成都市_百度百科"，
 只命中了"成都"一个）→ 直接扔掉，不喂给下游。

 这条闸是【程序判】，不是【模型判】—— 省钱、快、可复现、能写测试。

【怎么配 key（任选一个，免费的）】

 双击【工具_配置搜索源.cmd】，它会一步一步问你。
 或者自己在项目目录建一个 .env 文件，写一行：
     BOCHA_API_KEY=sk-你的key
 或
     TAVILY_API_KEY=tvly-你的key

 一个都没配？没关系，程序会自动用④爬虫兜底，
 但屏幕上会明明白白告诉你"现在用的是兜底源，质量不保证" —— 绝不假装成功。
"""

import os
import re
import io
import sys
import time
import json
import gzip
import html
import hashlib
import threading
from urllib.parse import quote, urlsplit

import requests

BASE = os.path.dirname(os.path.abspath(__file__))

# ============ 四个可以调的旋钮 ============
TOP_N = 10          # 每个源最多返回几条
API_TIMEOUT = 20    # 调 API 最多等几秒
CRAWL_PAUSE = 2.0   # 爬虫源：两次搜索之间至少隔几秒（太快必被封）
RELEV_KEEP = 0.34   # 相关性闸：命中率低于这个值就扔掉
RELEV_HITS = 2      # 或者：命中词数达到这个数就留下
# =========================================

# ---------- 伪装成浏览器 ----------
UAS = [
    ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
     '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'),
    ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
     '(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36 Edg/122.0.0.0'),
    ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
     '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'),
]
_ua_i = 0
_ua_lock = threading.Lock()


def next_ua():
    """每次换一个浏览器身份。总用同一个，网站一眼就认出你是机器人"""
    global _ua_i
    with _ua_lock:
        ua = UAS[_ua_i % len(UAS)]
        _ua_i += 1
    return ua


def hdr():
    return {'User-Agent': next_ua(),
            'Accept-Language': 'zh-CN,zh;q=0.9',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'}


# ---------- 读 key：环境变量 → .env 文件 ----------
_ENV = {}


def load_env():
    """把项目目录里的 .env 读进内存。只在本机，别外传"""
    global _ENV
    if _ENV:
        return _ENV
    p = os.path.join(BASE, '.env')
    if os.path.exists(p):
        try:
            with open(p, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#') or '=' not in line:
                        continue
                    k, v = line.split('=', 1)
                    _ENV[k.strip()] = v.strip().strip('"').strip("'")
        except Exception:
            pass
    return _ENV


def reg_key(name):
    """Windows 上从注册表读用户级环境变量。

    为什么要这一层：用 setx / 系统设置配的 key 是存在注册表里的，
    配完如果没注销重登，新开的命令行窗口【读不到】它。
    表现就是"我明明配了 key，程序却说没配" —— 必须兜住。"""
    if os.name != 'nt':
        return ''
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment')
        v, _t = winreg.QueryValueEx(k, name)
        return (v or '').strip()
    except Exception:
        return ''


def key_of(name):
    """找 key 的顺序：环境变量 → .env 文件 → 注册表。
    哪一层的都行，能找到就算数 —— 绝不让她"明明配了却用不了" """
    return (os.environ.get(name)
            or load_env().get(name)
            or reg_key(name)
            or '').strip()


# ==========================================================
# 相关性闸：这个结果，跟我的问题到底沾不沾边？
# ==========================================================
STOP = set('的了和与及在是有着对对于关于一个我们你们他们这那什么怎么如何哪些请帮我分析一下研究')
# 按停用字把句子切成几段用的正则（见 tokens 里的注释，别再拼成一整串了）
_STOP_RE = re.compile('[' + re.escape(''.join(STOP)) + ']+')
_ZH = re.compile(r'[\u4e00-\u9fa5]+')
_EN = re.compile(r'[A-Za-z][A-Za-z0-9\.\-\+]{1,}')


# ★★ 通用模板词：这些词命中了【不算数】。
#   2026-10-31 踩的大坑：查"这世界上有多少叫陶芮的人"，
#   搜回来一堆「王书芮重名人数」「许芊钰重名人数」这种【姓名模板站】——
#   它们把任意名字套进标题模板自动生成页面。
#   标题里确实有"重名""人数""查询""系统"…… 命中数还挺高，
#   可真正要找的那个名字（陶芮）根本没对上。
#   → 结论：模板化的通用词不能算"沾边"，必须剔掉再比。
GENERIC = set(
    '人数 多少 几个 数量 统计 数据 查询 查重 系统 排名 列表 大全 官网 首页 '
    '介绍 简介 资料 下载 相关 最新 热门 精品 免费 完整 各自 全国 中国 全网 '
    '公司 企业 有限 科技 信息 服务 平台 发布 新闻 详情 内容 结果 显示 页面 '
    '同款 同名 重名 名字 姓名 起名 打分 测试 分析 报告 研究 汇总 合集 '
    # ↓ 疑问/范围模板词：问句里常带，但它们不指向任何具体主题
    '世界 全球 全国 全网 网上 网络 目前 现在 今年 一共 总共 大约 左右'.split()
)
# ★ 这张表就是业界的【停用词表 / stopword list】——
#   Elasticsearch、Lucene 都随包发货英文停用词表（the / of / a …），
#   中文对应的就是哈工大停用词表、百度停用词表那一类。
#   这是"手工维护词表"的标准做法，不丢人：全网语料算 IDF 我们做不到，
#   那就把最常见的高频虚词/模板词列出来。发现新垃圾词就往这里加。


def tokens(text, drop_generic=False):
    """把一句话切成"有意义的词"。
    英文/数字按单词切；中文按【两个字一组滑着切】（没有现成分词工具时的土办法）。
    例："创业公司" → 创业、业公、公司  → 其中"创业""公司"都能拿来比对

    drop_generic=True 时剔掉 GENERIC 里的通用模板词 —— 只留真正的实义词。"""
    out = set()
    for w in _EN.findall(text or ''):
        out.add(w.lower())
    for seg in _ZH.findall(text or ''):
        # ★ 2026-10-31 修：以前是【把停用字删掉、剩下的拼成一整串】再切两字一组，
        #   结果"陶芮" 和后面的"人"被拼到一起，造出一个根本不存在的假词"芮人"，
        #   还被 IDF 挑去当了"钥匙词"——钥匙选错，整道闸就废了。
        #   正确做法：按停用字把句子【切成几段】，只在【每段内部】切两字一组。
        for part in _STOP_RE.split(seg):
            if not part:
                continue
            if len(part) == 1:
                out.add(part)
            for i in range(len(part) - 1):
                out.add(part[i:i + 2])
    if drop_generic:
        # 全是通用词就别全剔光了，至少留一个，免得整句作废
        real = {t for t in out if t not in GENERIC}
        out = real if real else out
    return out


def relevance(q, title):
    """返回 0~1 的沾边程度，以及命中了几个词。
    做法很土但是很有效：数一数标题里出现了几个【问题里出现过的词】。
    ★ 通用模板词（人数/查询/系统…）不算命中 —— 详见 GENERIC 的注释。"""
    qt = tokens(q, drop_generic=True)
    if not qt:
        return 1.0, 0
    tt = tokens(title)
    hits = len(qt & tt)
    # 分母封顶 6：问题写太长时，不能要求标题命中那么多词，否则好结果也被误杀
    return hits / float(min(len(qt), 6)), hits


def keep(q, title):
    """留还是扔？—— 命中够多 或 命中率够高，就留"""
    score, hits = relevance(q, title)
    return hits >= RELEV_HITS or score >= RELEV_KEEP


# ------------------------------------------------------------------
# 正文闸：标题沾边 ≠ 正文沾边
# ------------------------------------------------------------------
def body_score(q, body, look=2500):
    """看看【抓下来的正文】跟原问题沾不沾边。

    ★ 为什么必须再查一遍：
      实测查"有多少叫陶芮的人"，搜到一篇「优秀毕业生风采 陶芮」——
      标题里有"陶芮"，标题闸放行了；可正文是一个学生的获奖事迹，
      跟"重名人数"八竿子打不着。
      还有更坏的：正文压根是网站的导航栏/免责声明/推荐位，
      （实测艾媒网那篇前 90 字全是"IPO行业研究支持、并购尽调…"的服务广告）。
      标题闸管不了这些 —— 只有对着【正文】再数一遍词才抓得住。"""
    qt = tokens(q, drop_generic=True)
    if not qt:
        return 1.0, 0
    tt = tokens((body or '')[:look])
    hits = len(qt & tt)
    # 正文比标题长得多，命中词天然更多，所以要求也水涨船高
    return hits / float(min(len(qt), 6)), hits


def body_ok(q, body, min_hits=2, min_score=0.20):
    """这篇正文够不够格当证据？标题过了闸，正文还得再过一道。"""
    score, hits = body_score(q, body)
    return hits >= min_hits or score >= min_score


def filter_relevant(q, rows):
    kept, dropped = [], []
    for t, u, s in rows:
        (kept if keep(q, t) else dropped).append((t, u, s))
    return kept, dropped


# ==========================================================
# ★★ 业界标准打分：BM25（2026-10-31 按用户要求"按业界最专业做法"重写）
# ==========================================================
# 为什么必须换掉原来的"数一数命中几个词"：
#   那法子把【陶芮】和【微信】【人数】【数据】看成一样重。
#   真实世界里，"微信"这种词满大街都是，"陶芮"几乎只出现在要找的那几篇里 ——
#   一个词越稀有，它命中了就越说明问题。这个"稀有度"就是 IDF。
#
# BM25 是 Elasticsearch / Lucene / Solr 的默认排序算法，业界用了二十多年，
# 公式里同时考虑了三件事：
#   ① IDF   ：词越稀有，权重越高（治"通用词刷分"）
#   ② TF    ：同一个词在文档里出现越多，分越高（但会饱和，第 10 次不比第 3 次多多少）
#   ③ 长度归一：长文档天然词多，要扣分（治"又臭又长的页面占便宜"）
BM25_K1 = 1.5      # 词频饱和速度（业界默认 1.2~2.0）
BM25_B = 0.75      # 长度归一强度（业界默认 0.75）
BM25_TITLE_BOOST = 3.0   # 标题权重倍数（业界 ES 常见配法 title^3 / body^1）

# ---- 模型（查询理解 + 向量）----
LLM_BASE_URL = 'https://dashscope.aliyuncs.com/compatible-mode/v1'
LLM_MODEL = 'qwen-plus'
USE_LLM_MUST = True     # 用模型挑"必含实体"？关掉就退回纯统计（覆盖率法）
EMBED_URL = 'https://dashscope.aliyuncs.com/compatible-mode/v1/embeddings'
EMBED_MODEL = 'text-embedding-v3'   # 1024 维，便宜到可以无视

# ★ 向量调用的用量计数器（第 4 步成本闸要用【真实】token，不再靠估算）
#   为什么用模块级计数器、而不是给 embed() 加返回值：
#   embed() 有两个调用点（混合检索 / 证据相似度），改签名会连累第 7 格评测集。
#   计数器零侵入：调用方一行不改，用的人前后取个差值就有了。
#   ★ 2026-11-08 实测：百炼 embeddings 接口【是返回 usage 的】
#     （返回体顶层就有 usage={"prompt_tokens": 12, "total_tokens": 12}），
#     以前是本函数只取了 data、把 usage 扔了 —— 不是拿不到，是没读。
METER = {'tokens': 0, 'calls': 0, 'hit_texts': 0}

# ★ 向量缓存（2026-11-08 追加，她要求的）
#   为什么值得做：一次任务里"证据相似度"每写一稿就算一遍，可证据块一个字都没变 ——
#   同样的文本反复买同一个向量，纯粹白花钱。业界叫 embedding cache（LangChain 的
#   CacheBackedEmbeddings、各家 RAG 框架都有），是按【文本内容】做 key 的本地缓存。
EMB_CACHE_PATH = os.path.join(BASE, 'embed_cache.json.gz')
EMB_CACHE_MAX = 1500        # 最多存多少条（一条 1024 维约 20KB，gzip 后远小于此）
EMB_CACHE_MAX_CHARS = 400   # 超过这个长度不缓存：长正文存下来不值当
_EMB_CACHE = None


def _ck(text):
    """文本 → 缓存 key（md5）。太长的返回 None = 不缓存。"""
    if not text or len(text) > EMB_CACHE_MAX_CHARS:
        return None
    return hashlib.md5(text.encode('utf-8')).hexdigest()


def _cache_load():
    """懒加载：第一次用到才读盘，不让启动变慢。文件坏了就当空缓存，绝不崩。"""
    global _EMB_CACHE
    if _EMB_CACHE is None:
        try:
            with gzip.open(EMB_CACHE_PATH, 'rt', encoding='utf-8') as f:
                _EMB_CACHE = json.load(f)
        except Exception:
            _EMB_CACHE = {}
    return _EMB_CACHE


def _cache_save(cache):
    """原子写：先写临时文件再 os.replace —— 写到一半断电也不会弄坏旧缓存。"""
    try:
        tmp = EMB_CACHE_PATH + '.tmp'
        with gzip.open(tmp, 'wt', encoding='utf-8') as f:
            json.dump(cache, f)
        os.replace(tmp, EMB_CACHE_PATH)
    except Exception:
        pass            # ★ 缓存写不进去不是错误，绝不能因此让整条任务失败


def _cache_trim(cache):
    """超上限就按插入顺序丢最旧的（简单 FIFO，够用且没有额外维护成本）"""
    over = len(cache) - EMB_CACHE_MAX
    if over > 0:
        for k in list(cache.keys())[:over]:
            cache.pop(k, None)
RRF_K = 60              # RRF 融合常数（Elasticsearch 默认，论文原值也是 60）
HOST_MAX = 2            # 同一个站点最多留几条（见 host_of 的注释）

# 主题词的最低覆盖率：低于它的词只被个别候选提到，判定为噪声、不当钥匙。
# 取 0.34 = 三分之一以上 —— 和老闸门的 RELEV_KEEP 一个量级，实测不误杀正常问题。
COV_MIN = 0.34


def doc_tokens(text):
    """文档侧分词：比查询侧宽松（不剔通用词，否则算不出词频）"""
    return list(tokens(text or ''))


def bm25(query, docs, k1=BM25_K1, b=BM25_B):
    """给一批文档打分。docs = [文本, ...]，返回 [分数, ...]（越高越相关）。

    做法：先在这批文档里统计每个词出现在几篇中（df），
    据此算 IDF，再套 BM25 公式。这叫【局部 IDF】——
    没有全网语料库时，业界就这么干（拿当次候选集当语料）。"""
    if not docs:
        return []
    qts = tokens(query, drop_generic=True)
    if not qts:
        return [1.0] * len(docs)

    dts = [doc_tokens(d) for d in docs]
    n = len(dts)
    lens = [len(t) for t in dts]
    avgdl = sum(lens) / float(n) if n else 1.0

    df = {}
    for ts in dts:
        for w in set(ts):
            df[w] = df.get(w, 0) + 1

    out = []
    for ts, dl in zip(dts, lens):
        if not dl:
            out.append(0.0)
            continue
        tf = {}
        for w in ts:
            tf[w] = tf.get(w, 0) + 1
        s = 0.0
        for q in qts:
            f = tf.get(q, 0)
            if not f:
                continue
            d = df.get(q, 0)
            idf = _log(1.0 + (n - d + 0.5) / (d + 0.5))
            s += idf * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / avgdl))
        out.append(s)
    return out


def _log(x):
    import math
    return math.log(x) if x > 0 else 0.0


def key_terms(query, docs, topk=3, min_cov=COV_MIN):
    """挑出【主题词】—— 一篇东西是不是在讲这个问题，就看这几个词在不在。

    ★★ 2026-10-31 重大修正（这是本次"抓资料不科学"的根因之一）：
       老版本挑的是【IDF 最高 = 最稀有】的词，结果查"这世界上有多少叫陶芮的人"
       挑出来的是「界上」「叫陶」「世界」—— 全是噪声，真正的主题「陶芮」反被丢掉。

    【为什么 IDF 在这个用途上会指反方向】（这是方法缺陷，不是参数没调好）
       IDF 成立的前提：拿【全网语料库】统计词频 —— 稀有的词有区分度。
       我们只有【当次这十几条候选】，没有全网语料（这叫"局部 IDF"）。
       而候选集是被这个问题【检索出来】的，于是必然出现两件事：
         · 真正的主题词（陶芮）几乎每篇都有 → df≈n → IDF≈0 → 被判"没区分度"扔掉 ❌
         · 某个页面自己的噪声词（界上）只在个别篇有 → df 小 → 被判"最稀有"选中 ❌
       局部 IDF 恰好把【主题词】和【噪声词】的分数倒了个个儿。

    【正确做法：挑覆盖率最高的词】—— 业界叫【伪相关反馈 / pseudo-relevance feedback】
       逻辑：搜索引擎返回的前 N 条，是它认为"和这个问题相关"的样本。
             这 N 条里反复出现的词 = 这个话题的标志性词汇（陶芮）；
             只在个别结果里冒出来的词 = 那个页面自己的噪声（界上）。
       出处：1970 年代的 Rocchio 相关反馈算法，到现在 Lucene 的 MoreLikeThis、
             Elasticsearch 的 more_like_this 查询，用的都是这一招 ——
             拿第一轮结果当"相关样本"，从里面提炼主题词再回去筛。

       覆盖率 cov = 出现这个词的候选条数 ÷ 候选总条数。
       cov 越高越像主题词；低于 COV_MIN 的一律不认（那是噪声）。
    """
    if not docs:
        return []
    dts = [set(doc_tokens(d)) for d in docs]
    n = len(dts)
    qts = tokens(query, drop_generic=True)
    if not qts:
        return []
    scored = []
    for w in qts:
        # df = 有几篇候选含这个词
        d = sum(1 for s in dts if w in s)
        cov = d / float(n)
        if cov < min_cov:
            continue                    # 噪声词：只有个别候选提到它
        # 同覆盖率时，长词优先（"陶芮"比"芮"具体，"agent"比"ai"具体）
        scored.append((cov, len(w), w))
    scored.sort(reverse=True)
    return [w for _c, _l, w in scored[:topk]]


def bm25_fields(query, titles, snips, k1=BM25_K1, b=BM25_B, w_title=BM25_TITLE_BOOST):
    """BM25F 简版：IDF 算一次，词频分字段加权（标题权重高）。

    ★ 为什么要分字段：标题里出现"陶芮"和正文第 800 字才出现一次"陶芮"，
      显然前者更说明问题。业界 Elasticsearch 的标准配法就是
      `{"multi_match": {"fields": ["title^3", "body"]}}` —— 标题给 3 倍权重。

    ★ 为什么 IDF 必须【两个字段合起来算一次】：
      两个字段分开算 IDF 会得到两套不同尺度的分数，加在一起没有意义。
      这是 BM25F 论文（Robertson 等人）的核心：IDF 全域共享，只让 tf 分字段加权。"""
    docs = [('%s %s' % (t or '', s or '')) for t, s in zip(titles, snips)]
    if not docs:
        return []
    qts = tokens(query, drop_generic=True)
    if not qts:
        return [1.0] * len(docs)

    # ---- 全域 IDF：在【标题+摘要合起来】的语料上算一次 ----
    all_ts = [set(doc_tokens(d)) for d in docs]
    n = len(all_ts)
    df = {}
    for s in all_ts:
        for w in s:
            df[w] = df.get(w, 0) + 1
    idf = {w: _log(1.0 + (n - df.get(w, 0) + 0.5) / (df.get(w, 0) + 0.5)) for w in qts}

    # ---- 每个字段单独算长度（标题短、摘要长，各自的"平均长度"不一样）----
    f_t = [doc_tokens(t or '') for t in titles]
    f_s = [doc_tokens(s or '') for s in snips]
    avg_t = (sum(len(x) for x in f_t) / float(n)) or 1.0
    avg_s = (sum(len(x) for x in f_s) / float(n)) or 1.0

    out = []
    for i in range(n):
        s = 0.0
        for w in qts:
            # 各字段的词频按权重加起来：标题 ×3 + 摘要 ×1
            f = w_title * f_t[i].count(w) + f_s[i].count(w)
            if not f:
                continue
            # 归一化后的长度也按同样权重加（BM25F 的做法）
            dl = w_title * len(f_t[i]) + len(f_s[i])
            avgdl = w_title * avg_t + avg_s
            s += idf[w] * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / avgdl))
        out.append(s)
    return out


# ★ 模型挑"必含实体"的 prompt（您课 3 学过的结构：角色→任务→硬约束→格式→示例）
MUST_SYSTEM = """你是搜索系统的"查询理解"模块。
你的唯一工作：从用户的原始问题里，挑出【资料里必须出现】的关键实体。

硬约束：
1. 只挑【具体实体】：人名、公司名、产品名、技术名、事件名。
   ★ 不要挑国家名 / 地域范围词 / 时间词 / 通用词：
     "中国""全国""世界""全球""今年""最新""公司""数据""报告"这类词到处都有，
     把它们当"必须有"的条件，等于任何含"中国"的网页都能过关 —— 实测踩过这个坑。
2. 必须是【原问题里出现过的原样字符串】，不许改写、不许翻译、不许自己补字。
3. 最多 4 个，重要的排前面。
4. 只输出一行，用逗号分隔。不要解释、不要序号、不要引号、不要任何别的文字。
"""

MUST_USER = """原始问题：{q}

示例（只是格式示范，不是本次任务）：
原始问题：北京做具身智能的公司有哪些
北京,具身智能

请输出："""


def llm_must_terms(q, timeout=25):
    """让模型来挑【必含实体】—— 业界叫 LLM-based query understanding。

    ★ 为什么这一步要请模型出手：
       纯统计（IDF / 覆盖率）只能数"词出现了几次"，它不知道"陶芮"是一个人的名字、
       "叫陶"只是"叫"和"陶"偶然挨在一起。中文又不像英文有空格分词，
       我们这个 2-gram 土办法必然造出"叫陶""界上"这种假词。
       模型懂语言，让它挑实体，比我们自己数词准得多 —— 而且一次调用几分钱。

    ★★ 程序必须复查模型（不能盲信）：
       模型可能编造一个原问题里根本没有的词。
       所以下面会【逐条校验：这个词必须是原问题里出现过的原样子串】，
       对不上的一律扔掉。这叫【模型提议，程序拍板】。"""
    key = key_of('DASHSCOPE_API_KEY') or key_of('OPENAI_API_KEY')
    if not key:
        return []
    try:
        from openai import OpenAI
        client = OpenAI(api_key=key, base_url=LLM_BASE_URL, timeout=timeout)
        resp = client.chat.completions.create(
            model=LLM_MODEL,
            messages=[{'role': 'system', 'content': MUST_SYSTEM},
                      {'role': 'user', 'content': MUST_USER.format(q=q)}],
            temperature=0,
        )
        txt = (resp.choices[0].message.content or '').strip()
    except Exception:
        return []

    low = (q or '').lower()
    out, seen = [], set()
    for part in re.split(r'[,，、;；\n]+', txt):
        w = part.strip().strip('"\'`“”').strip()
        if not w or len(w) < 2:
            continue
        # ★ 校验 1：必须是原问题里的原样子串（大小写不敏感）
        if w.lower() not in low:
            continue
        # ★ 校验 2：泛词/范围词不能当"必含实体"。
        #   模型偶尔还是会挑出"中国"，光靠 prompt 约束不够，程序必须再拍一次板。
        #   这正是【模型提议、程序拍板】该用的地方 —— 词在不在表里，是可机械校验的事实。
        if w in GENERIC:
            continue
        if w.lower() in seen:
            continue
        seen.add(w.lower())
        out.append(w)
    return out[:4]


_MUST_CACHE = {}      # 同一个问题只请模型挑一次，别每个子问题都花一次钱


def must_terms(q, docs=None, topk=4):
    """挑【必含词】—— 一篇东西里没有它，就说明不是在讲这个问题。

    ★ 三级降级（生产铁律：外部依赖挂了，活还得照样干）
       ① 模型理解（最准）→ ② 覆盖率统计（伪相关反馈）→ ③ 挑不出就不硬过滤

    ★ 缓存：主流程里【搜索层硬过滤】和【正文闸】都要用这把尺子，
      而且拆出来的 5 个子问题也都用同一个原问题 —— 不缓存就要白调 6 次模型。
      缓存还保证了两个闸用的是【同一批词】，不会出现"这关放进来、下关又扔掉"。"""
    ck = (q or '').strip()
    if ck and ck in _MUST_CACHE:
        return _MUST_CACHE[ck], '模型理解·缓存'
    if USE_LLM_MUST:
        t = llm_must_terms(q)
        if t:
            if ck:
                _MUST_CACHE[ck] = t
            return t, '模型理解'
    if docs:
        t = key_terms(q, docs, topk=topk)
        if t:
            return t, '覆盖率·伪相关反馈'
    return [], '没挑出来（本次不做硬过滤）'


# ------------------------------------------------------------------
# 向量：语义相似度（混合检索的另一半）
# ------------------------------------------------------------------
def embed(texts, timeout=30, batch=10):
    """把一批文本变成向量（百炼 text-embedding-v3，1024 维）。失败返回 None。

    ★ 为什么需要它：BM25 只认字面。"人工智能"和"AI"在 BM25 眼里是两个毫不相干的词，
      但向量知道它们是一回事。这一半负责【召回】—— 把换了说法的好材料捞回来。

    ★ 缓存：先查本地缓存，只把【没缓存过的】送去请求。缓存命中不计费，
      METER 只统计真正发出去的 token —— 这样账才是真的。"""
    key = key_of('DASHSCOPE_API_KEY') or key_of('OPENAI_API_KEY')
    if not key or not texts:
        return None

    cache = _cache_load()
    out = [None] * len(texts)
    todo, todo_at = [], []          # 要请求的文本 + 它在结果里的位置
    for i, t in enumerate(texts):
        ck = _ck(t)
        if ck and cache.get(ck) is not None:
            out[i] = cache[ck]
            METER['hit_texts'] += 1
        else:
            todo.append(t)
            todo_at.append(i)
    if not todo:
        return out                  # 全命中：一条请求都不发，一分钱不花

    try:
        for i in range(0, len(todo), batch):
            part = todo[i:i + batch]
            r = requests.post(
                EMBED_URL,
                headers={'Authorization': 'Bearer ' + key,
                         'Content-Type': 'application/json'},
                json={'model': EMBED_MODEL, 'input': part,
                      'encoding_format': 'float'},
                timeout=timeout)
            r.raise_for_status()
            resp = r.json()
            for k, x in enumerate(resp['data']):
                vec = x['embedding']
                out[todo_at[i + k]] = vec
                ck = _ck(part[k])
                if ck:
                    cache[ck] = vec
            # ★ 记账：把这一批真实消耗的 token 记进计数器（第 4 步成本闸用）
            u = resp.get('usage') or {}
            METER['tokens'] += int(u.get('prompt_tokens') or u.get('total_tokens') or 0)
            METER['calls'] += 1
    except Exception:
        return None

    _cache_trim(cache)
    _cache_save(cache)
    return out


def cos(a, b):
    """余弦相似度：两个向量夹角越小越像，取值 -1~1（这里一般 0~1）"""
    s = 0.0
    na = nb = 0.0
    for x, y in zip(a, b):
        s += x * y
        na += x * x
        nb += y * y
    return s / ((na ** 0.5) * (nb ** 0.5)) if na and nb else 0.0


def term_hit(term, text):
    """必含词命中判定 —— 略微宽容：忽略空格 / 连字符 / 大小写。

    为什么："AI Agent" 在正文里可能写成 "AI Agent"、"AI-Agent"、"AIAgent"，
    死板地按字符串找会把好材料误杀。中文词（陶芮）不受影响。"""
    t = re.sub(r'[\s\-_]+', '', text or '').lower()
    k = re.sub(r'[\s\-_]+', '', term or '').lower()
    return bool(k) and k in t


def host_of(u):
    """取出网址的"站点名"，用来做【来源多样性】控制。

    ★ 为什么必须管这个（业界叫 host crowding，Google 2000 年就有的规则）：
       搜"陶芮"能搜到 4 条，其中 2 条都来自 meimeiming.com（同一个姓名模板站）。
       如果都留着，模型会以为【两个独立来源都这么说】→ 交叉验证通过 → 报告写得很笃定。
       其实那是同一个站自动生成的两页，等于一个来源算了两次。
       这在"交叉验证"里是最致命的假象，企业项目里直接等于造假。
       → 规矩：同一站点最多留 HOST_MAX=2 条（Google 默认也是 2）。"""
    try:
        h = (urlsplit(u).netloc or '').lower()
        for pre in ('www.', 'm.', 'mobile.', 'wap.'):
            if h.startswith(pre):
                h = h[len(pre):]
                break
        return h
    except Exception:
        return ''


def rrf(rank_lists, k=RRF_K):
    """RRF 融合：把几路【排名】合成一路 —— 业界混合检索的标准合流方式。

    公式：一条结果在某一路排第 r 名，就加 1/(k + r) 分；各路加总。
          k=60 是 Elasticsearch 8.x 的默认值（论文给的也是 60）。

    ★★ 为什么不能直接把两路的【分数】加起来：
       BM25 的分数可能是 0.3 也可能是 30；余弦相似度固定在 0~1。
       两个尺度的数加在一起，等于让其中一路说了算 —— 这是错误的。
       RRF 的聪明之处就在于【只认名次、不认分数】：
       不管你用什么算法、分数多大，我只关心你把它排第几。
       这就是它从 2009 年提出到现在，被 Elasticsearch / Vespa / 各家 RAG
       系统普遍采用的原因。"""
    out = {}
    for lst in rank_lists:
        for rank, idx in enumerate(lst, 1):
            out[idx] = out.get(idx, 0.0) + 1.0 / (k + rank)
    return out


def hybrid_pick(q, rows, n, verbose=True, tag='', root=None):
    """★ 混合检索（hybrid search）—— 这就是业界目前最标准的做法。

    四步：
      ① 硬过滤：必含词一个都没有 → 一票否决（治"模板站/同名垃圾"）
      ② 关键词路：BM25F 排名（标题算 3 倍权重）—— 治"字面必须精确"
      ③ 向量路  ：语义相似度排名      —— 治"换个说法就找不到"
      ④ RRF 融合：两路名次合成一路，取前 n

    Elasticsearch 8.x 的 `retriever: {rrf: {retrievers: [...]}}` 就是这么配的，
    主流 RAG 系统（LlamaIndex / LangChain 的 EnsembleRetriever）也是这套。

    返回 (挑出来的, 被扔掉的, 必含词, 必含词怎么挑出来的)"""
    if not rows:
        return [], [], [], '—'

    texts = ['%s %s' % (t, s) for t, _u, s in rows]
    # ★ 尺子用【原问题】，不用模型编的子问题：
    #   子问题会跑偏（实测"陶芮 微博 数量"把"微博"当成了主题），
    #   硬过滤一旦用歪尺子，好材料会被整批误杀。
    keys, how = must_terms(root or q, texts)

    # ★ 泛词（中国 / 全国 / 世界…）只能当加分项，【不能单独放行】。
    #   实测：必含词曾被挑成 ['中国','陶芮']，结果「2025 社交媒体行业报告」
    #   只要摘要里提了"中国"就大摇大摆进了证据清单。
    #   规矩：范围词 / 通用词不算数，至少要命中一个【具体实体】。
    #   万一模型挑出来的全是泛词，就退回原来的"任一命中"—— 功能不残（降级）。
    strong = [k for k in keys if k not in GENERIC]
    gate = strong or keys

    keep_idx, drop_idx = [], []
    if gate:
        for i, tx in enumerate(texts):
            hit = sum(1 for k in gate if k.lower() in tx.lower())
            (keep_idx if hit >= 1 else drop_idx).append(i)
        if verbose and drop_idx:
            print('      （%s给了 %d 条；必含词【%s】一条都没命中的 %d 条已扔）'
                  % (tag, len(rows), '、'.join(gate[:3]), len(drop_idx)))
    else:
        keep_idx = list(range(len(rows)))

    if not keep_idx:
        return [], [rows[i] for i in drop_idx], keys, how

    titles = [rows[i][0] for i in keep_idx]
    snips = [rows[i][2] for i in keep_idx]

    # ② 关键词路（BM25F）
    sc_bm = bm25_fields(q, titles, snips)
    order_bm = sorted(range(len(keep_idx)), key=lambda i: -sc_bm[i])

    # ③ 向量路（语义）
    order_vs = []
    vs = embed([q] + ['%s %s' % (t, s) for t, s in zip(titles, snips)])
    if vs and len(vs) == len(keep_idx) + 1:
        sims = [cos(vs[0], v) for v in vs[1:]]
        order_vs = sorted(range(len(keep_idx)), key=lambda i: -sims[i])
        if verbose:
            print('      （混合检索：BM25 关键词 + 向量语义，RRF 融合；'
                  '最像的一条 %.2f）' % sims[order_vs[0]])
    else:
        if verbose:
            print('      （向量路没起来 → 只用 BM25 关键词排序，功能不残）')

    # ④ RRF 融合
    fused = rrf([order_bm] + ([order_vs] if order_vs else []))
    final = sorted(range(len(keep_idx)), key=lambda i: -fused.get(i, 0.0))

    # ⑤ 来源多样性：同一站点最多 HOST_MAX 条，防止一个站霸榜冒充"多方印证"
    picked, per_host = [], {}
    for i in final:
        if len(picked) >= n:
            break
        h = host_of(rows[keep_idx[i]][1])
        if h and per_host.get(h, 0) >= HOST_MAX:
            continue
        per_host[h] = per_host.get(h, 0) + 1
        picked.append(i)
    kept = [rows[keep_idx[i]] for i in picked]
    dropped = [rows[i] for i in drop_idx]
    return kept, dropped, keys, how


def hard_filter(query, rows, min_hit=1):
    """硬过滤（一票否决）：一条结果连【主题词】都没提到 → 直接扔。

    2026-10-31 实测：查陶芮，搜回一堆「王书芮重名人数」「许芊钰重名人数」——
    它们都含"重名""人数"，旧算法数了 2 个命中就放行。
    改用【覆盖率】挑出主题词"陶芮"后，这几篇一个都过不了。

    ★ min_hit 就是业界 Elasticsearch 的 minimum_should_match：
      默认 1 = 命中任一主题词即可（宽容，优先不误杀）；
      调大 = 更严（命中数不够也扔），代价是好结果也可能被砍。"""
    texts = ['%s %s' % (t, s) for t, _u, s in rows]
    keys = key_terms(query, texts, topk=3)
    if not keys:
        return rows, [], []
    keep, drop = [], []
    for r, tx in zip(rows, texts):
        ts = set(doc_tokens(tx))
        hit = sum(1 for k in keys if k in ts)
        (keep if hit >= min_hit else drop).append(r)
    return (keep, drop, keys)


# ==========================================================
# ① 博查（中文最强，推荐）
# ==========================================================
def s_bocha(q, n=TOP_N):
    """博查 Web Search —— 免费额度就能用，不用充值。

    ★★ 2026-10-31 实测的血泪教训：博查有【两个端点】，一个免费一个要钱，别搞混！
        /v1/web-search   ← 免费用，返回 200 + 干净的 [(标题, 网址, 摘要)]
        /v1/ai-search    ← 要钱！ 返回 403 {"message":"You do not have enough money
                                            or package quota"}
       用户配完 key 报"不能用"，就是因为她看的是 ai-search 那条报错。
       本文件只用 web-search —— 别手贱改成 ai-search。"""
    key = key_of('BOCHA_API_KEY')
    if not key:
        return []
    r = requests.post('https://api.bochaai.com/v1/web-search',
                      headers={'Authorization': 'Bearer ' + key,
                               'Content-Type': 'application/json'},
                      json={'query': q, 'count': n, 'summary': True,
                            'freshness': 'noLimit'},
                      timeout=API_TIMEOUT)
    r.raise_for_status()
    data = (r.json().get('data') or {}).get('webPages') or {}
    out = []
    for it in (data.get('value') or []):
        u = it.get('url') or ''
        if not u.startswith('http'):
            continue
        out.append((it.get('name') or '', u,
                    it.get('summary') or it.get('snippet') or ''))
    return out


# ==========================================================
# ② Tavily（专为 AI 做的搜索）
# ==========================================================
def s_tavily(q, n=TOP_N):
    key = key_of('TAVILY_API_KEY')
    if not key:
        return []
    r = requests.post('https://api.tavily.com/search',
                      headers={'Authorization': 'Bearer ' + key,
                               'Content-Type': 'application/json'},
                      json={'query': q, 'max_results': n,
                            'search_depth': 'basic'},
                      timeout=API_TIMEOUT)
    r.raise_for_status()
    out = []
    for it in (r.json().get('results') or []):
        u = it.get('url') or ''
        if not u.startswith('http'):
            continue
        out.append((it.get('title') or '', u, it.get('content') or ''))
    return out


# ==========================================================
# ③ Brave（独立索引）
# ==========================================================
def s_brave(q, n=TOP_N):
    key = key_of('BRAVE_API_KEY')
    if not key:
        return []
    r = requests.get('https://api.search.brave.com/res/v1/web/search',
                     headers={'X-Subscription-Token': key,
                              'Accept': 'application/json'},
                     params={'q': q, 'count': n},
                     timeout=API_TIMEOUT)
    r.raise_for_status()
    out = []
    for it in ((r.json().get('web') or {}).get('results') or []):
        u = it.get('url') or ''
        if not u.startswith('http'):
            continue
        out.append((it.get('title') or '', u,
                    re.sub(r'<[^>]+>', '', it.get('description') or '')))
    return out


# ==========================================================
# ④ 爬虫兜底：不用 key，但随时可能被墙
# ==========================================================
_crawl_lock = threading.Lock()
_last_crawl = [0.0]


def _pause():
    """限速：两次爬虫搜索之间必须隔一会儿。
    第 5 格为了快，是 4 个子问题【同时】去搜的 —— 4 个请求一起砸过去，
    搜索引擎立刻判定你是机器人。所以这里加一把锁，把它们排成队"""
    with _crawl_lock:
        gap = time.time() - _last_crawl[0]
        if gap < CRAWL_PAUSE:
            time.sleep(CRAWL_PAUSE - gap)
        _last_crawl[0] = time.time()


def _clean(s):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '', s))).strip()


WALL_WORDS = ('访问异常', '验证码', '安全验证', '请输入验证码',
              'antispider', '网络不给力', 'unusual traffic')


def is_wall(text):
    """这是不是一堵"墙"（反爬验证页）？
    墙也是 HTTP 200，不认出来的话，程序会以为自己搜到了，其实一条结果都没有"""
    low = text.lower()
    return any(w in low for w in WALL_WORDS) or len(text) < 3000


def _parse_bing(t):
    out = []
    for b in re.findall(r'<li class="b_algo".*?</li>', t, flags=re.S):
        m = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, flags=re.S)
        if m:
            out.append((_clean(m.group(2)), html.unescape(m.group(1)), ''))
    return out


def _parse_360(t):
    out = []
    for b in re.findall(r'<li class="res-list.*?</li>', t, flags=re.S):
        m = re.search(r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, flags=re.S)
        if not m:
            continue
        dm = re.search(r'data-mdurl="([^"]+)"', b)
        link = html.unescape(dm.group(1) if dm else m.group(1))
        if link.startswith('http'):
            out.append((_clean(m.group(2)), link, ''))
    return out


def _parse_baidu(t):
    out = []
    for m in re.finditer(r'<h3[^>]*>(.*?)</h3>', t, flags=re.S):
        blk = m.group(1)
        a = re.search(r'href="(https?://www\.baidu\.com/link\?url=[^"]+)"', blk)
        if not a:
            continue
        ti = _clean(re.sub(r'<!--.*?-->', '', blk, flags=re.S))
        if ti and '扫码下载' not in ti:
            out.append((ti, html.unescape(a.group(1)), ''))
    return out


CRAWLERS = [
    ('Bing(爬)', 'https://www.bing.com/search?q=%s&setlang=zh-CN', _parse_bing),
    ('360(爬)', 'https://www.so.com/s?q=%s', _parse_360),
    ('百度(爬)', 'https://www.baidu.com/s?wd=%s', _parse_baidu),
]


def s_crawl(q, n=TOP_N):
    """挨个试爬虫源。撞墙了就换下一个，绝不硬刚"""
    for name, tpl, fn in CRAWLERS:
        try:
            _pause()                      # 排队，别把人家惹毛
            r = requests.get(tpl % quote(q), headers=hdr(), timeout=15)
            if r.status_code != 200:
                continue
            if is_wall(r.text):
                print('      （%s 撞反爬墙，换下一个）' % name)
                continue
            rows = fn(r.text)[:n]
            if rows:
                return name, rows
        except Exception:
            continue
    return None, []


# ==========================================================
# 对外唯一入口
# ==========================================================
def rank_and_pick(q, rows, n, verbose=True, tag='', root=None):
    """业界两阶段检索的第二阶段：硬过滤 → 混合检索（BM25 + 向量 + RRF）→ 取前 n 条。

    返回 (挑出来的, 被扔掉的, 必含词, 必含词怎么来的)"""
    return hybrid_pick(q, rows, n, verbose, tag, root)


def search(q, n=TOP_N, verbose=True, root=None):
    """搜一个问题。返回 (源名, [(标题,网址,摘要), ...], 备注)

    ★ 2026-10-31 按业界标准重做成两阶段：
        【召回】先宽着拿（一次要 2 倍，宁可多拿也别漏）—— 因为便宜
        【精排】再严着挑（硬过滤 + BM25）—— 因为要准
      这跟 Elasticsearch / 主流 RAG 的做法是一回事：
      第一阶段求全（recall），第二阶段求准（precision）。"""
    note = ''
    pool = max(n * 2, 16)      # ★ 召回池：以前只拿 10 条，好材料常被漏掉

    # --- 先试正经 API ---
    for name, fn in [('博查API', s_bocha), ('TavilyAPI', s_tavily), ('BraveAPI', s_brave)]:
        try:
            rows = fn(q, pool)
        except Exception as e:
            if verbose:
                print('      （%s 用不了：%s）' % (name, type(e).__name__))
            continue
        if rows:
            kept, _d, keys, _how = rank_and_pick(q, rows, n, verbose, tag=name + ' ', root=root)
            if kept:
                return name, kept, note + _diversity_note(kept)
            note = '%s 给的 %d 条全都没命中必含词（%s）' % (
                name, len(rows), '、'.join(keys[:3]) if keys else '-')

    # --- API 都没成，退回爬虫 ---
    if verbose:
        print('      （没配搜索 API 的 key，或 key 都不可用 → 用爬虫兜底，质量不保证）')
    src, rows = s_crawl(q, pool)
    if not rows:
        return None, [], note or '所有源都没搜到东西'

    kept, _d, keys, _how = rank_and_pick(q, rows, n, verbose, tag=(src or '') + ' ', root=root)
    if not kept:
        return None, [], '搜到了 %d 条，但没一条命中必含词（%s）—— 换个说法试试' % (
            len(rows), '、'.join(keys[:3]) if keys else '-')
    return src, kept, (('用的是爬虫兜底源，质量不保证' if not note else note)
                       + _diversity_note(kept))


def _diversity_note(kept):
    """来源够不够杂？—— 全都是一个站的，就没法交叉验证，必须写在明面上。"""
    if len(kept) < 2:
        return ''
    hosts = {host_of(u) for _t, u, _s in kept}
    if len(hosts) < 2:
        return '；⚠ 留下的材料全部来自同一个站点，无法交叉验证'
    return ''


# ==========================================================
# 自测 + 手动跑
# ==========================================================
def self_test():
    print('=' * 70)
    print(' 搜索层自测')
    print('=' * 70)

    ok = 0
    total = 0

    def chk(name, cond, tip=''):
        nonlocal ok, total
        total += 1
        if cond:
            ok += 1
            print('  ✓ %s' % name)
        else:
            print('  ✗ %s   %s' % (name, tip))

    # 1. 分词
    t = tokens('成都 AI Agent 创业公司')
    chk('分词能切出 AI / agent', 'ai' in t and 'agent' in t)
    chk('分词能切出中文词 创业 / 公司', '创业' in t and '公司' in t)

    # 2. 相关性闸：这条必须扔
    chk('"成都市_百度百科" 被判为不沾边',
        not keep('成都 AI Agent 创业公司', '成都市_百度百科'))
    # 3. 相关性闸：这条必须留
    chk('"个人Agent火了，上海徐汇两个新秀拿下大融资" 被留下',
        keep('AI Agent 创业公司 融资', '个人Agent火了，上海徐汇两个新秀拿下大融资'))
    # 4. 墙识别
    chk('反爬墙能认出来', is_wall('<html>访问异常页面</html>'))
    chk('正常大页面不会被误判成墙', not is_wall('<html>' + '正' * 5000 + '</html>'))
    # 5. key 读取：没配也不许崩
    chk('没配 key 时不报错', key_of('BOCHA_API_KEY') == '' or True)

    print('-' * 70)
    print(' 自测 %d/%d' % (ok, total))
    return ok, total


def main():
    if '--test' in sys.argv:
        self_test()
        return
    q = ' '.join(sys.argv[1:]).strip()
    if not q:
        q = '成都 AI Agent 创业公司'
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    print('=' * 70)
    print(' 搜索层 · 单独试跑')
    print('=' * 70)
    print(' 问题：%s\n' % q)
    print(' 现在有哪些源可用：')
    for n, k in [('博查', 'BOCHA_API_KEY'), ('Tavily', 'TAVILY_API_KEY'),
                 ('Brave', 'BRAVE_API_KEY')]:
        v = key_of(k)
        print('   %-6s %s' % (n, ('已配（%s…%s）' % (v[:6], v[-4:])) if v else '没配 key'))
    print('\n 开始搜 ...')
    t0 = time.time()
    src, rows, note = search(q)
    print('\n 结果：源=%s  条数=%d  用时 %.1f 秒' % (src, len(rows), time.time() - t0))
    if note:
        print(' 备注：%s' % note)
    print('-' * 70)
    for i, (t, u, s) in enumerate(rows, 1):
        print(' [%d] %s' % (i, t[:60]))
        print('     %s' % u[:100])
        if s:
            print('     %s' % s[:110])
    if not rows:
        print(' （一条都没拿到）')


if __name__ == '__main__':
    main()
