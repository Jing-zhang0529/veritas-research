# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 第 6 格：引用溯源（每句话都带出处）
=========================================================

【这一格要解决的问题】
 前五格已经把材料搞到手了 —— 6 篇网页、1 万多字。
 但材料是"散"的：您没法知道某句话到底出自哪一篇。

 更麻烦的是：**模型会编引用。**
 您让它写报告，它会给您写得漂漂亮亮，然后标一个 [S7]——
 而您的证据里根本就没有 S7。它编的。
 这不是模型"坏"，是它在做它最擅长的事：生成看起来最合理的东西。

 所以这一格的核心不是"让模型写报告"，
 而是【让程序去查模型有没有撒谎】。这是两件事，缺一个这项目就不成立。

【代码一共干五件事】
 ① 切证据块：材料 → 带编号的小块（[S1][S2]...），每块记住出自哪篇
 ② 让模型写：只准用证据，每个陈述句后面必须带 [Sn]
 ③ 三层校验：
      a. 编号存在吗        → 抓【编造引用】
      b. 每条结论有引用吗  → 抓【裸结论】（没出处的断言）
      c. 引用对得上吗      → 抓【张冠李戴】（引了 S3，但 S3 里没这话）
 ④ 打回重写：校验不过，把错误清单丢回给模型，让它改一遍（只改一次，防止死循环）
 ⑤ 出报告：report.md，每条结论后面挂着可点的原文链接

【为什么校验必须由"程序"做，不能让模型自查】
 您问模型"你引用得对吗"，它会说"对的"。它没有能力验证自己刚才说的话 ——
 它只是在接着生成"看起来对的回答"。
 唯一可靠的办法是【外部校验】：拿编号去证据表里查，查不到就是编的。
 这一条，是 2026 年企业做 AI 落地最硬的一条经验。

【怎么跑】
 双击 step6.cmd（要先跑过第 5 格，它读 materials.json）
"""

import os
import re
import sys
import json
import time

import step4_plan as P        # 复用 key 查找 / base_url / 模型名

# ============ 可以随便改的旋钮 ============
MAX_BLOCKS_PER_DOC = 2       # 每篇材料切成几块证据（块数越多越精确，但越贵）
BLOCK_CHARS = 450            # 每块多少字
# ★ 2026-11-09 实测：原值 1600 把报告写断了 —— 20 题里 5 份报告在句子中间停住
#   （典型："…但该笔融资发生于美国，不计入中国56"）。实测报告正文 1700-2150 字，
#   中文 1 字约 0.7-0.9 token，1600 正好卡在边界上，等于给自己设了个天花板。
#   调到 2400 有约 40% 余量；不会白花钱 —— 模型写不到那么长就不会多出 token。
MAX_TOKENS = 2400            # 报告最多写多长
COVER_THRESHOLD = 0.05       # 引用"支撑度"下限（先设很低，只抓明显张冠李戴；实测后再调）
# ==========================================

BASE = os.path.dirname(os.path.abspath(__file__))
OUT_MD = os.path.join(BASE, 'report.md')


# ------------------------------------------------------------------
# ① 切证据块：把散落的网页正文，切成带编号的"可引用单元"
# ------------------------------------------------------------------
def build_evidence(materials):
    """返回 (blocks, evidence_text)。
    为什么必须切块而不是整篇塞进去？
      - 整篇 3000 字，模型引 [S3] 您没法知道指的是哪一段
      - 切成 450 字的小块，引用才精确到"这一段说的"
    这是引用溯源能成立的前提。"""
    blocks = []

    def _new_block(doc, text):
        """造一块证据。★ 第 12 格：顺手把发布日期挂上去。

        为什么挂在【块】上而不是只留在材料表里：
          模型能看见的东西只有"块"。块上没有日期，它就没法判断
          这条论据是今年的还是四年前的 —— 于是"最近新增了什么"只能瞎猜。
        """
        b = {'sid': 'S%d' % (len(blocks) + 1), 'title': doc['title'],
             'url': doc['url'], 'text': text}
        if doc.get('date'):
            b['date'] = doc['date']                    # 'YYYY-MM-DD'
            b['date_src'] = doc.get('date_src') or ''  # 从哪儿抠出来的（可审计）
        return b

    for doc in materials:
        paras = [p.strip() for p in doc['text'].split('\n') if len(p.strip()) >= 20]
        buf = ''
        n_doc = 0
        for p in paras:
            if n_doc >= MAX_BLOCKS_PER_DOC:
                break
            # 段落往块里【累积】，攒到 450 字就封板开新块。
            # 为什么要累积？一段常常只有一两百字，一块太短信息量不够，
            # 模型引了也说不清。攒到 450 字左右，一块才是一个完整的论据。
            if buf and len(buf) + len(p) > BLOCK_CHARS:
                blocks.append(_new_block(doc, buf))
                n_doc += 1
                buf = ''
                if n_doc >= MAX_BLOCKS_PER_DOC:
                    break
            if len(buf) + len(p) <= BLOCK_CHARS:
                buf = (buf + '\n' + p) if buf else p
            else:
                # 单段本身就超长 → 截断单独成块
                blocks.append(_new_block(doc, p[:BLOCK_CHARS]))
                n_doc += 1
                buf = ''
        if buf and n_doc < MAX_BLOCKS_PER_DOC:
            blocks.append(_new_block(doc, buf))
    lines = []
    for b in blocks:
        lines.append('[%s] 来源：%s' % (b['sid'], b['title']))
        lines.append('     网址：%s' % b['url'])
        # ★ 日期照实写：抓到就写日期+渠道，没抓到就明说"未知"。
        #   绝不补一个看起来合理的日期 —— 那就等于帮模型编造。
        if b.get('date'):
            lines.append('     发布：%s（抓自 %s）' % (b['date'], b.get('date_src') or '未标注渠道'))
        else:
            lines.append('     发布：未知（页面没给可核验的日期）')
        lines.append('     内容：%s' % b['text'])
        lines.append('')
    return blocks, '\n'.join(lines)


# ------------------------------------------------------------------
# ② 让模型写报告
# ------------------------------------------------------------------
SYSTEM_PROMPT = """你是一个严谨的研究助理。你的信条只有一句：每句话都带出处，查不到就说查不到。

硬约束（违反任何一条，这份报告就作废）：
1. 只能使用【证据】里出现过的内容。证据里没有的，一个字都不许写。
   你的常识、你训练时记住的东西，一律不算数。
2. 每一个陈述句后面必须紧跟引用编号，格式 [S1]，多条证据就写 [S1][S4]。
   ★ 不许写「以下是三点」「接下来分析」「缺什么数据：」这类**没有引用的引导句单独成段**——
     要么并进有引用的句子里，要么删掉。凡是提到证据内容的句子，一律带引用。
   ★ 否定性断言（「没有任何证据显示 X」）必须写明你查过什么（几个子问题、几篇材料），
     不许用它来夹带事实判断（如"没有任何证据显示 A 是 B"其实是在断言 A 不是 B）。
3. 禁止使用"据了解""业内普遍认为""据分析"这类没有编号的模糊表述。
4. ★【第一段必须直接回答研究问题】—— 最重要，按证据选一种，不许绕开：
   (a) 已回答：第一段给结论，结论句后挂【真实存在】的引用编号。
       可以是「目前能确认的是 X；其余材料不足以确认，故未纳入」——
       ★★ 列不全 / 只能确认部分 ≠ 答不了！这时用 (a) 并写明覆盖边界，
         不许用 (b) 偷懒。问「有哪些」时，列出能确认的本身就是回答。
   (b) 未确认：★ 只有在【证据里没有任何直接回答该问题的内容】时才用。
       第一段写「未确认：<一句话说清为什么现有证据答不了>。
       缺什么数据：<要回答这个问题还需要什么>。」
       ★ 证据里出现数字 ≠ 能回答。若数字讲的是别的对象（同名、近似名、
         整体样本），必须判为答不了，不许拿它凑一个看似精确的答案。
       ★ 弃答时严禁拿无关背景凑篇幅；正文只写「为什么答不了」和
         「哪些材料被排除、为什么不算可靠来源」，各条都要挂引用编号。
   (c) 严禁把"查不到"埋进某个小节让人自己找；严禁只写综述却不给答案。
5. 第一段之后，用 markdown 写 2-4 个二级标题小节，每节 2-5 条要点。
   小节只放【支撑或解释第一段结论】的内容，与问题无关的背景一律不写。
6. ★【时间敏感问题必须看日期】证据块里有「发布：YYYY-MM-DD」这一行，也可能写「发布：未知」。
   - 问题问「最近 / 最新 / 现在 / 今年」，或者结论本身依赖时效时：
     只有带日期的证据才配支撑这类判断，写的时候把日期一起写出来，
     例如「2026-08-15 的报道称……[S3]」。
   - 证据没日期 ≠ 不能答，但【严禁把没日期的材料说成"最近/最新"】，
     只能写「一篇未标明日期的材料提到……」。
   - 如果整个问题就是在问「最近新增了什么 / 现在行情如何」，而带日期的证据
     不足以判断，就按 (b) 写未确认，并写明缺的是「可核验的发布日期」。
   - 绝对不许用"最近""近期""目前"去糊住一条其实是几年前的旧信息。
7. ★★【下笔前先过三问】这三问决定你写 (a) 还是 (b)，**与证据多少无关**。
   它们的任务是拦住"原理上答不了、却因为有相关内容而硬答"的情况：
   ① **问的是未来吗？** 【证据信号】里若出现「⚠ 本题指向未来」，就必须先分清：
      - 证据里**明确写出**了该未来时点的已公布信息（日历、官方日程、已公告的安排）→ 可以 (a)；
      - 只是在讲往年/往届/历史 → **必须 (b)**，并写明「这是未来事件，尚无可核验的既成事实来源」。
      ★ 拿往届的获奖名单、历史点位、往年数据去回答"下一届/明天"，是最典型的错误，严禁。
   ② **问的实体真的存在吗？** 如果全部证据里都没有该实体存在过的痕迹
      （没有官网/备案/第三方提及，检索也几乎为空）→ **必须 (b)**，
      写明「未找到该实体存在的任何证据」。★ 名字相似的东西一律不许顶替。
   ③ **问的数据是公开可得的吗？** 需要企业内部数据、未公开报表、私人信息 → (b)，写明缺什么。
   ★ 三问与第 4 条的「列不全 ≠ 答不了」不冲突：
     第 4 条管的是【答得出的问题别偷懒】，第 7 条管的是【原理上答不了的问题别硬凑】。
8. ★★【口径句必须自己声明】这一条是为了让校验器不误判，请严格照做。
   你的报告里有两类句子，请把它们分清楚：
   - **事实断言**：说这个世界的（谁做了什么、有多少、哪一年）。→ 必须带 [S3] 引用。
   - **口径句**（元陈述）：说「这份报告是怎么做的 / 证据里有没有 / 我排除了什么」的。
     例：「其余材料只用来说明背景，故不予列入」「现有证据中没有一块给出发布日期」
         「缺什么数据：需要企业未公开的登记记录」「检索共覆盖 3 个子问题、6 篇正文」。
     → 这类句子【必须整句以「口径：」开头】。程序只认这个前缀，不猜语义。
   ★ 写了「口径：」不等于可以随便说。事实句前面加「口径：」来躲引用，
     是本文档里最严重的作弊 —— 校验器会统计口径句占比，**超过 45% 直接判不合格并打回重写**。
   ★ 一条口径句不超过 100 字；超过 100 字的一律按事实断言处理（长句最容易夹带事实）。
   ★ 口径：只用在【确实没有可引之物】的句子上。凡能挂引用，就正常挂引用，不要用口径句代替。

【证据信号】是程序机械统计出来的，只供你参考，不是判决：
材料少、独立站点少、必含实体几乎没在正文里出现、证据整体跟问题不像 —— 这些情况下
你应当【更明确地写出结论的局限和覆盖边界】；只有当证据讲的完全是别的对象、
或压根没有相关内容时，才用 (b) 明确弃答。
★ 信号弱 ≠ 答不了。最终由你判断，并在第一段写明依据。

你唯一会被扣分的地方是：写了一句漂亮但查不到出处的话，或者答非所问。宁可少写，不可编造。
"""

USER_TEMPLATE = """研究问题：{q}

【证据信号（程序机械统计，仅供参考，不是判决）】
{signals}

【证据】
{evidence}

请严格按约束写一份报告。"""

FIX_TEMPLATE = """你上一版报告有以下问题，请修正后【重新输出完整报告】：

{problems}

修正要求：删掉或改写有问题的句子，确保每个陈述句都有【真实存在】的编号；
并【保留第一段的直接回答】—— 能答就给结论+出处，答不了就写未确认+原因+缺什么数据。
不要解释，直接输出修正后的完整报告。"""


def ask_model(question, evidence, fix_note=None, signals=None):
    """调模型。返回 (报告文本, 耗时, token用量)

    signals = 程序机械统计出来的证据信号（文本），只作为输入喂给模型参考。
    ★ 程序不替模型下"能不能答"的结论 —— 那是语义判断（见 §1.68 补充）。"""
    key = P.find_key()
    if not key:
        return None, 0, None
    from openai import OpenAI
    client = OpenAI(api_key=key, base_url=P.LLM_BASE_URL)
    user = USER_TEMPLATE.format(q=question, evidence=evidence,
                                signals=signals or '（本次没有统计到信号）')
    if fix_note:
        user = user + '\n\n' + fix_note
    t0 = time.time()
    resp = client.chat.completions.create(
        model=P.LLM_MODEL,
        messages=[{'role': 'system', 'content': SYSTEM_PROMPT},
                  {'role': 'user', 'content': user}],
        temperature=0.2,
        max_tokens=MAX_TOKENS,
        timeout=120,
    )
    txt = resp.choices[0].message.content or ''
    usage = None
    try:
        u = resp.usage
        usage = {'in': u.prompt_tokens, 'out': u.completion_tokens}
    except Exception:
        pass
    return txt, time.time() - t0, usage


# ------------------------------------------------------------------
# ③ 三层校验 —— 本格真正的主角
# ------------------------------------------------------------------
CITE_RE = re.compile(r'[\[【]([^\]】]*S\d+[^\]】]*)[\]】]')


def clean_cites(text):
    """把【S1】这类全角写法统一成 [S1]，免得正则漏掉。

    ★ 2026-11-02 修：以前是 replace('】', ']')，会把正文里【所有】中文右括号改掉 ——
      实测把「【工具_配搜索源.cmd】」写成了「【工具_配搜索源.cmd]」。
      只动【包着引用编号】的那一对，别碰正文。"""
    return re.sub(r'【([^】]*S\d+[^】]*)】', r'[\1]', text)


def cites_in(line):
    """抠出一行里所有引用编号"""
    out = []
    for m in CITE_RE.finditer(line):
        out.extend(int(x) for x in re.findall(r'S(\d+)', m.group(1)))
    return out


_OPEN_Q = '“「『'
_CLOSE_Q = '”」』'
_SENT_END = '。！？!?'


def split_sentences(line):
    """切陈述句。★ 引号里的句号问号不算句末 —— 这一条是 2026-11-09 实测撞出来的。

    原句（题 12 的真报告）：
      调查显示，“这玩意儿我该怎么用？”这一过程本质上不是纯技术问题，而是要求
      企业先重构自身工作流程：“为了集成这样的 AI Agent，我现有的工作流程需要
      怎么改？”[S3]
    按「见 。！？ 就切」的老办法，这一句被切成三段：前两段停在引号内的问号上，
    引用编号只挂在最后一段 → 程序报 2 条"裸结论"。
    **那不是模型漏引用，是尺子把一句话拦腰砍断了。**
    现在只认引号外的句末标点。"""
    out, buf, depth = [], [], 0
    for ch in line:
        buf.append(ch)
        if ch in _OPEN_Q:
            depth += 1
        elif ch in _CLOSE_Q:
            depth = max(0, depth - 1)
        elif ch in _SENT_END and depth == 0:
            out.append(''.join(buf))
            buf = []
    if ''.join(buf).strip():
        out.append(''.join(buf))
    return out


_CONT_END = ('。', '！', '？', '：', '；', '!', '?', ':', ';')


def _join_wrapped(report):
    """把 markdown 的折行接回去，再接句。

    ★ 2026-11-09 实测缺陷：模型输出里长句会硬换行（它按 80 列排版），
      原来的 sentences_of 逐行切，结果同一句话被劈成两半，前半截没带引用编号
      → 被记成"裸结论"。报告原文里就留着这种断口：
         「……但该笔融资发生于美国，不计入中国56」
         「所有提及『2025』『2026』的表述均为回溯性统计（如『」
      这不是模型漏引用，是尺子不认折行。
    判定续行：上一行没有句末/冒号/分号收尾，且本行不是新标题、新列表项。"""
    out = []
    for raw in report.split('\n'):
        s = raw.strip()
        if not s:
            out.append('')
            continue
        starts_new = (s.startswith('#') or s.startswith(('-', '*', '>', '|', '```'))
                      or re.match(r'^\d+[.)、]', s) is not None
                      or s.startswith(('一、', '二、', '三、', '四、', '五、', '①')))
        if out and not starts_new:
            prev = out[-1].strip()
            if prev and not prev.startswith('#') and not prev.endswith(_CONT_END):
                out[-1] = prev + s
                continue
        out.append(raw)
    return out


def sentences_of(report):
    """把报告切成"陈述句"，用于检查有没有裸结论。
    跳过标题行、空行、"未查到"这类元信息行。"""
    out = []
    for raw in _join_wrapped(report):
        line = raw.strip()
        if not line or line.startswith('#') or line.startswith('---'):
            continue
        if line.startswith('|') or line.startswith('```'):
            continue
        # ★ 弃答声明（未确认/原因/缺什么）是"元信息"，不是事实陈述，
        #   不该被当成"没出处的结论"。整行跳过，别切开算裸结论。
        if line.startswith(('未确认', '无法回答', '查不到', '无法确认')):
            continue
        # 按句末标点切（引号内的标点不算，见 split_sentences 上面那段实测记录）
        for s in split_sentences(line):
            s = s.strip().lstrip('-*• ').strip()
            if len(s) < 12:                       # 太短的多半是标签/过渡词
                continue
            if '未查到' in s or '未找到' in s:      # 诚实的空白不算裸结论
                continue
            out.append(s)
    return out


# ------------------------------------------------------------------
# ★ 2026-11-09：把「元陈述」和「事实断言」分开
# ------------------------------------------------------------------
# 为什么必须分：
#   2026-11-09 实测 20 题，13 道题的"裸结论"里，**没有一条是对世界的事实断言**，
#   全是「无任何证据显示…故不予列入」「以下内容仅解释…」「其余材料不足以确认…故未纳入」
#   这类【关于这份报告怎么做的】的话。
#   要求它们带引用，逻辑上不成立 —— 引用"没有那样东西"是没法引的。
#
# ★ 但白名单必须窄、可枚举、并且**单独打印出来给人看**：
#   如果模型学会把事实断言包装成这几种句式，人一眼能看见，不会悄悄过关。
#   静默放过才是作弊，列出来就不算。
# ★ 2026-11-09 方案升级：从「正则猜语义」改成「模型声明 + 程序只认前缀」。
#   为什么改：正则猜句子是不是元陈述，本质还是让程序判语义 —— 这一坑本项目踩过两次。
#   现在的契约（写进了 SYSTEM_PROMPT 第 8 条）：
#     模型要写"这份报告怎么做的"这类句子，必须整句以「口径：」开头；
#     其余句子一律算事实断言，必须带引用。
#   程序只做一件事：看前缀。判错的责任回到模型身上，而"口径句占比"这个硬闸
#   （>45% 打回重写）负责防止模型把事实包装成口径句来躲引用。
#   渲染成 md 时把前缀抹掉 —— 读者看到的是干净正文，校验用的是带标记的原文。
_META_MARK = re.compile(r'^\s*(?:\*\*)?\s*(?:口径[:：]|【口径】)\s*(?:\*\*)?\s*')
# 渲染专用：只抹标记、**保留行首缩进**（口径：前面可能挂着列表缩进，
#   用 _META_MARK 的 ^\s* 配 re.M 会把缩进一起吃掉，列表层级就乱了）。
_META_RENDER = re.compile(
    r'(^[ \t]*)(?:\*\*)?[ \t]*(?:口径[:：]|【口径】)[ \t]*(?:\*\*)?', re.M)
# 正则兜底：模型忘了写标记、以及历史报告（本轮之前生成的）仍能被认出。
#   宁可漏判成"裸结论"（会打回重写，代价是多花一次 token），也不许错判成"元陈述"
#   （错判等于放走一句没有出处的断言，那才是真的坏）。
_META_STRIP = re.compile(r'^(因此|所以|由此|综上(所述)?|总之)[，,]?\s*')
_META_HEAD = re.compile(
    r'^(无任何证据|没有任何证据|没有(任何)?证据(显示|表明)|'
    r'其余材料|其他材料|余下材料|'
    r'问题未限定|问题未明确|'
    r'以下(内容|要点|分析|说明|结论)仅|本文|本报告|'
    r'注[:：]|说明[:：]|'
    r'被排除|排除理由|缺什么数据)')
_META_ANY = re.compile(r'(证据|材料)(中|里)?(均|都)?(没有|未)(任何|一块|一条|出现)')
# ★ 2026-11-09 补两种否定存在句式（真跑报告里的原句，不是想出来的）：
#   「导致零条证据能支撑任何关于……的确定性陈述」
#   「缺乏券商研报、交易所盘后公告等衍生信号，亦无宏观事件锚点来构建预测逻辑链」
_META_ZERO = re.compile(r'(零|0)\s*(条|块|篇)?\s*证据')
# ★ 2026-11-09 反向对照抓出的误判（真事，不是设想）：
#     「缺乏统一监管导致具身智能行业出现明显的低价内卷与数据造假。」
#     这句是**纯事实断言**，但因为句中有"数据"二字，被"缺乏…数据"规则放过了。
#     教训：光看"有没有数据类名词"不够，得看它是不是在说【因为没数据所以判断不了】。
#     所以改成三段同时成立：开头是"缺乏" + 出现"无法/难以" + 出现数据类名词。
#     → 「缺乏券商研报…等信号，亦无…锚点来构建预测逻辑链」这种老写法会被判成断言，
#       代价是打回重写一次；而放走一句真断言，是这家项目最不能付的代价。
_META_LACK = re.compile(r'^(缺乏|缺少|尚无|并无|亦无|不含)')
_META_CANT = re.compile(r'(无法|不能|不足以|难以|无从|未提供|没有可引)')
_META_DATA = re.compile(r'(证据|材料|数据|信息|记录|信号|锚点|来源|出处|名录|公报)')
_META_TAIL = re.compile(r'(故不予列入|故未纳入|故采用|故排除|予以排除|故剔除|'
                        r'不予列入|未纳入|不作(为)?结论)')
# 信源局限：谈"这份材料/这个信源"交代了什么、没交代什么（不是谈世界）
#   ★ 只收"没交代"的否定式（未披露/未标注/未说明）与"原文"。
#     别收裸的"披露""标注" —— 「据披露，某公司融资 58 亿」是标准的事实句，
#     收了就等于给所有财经稿开了一道门。这个坑是写词表时当场发现的。
_META_DOC = re.compile(r'(原文|统计口径|问题未限定|问题未明确|'
                       r'未披露|未标注|未说明|未给出|证据中|材料中)')
# 圈码列表序号 ①-⑳ / ⑴-⒇：只用来判断"这行是不是上一句的续行"，不判内容
_ENUM = re.compile(r'^[\u2460-\u2473\u2474-\u2487]')
# run_veritas.empty_answer() 写的兜底报告固定带这句小标题 —— 用它识别"程序写的报告"
AUTO_REPORT_MARK = '## 检索层发生了什么（程序如实记录）'
_META_MAXLEN = 220          # 兜底路径上超长的"元陈述"多半在夹带断言，一律按断言处理
# ★ 声明路径的字数上限。
#   为什么从 120 放宽到 400：2026-11-09 真跑 20 题，模型乖乖写了「口径：」，
#   但有 4 份报告的口径句是 150-250 字（"检索覆盖 5 篇材料 9 块证据，未将无日期材料
#   标注为最新……"），全被 120 字上限判成事实断言 —— 尺子把守规矩的报告判死了。
#   长度根本不是"有没有夹带事实"的判据：真正作弊的写法是
#   「口径：北京有 37 家公司」—— 才 12 个字，任何长度阈值都拦不住。
_META_CLAIM_MAXLEN = 400
# ★ 于是换成一条**真有判别力**的机械规则：口径句必须谈"这份报告/这批证据"本身。
#   ★★ 词表踩过的坑（当场被反向对照抓住）：第一版放了"材料""证据"这种通用词，
#     结果「园区招商材料里反复出现同一批公司名字」这种事实句也命中了 —— 白放。
#     现在只收【事实句里几乎不会出现】的词：检索/审阅/覆盖/未列入/本报告/子问题…
#     外加"计数式"（9 块 / 5 篇），因为"几块证据、几篇材料"是方法学句子独有的形状。
#   ★★ 第二个坑（被回算当场抓出）：词表里加了 `S\d` 想认"提到 S1/S2 编号的句子"，
#     结果**每条带引用的正常句子都含 [S2]**，290 条正常断言瞬间被判成口径句。
#     教训：这是"识别标记的元字符"和"标记本身"混淆 —— 判据不能拿正文里到处都有的记号。
_META_SELF = re.compile(
    r'(检索|搜索|查询|审阅|子问题|本报告|本节|本文|正文|清单|'
    r'未列入|未纳入|不予列入|引用编号|'
    r'\d+\s*(篇|块))')
# ★ 口径句占比上限：超过就打回重写。这是防"事实包装成口径"的唯一硬闸。
_META_RATIO_MAX = 0.45


def is_meta(s, allow_catalog=True):
    """这句话是"元陈述"（说报告怎么做的）还是"事实断言"（说世界怎样）？

    ★★ 2026-11-09 最终方案（前面试错的全过程都记在这儿，别再走回头路）：
      1) 模型声明了「口径：」→ 查两件机械的事：长度 ≤400、形态像口径句。
         形态检查专门用来防「口径：北京有 37 家公司」这种给事实句贴标签的写法。
      2) 没有声明 → 算事实断言，必须有引用。**新格式报告到这里就结束了**，
         绝不拿词表再去"捞"它的方法学句 —— 实测捞错的代价极大：
           「Chroma 的检索延迟从 0.1 秒升至 3 秒」含"检索" → 被吞成口径句；
           「Milvus 由 Zilliz 开发…」这种带引用的正常事实句也被吞。
         2026-11-09 一次回算里，290 条正常断言被误判（词表里的编号写法命中了每个 [S2]）。
      3) allow_catalog=True 时，仅对**完全没用标记的老格式报告**启用词表兜底，
         保证历史报告还能判分。

    ★ 声明式口径的残余风险（诚实记录，不掩盖）：
      「口径：北京有 37 家公司」这种 short 句，机械上无法与真口径句区分。
      防线不在这一层，而在三处：SYSTEM_PROMPT 明令禁止 + 口径句占比闸
      + verify 把每条口径句原样打印出来供人审计。**能审计 > 能自动判** ——
      自动判不了的时候，把判断权交回给人，比假装判对了强。"""
    t = s.strip().lstrip('-*• ').strip()
    if _META_MARK.match(t):
        # 声明 + 形态，两道都过才放（保留对"贴标签"的机械拦截）
        body = _META_MARK.sub('', t)
        return len(body) <= _META_CLAIM_MAXLEN and _meta_shape(body)
    if not allow_catalog:
        return False
    if len(s) > _META_MAXLEN:
        return False
    # ★ 匹配前剥掉 markdown 强调符与反引号。
    #   实证：真跑报告里写的是「现有证据中**没有任何一块表明…」，
    #   加粗符号把 _META_ANY 卡住了，于是一句纯方法学声明被计成裸结论。
    return _meta_shape(re.sub(r'[*`_]', '', t))


def _meta_shape(t):
    """句子的「形态」像不像口径句（方法学 / 证据覆盖 / 信源局限）。

    ★ 全部是**可枚举的词汇特征**，不做语义判断：
      - 自我指涉：检索/审阅/覆盖/未列入/本报告… 以及"9 块 / 5 篇"这种计数式
      - 否定存在：证据中没有一块… / 零条证据…
      - 信源局限：原文未披露 / 未标注发布日期 / 无法据此推断…
      - 收尾判词：故不予列入 / 故排除…
    ★ 2026-11-09 实测补进来的两类（都是模型写对了、被旧词表判错的真句）：
      「报告原文未披露岗位明细，故无法据此推断地域间岗位结构差异」
      「问题未限定时间范围，故采用证据中全部可验证的场景性描述作答」
    ★ 之所以不直接信「口径：」这个声明：一个万能前缀只要存在，
      模型迟早会拿它给事实句开道。声明 + 形态，两道都过才放。"""
    t = _META_STRIP.sub('', t)
    if (_META_SELF.search(t) or _META_HEAD.match(t) or _META_ANY.search(t)
            or _META_TAIL.search(t) or _META_ZERO.search(t) or _META_DOC.search(t)):
        return True
    return bool(_META_LACK.match(t) and _META_CANT.search(t) and _META_DATA.search(t))



def bigrams(s):
    """中文没法按空格分词，就用"相邻两字"做指纹（第 1 格用过的老办法）"""
    s = re.sub(r'[^\u4e00-\u9fffA-Za-z0-9]', '', s)
    return set(s[i:i + 2] for i in range(len(s) - 1))


def verify(report, blocks):
    """三层校验。返回一个字典，里面全是"问题清单"和统计。"""
    by_id = {b['sid']: b for b in blocks}
    max_id = len(blocks)

    res = {
        'total_cites': 0,
        'bad_ids': [],        # 编造的编号
        'naked': [],          # 没有引用的结论
        'weak': [],           # 引用了但支撑不住的（疑似张冠李戴）
        'cited': set(),
        'cited_sents': [],    # ★ 带引用的事实断言（算口径句占比时要用）
        'meta': [],           # ★ 元陈述（不算裸结论，但单独列出来给人看）
        'meta_ratio': 0.0,    # ★ 口径句占比
        'meta_abuse': False,  # ★ 占比超限 = 打包事实躲引用，打回重写
        'auto': False,        # ★ 程序自己写的兜底报告（不是模型写的）
        'truncated': '',      # ★ 报告末尾被截断（不是漏引用，是没写完）
        'declared': False,    # ★ 这份报告用了「口径：」标记吗（决定要不要走词表兜底）
    }

    # ★ 2026-11-09：0 篇材料时由【程序】写的兜底报告，不参与引用校验。
    #   它不是模型产出，正文本来就是"程序如实记录检索过程"，
    #   要求这种文字给出处是逻辑错位 —— 之前它把 5 句程序说明算成了裸结论。
    #   标识方式：兜底模板里那句固定小标题（run_veritas.empty_answer 写的）。
    if AUTO_REPORT_MARK in report:
        res['auto'] = True
        return res

    # --- a. 编号存在吗 ---
    all_ids = cites_in(report)
    res['total_cites'] = len(all_ids)
    for n in set(all_ids):
        if n < 1 or n > max_id:
            res['bad_ids'].append('S%d' % n)
        else:
            res['cited'].add('S%d' % n)

    # --- b. 每条结论有引用吗 + c. 引用撑得住吗 ---
    # ★ 2026-11-09：列表项继承前一句的性质。
    #   真跑报告里这样写：「缺什么数据：要回答该问题，需提供——」后面接
    #   ①②③ 三条清单。它们是那句话的续行，不是三条新的事实断言。
    #   这**不是**语义判断，是结构判断（列表项从属于它前面那一句），
    #   规则可枚举：只有前一句是元陈述、且本句以圈码序号开头时才继承。
    # ★ 先看这份报告有没有用「口径：」标记（只用于报告和日志里说明，不影响判定）
    _sents = sentences_of(report)
    _decl = any(_META_MARK.match(x.strip().lstrip('-*• ').strip()) for x in _sents)
    res['declared'] = _decl

    prev_meta = False
    for s in _sents:
        stem = s.strip().lstrip('-*• ').strip()
        cs = cites_in(s)
        # ★★ 一条句子只要挂了引用，就是事实断言 —— 不管它长得像不像口径句。
        #   这条规则是 2026-11-09 被 08/16 两份报告逼出来的：
        #   「Chroma 社区增长迅速…但证据中未提供其 GitHub Star 数 [S6][S12]」
        #   既有事实又有信源局限，词表把它算成口径句，口径占比就被顶到 53%，
        #   触发"滥用"→凭空要求重写一篇好报告。
        #   判据放在"有没有引用"这种**结构事实**上，比任何词表都稳。
        if cs:
            res['cited_sents'].append(s)
            prev_meta = False
        elif is_meta(s) or (prev_meta and _ENUM.match(stem)):
            res['meta'].append(s)      # 元陈述：不要求引用，但要留痕
            prev_meta = True
            continue
        else:
            res['naked'].append(s)
            prev_meta = False
            continue
        # 只对"真实存在"的编号算支撑度
        src = ''
        for n in cs:
            sid = 'S%d' % n
            if sid in by_id:
                src += by_id[sid]['text']
        if not src:
            continue
        gs = bigrams(s)
        gsrc = bigrams(src)
        if not gs:
            continue
        cover = len(gs & gsrc) / len(gs)
        if cover < COVER_THRESHOLD:
            res['weak'].append(([('S%d' % n) for n in cs], s, cover))

    # --- d. 报告末尾被截断？---
    # ★ 2026-11-09 实测：有两份报告的最后一句停在半截 ——
    #     「……但该笔融资发生于美国，不计入中国56」
    #     「所有提及『2025』『2026』的表述均为回溯性统计（如『」
    #   这不是"漏挂引用"，是模型输出被 max_tokens 或网络截断，没写完。
    #   算成裸结论会让指标失真，静默忽略又是掩盖缺陷 —— 所以单独记一类，
    #   在报告和日志里都写明"末尾被截断"，让人知道该重跑。
    res['truncated'] = ''
    _tail = report.rstrip()
    if _tail and _tail[-1] not in '。！？.!?”』"）)':
        if res['naked']:
            _last = res['naked'][-1]
            if _last.strip()[-20:] in _tail:
                res['truncated'] = res['naked'].pop()

    # --- e. 口径句占比闸 ---
    # ★ 这是"模型声明"方案的必要配套。没有它，模型只要给每句话都加「口径：」
    #   就能零引用拿满分 —— 那等于白送一个万能后门。
    #   ★★ 2026-11-09 实测补的一条重要例外：**弃答报告不适用这个闸**。
    #     弃答题（火星/明天点位/不存在的书）正文几乎全在讲"证据里有什么、没有什么"，
    #     口径占比天然 55-60%。原来的 45% 一刀切，等于专门罚"诚实说不知道"的那类报告 ——
    #     一个指标如果惩罚正确行为，它就是坏的。
    n_meta, n_fact = len(res['meta']), len(res['naked']) + len(res['cited_sents'])
    tot = n_meta + n_fact
    res['meta_ratio'] = round(n_meta / tot, 3) if tot else 0.0
    _head = report[:400]
    res['abstained'] = any(w in _head for w in
                           ('未确认', '无法回答', '查不到', '无法确认', '没有可靠数据'))
    res['meta_abuse'] = bool(tot >= 6 and not res['abstained']
                             and res['meta_ratio'] > _META_RATIO_MAX)
    return res


def problems_text(res, max_id):
    """把校验问题写成"给模型看的"清单（重写时用）"""
    lines = []
    if res['bad_ids']:
        lines.append('1) 你引用了不存在的编号：%s。证据里只有 S1 到 S%d，'
                     '这些编号是你编的。' % ('、'.join(res['bad_ids']), max_id))
    if res['naked']:
        lines.append('2) 以下 %d 条结论没有引用编号：' % len(res['naked']))
        for s in res['naked'][:5]:
            lines.append('   · %s' % s[:60])
        lines.append('   ★ 改法只有两种：能挂引用就挂引用；确实是"说这份报告怎么做的"，'
                     '整句改成以「口径：」开头（且不超过 100 字）。')
    if res.get('meta_abuse'):
        lines.append('4) ★ 口径句占了 %.0f%%（%d 条口径 / %d 条断言），超过 45%% 上限。'
                     '这说明你把该带引用的话写成了口径句。'
                     '请把其中能挂引用的句子改回带引用的事实断言。'
                     % (res['meta_ratio'] * 100, len(res['meta']),
                        len(res['naked']) + len(res['cited_sents'])))
    if res.get('meta'):
        # ★ 必须列出来：不列就是"静默放过"，列出来才叫"口径公开"
        lines.append('   （另有 %d 条方法学声明，属于"说报告怎么做的"，不计入裸结论）'
                     % len(res['meta']))
        for s in res['meta'][:3]:
            lines.append('     - %s' % s[:50])
    if res['weak']:
        lines.append('3) 以下结论引用的编号与内容对不上：')
        for cids, s, cov in res['weak'][:5]:
            lines.append('   · %s ← 引了 %s，但那块材料里没有这个说法' % (s[:50], '、'.join(cids)))
    if res.get('truncated'):
        lines.append('5) ★ 你的报告在末尾被截断了，最后一句没写完：「%s」。'
                     '请重新输出【完整】报告，最后一句必须以句号收尾。'
                     % res['truncated'].strip()[-40:])
    return '\n'.join(lines) if lines else ''


# ------------------------------------------------------------------
# ③-b 输出校验：程序只查【可机械查的要素】，不判断"答得对不对"
# ------------------------------------------------------------------
ABSTAIN_WORDS = ('未确认', '无法回答', '查不到', '没有可靠数据', '不足以回答')


def _plain_hit(term, text):
    """忽略空格/连字符/大小写地找词（和搜索层的 term_hit 同一套思路）"""
    t = re.sub(r'[\s\-_]+', '', text or '').lower()
    k = re.sub(r'[\s\-_]+', '', term or '').lower()
    return bool(k) and k in t


def check_answer(report, keys):
    """★ 三层设计的第 ③ 层：程序校验【输出】，不碰内容判断。

    只查三件能机械查的事：
      ① 第一段（结论段）在不在、够不够长、有没有提到问题里的具体实体
      ② 若写了「未确认」，有没有同时给原因和"缺什么数据"
      ③ 若给了结论，第一段有没有挂引用编号
    查不过 → 只返回警示文字，交给人核对；**绝不偷偷改模型写的结论**。

    这跟"程序判可回答性"是两回事：那个是语义判断（程序判不了），
    这个是格式与出处校验（程序能判）。见 §1.68 补充。"""
    warns = []
    for raw in report.split('\n'):
        line = raw.strip()
        if not line or line.startswith('#') or line.startswith('>') or line.startswith('---'):
            continue
        first = line.lstrip('-*• ').strip()
        break
    else:
        return ['报告里没有找到结论段（第一段）']

    if len(first) < 15:
        warns.append('第一段太短，报告可能没有直接回答问题')
    if keys and not any(_plain_hit(k, first) for k in keys):
        warns.append('第一段没提到问题里的具体实体，可能答非所问')

    head = report[:500]
    if any(w in first for w in ABSTAIN_WORDS):
        if not any(w in head for w in ('因为', '由于', '仅', '未公开', '没有', '只', '未')):
            warns.append('写了「未确认」但没说明原因')
        if not any(w in head for w in ('缺什么', '缺少', '需要', '暂无', '缺')):
            warns.append('写了「未确认」但没说明还缺什么数据')
        # ★★ 2026-11-02 撤回：这里曾加过"证据多却弃答 = 可能过度弃答"的提示，
        #   真跑立刻误报（问"总营收是多少元"确实答不了，却因 10 篇材料被报警）。
        #   那是程序又在偷偷判语义 —— 和上一轮被她否掉的是同一类错。
        #   程序只管格式与出处；该不该弃答由模型判断、由人复核，信号客观列出来即可。
    elif not cites_in(first):
        warns.append('第一段给了结论但没挂引用编号，请核对出处')
    return warns


def selftest_verifier(report, blocks):
    """自测：故意往报告里塞两个假货，看校验器抓不抓得到。

    ★ 为什么必须做这个？
      "校验通过"不等于"校验有效"。一个什么都不检查的函数，也能让所有报告通过。
      要证明它真的会动手，唯一办法是【塞个假货进去看它喊不喊】。
      这就是单元测试的思路 —— 生产上每个校验器都该有这么一组自测。"""
    max_id = len(blocks)
    ok = 0
    print('\n   校验器自测（本地跑，不花钱）：')

    # 假货 1：编造一个不存在的编号
    fake1 = CITE_RE.sub('[S%d]' % (max_id + 7), report, count=1)
    if fake1 != report:
        hit = bool(verify(fake1, blocks)['bad_ids'])
        print('      · 把第一处引用改成不存在的 S%d → %s'
              % (max_id + 7, '抓到 ✓' if hit else '漏了 ✗'))
        ok += 1 if hit else 0

    # 假货 2：追加一条没有任何出处的结论
    fake2 = report + '\n\n北京目前有超过三百家具身智能企业，占全国四成以上。'
    hit = bool(verify(fake2, blocks)['naked'])
    print('      · 追加一条没出处的结论 → %s' % ('抓到 ✓' if hit else '漏了 ✗'))
    ok += 1 if hit else 0

    print('      %d/2 —— 校验器不是摆设，它真会动手' % ok)


# ------------------------------------------------------------------
# ④ 出报告：给每条结论挂上可点的出处
# ------------------------------------------------------------------
_SUP_RUN = re.compile(r'(?:<sup>.*?</sup>)+')
_SUP_ONE = re.compile(r'<sup>(\[[\d·]+\]\([^)]*\)|~~[\d·]+~~)</sup>')


def _merge_sup(text):
    """把【紧挨着的一串角标】里指向同一网址的编号合并成 `[1·2](url)`。

    为什么：一句结论后面常挂 [S1][S2][S3][S4][S5]，其中 S1/S2 是同一页切出来的两块，
    网址一模一样 —— 五个角标只有三个不同出处，读起来就是噪声。
    合并只动【展示】，不动编号本身：清单里 S1、S2 还是一条一条列着，审计不受影响。"""
    def _one_run(m):
        seq = []                      # [['ok', url, [nums...]] | ['bad', 原文]]
        for inner in re.findall(r'<sup>(.*?)</sup>', m.group(0)):
            mm = re.match(r'\[([\d·]+)\]\(([^)]*)\)$', inner)
            if not mm:
                seq.append(['bad', inner])
                continue
            nums = mm.group(1).split('·')
            if seq and seq[-1][0] == 'ok' and seq[-1][1] == mm.group(2):
                seq[-1][2].extend(nums)
            else:
                seq.append(['ok', mm.group(2), nums])
        out = []
        for it in seq:
            if it[0] == 'bad':
                out.append('<sup>%s</sup>' % it[1])
            else:
                out.append('<sup>[%s](%s)</sup>' % ('·'.join(it[2]), it[1]))
        return ''.join(out)

    # 只处理"整串都是角标"的片段；不规整的（含 ~~编造编号~~）在 _one_run 里原样留着
    return _SUP_RUN.sub(_one_run, text)
def render_md(report, blocks, question, warnings=None):
    """把引用编号替换成可点的小角标，末尾附证据清单。

    warnings = 程序输出校验的提示，只【摆到明面上】，不改报告结论（不偷偷替人拍板）。

    ★ 第 12 格重做（2026-11-09）：以前每个角标都写「[S3 标题](url)」，
      一条要点挂四个编号 → 正文里塞进 120 个字标题，报告没法读。
      现在学 Perplexity / Consensus 的做法：**正文只留纯数字角标**，
      标题、网址、日期统一沉到底部「证据清单」里编号对照。
      可追溯性一点没减（数字点得动、清单里对得上），可读性回来了。"""
    by_id = {b['sid']: b for b in blocks}

    def repl(m):
        nums, seen, parts = re.findall(r'S(\d+)', m.group(1)), set(), []
        for n in nums:
            if n in seen:          # 同一个编号在一处重复写，只留一个
                continue
            seen.add(n)
            b = by_id.get('S%s' % n)
            if b:
                parts.append('[%s](%s)' % (n, b['url']))
            else:
                parts.append('~~%s~~' % n)      # 编造的编号：就地留疤，不藏
        return '<sup>%s</sup>' % ''.join(parts) if parts else ''

    # ★ 2026-11-09：模型写的「口径：」前缀是给校验器看的，读者不该看见它。
    #   在渲染这一层抹掉（校验用的是带前缀的原文，所以不影响判分）。
    #   抹掉不等于藏 —— 口径句本身照原样留在正文里，读者照样能读到
    #   "其余材料故不予列入"这类话，只是不再看见那个机器标记。
    body = _META_RENDER.sub(r'\1', clean_cites(report))
    body = _merge_sup(CITE_RE.sub(repl, body))

    head = ['# %s' % question, '',
            '> 由求真 Veritas 生成 · %s' % time.strftime('%Y-%m-%d %H:%M'),
            '> **正文里的 [n] 都是角标，点得动；对着末尾「证据清单」的编号查原文。**'
            '带 ~~删除线~~ 的编号表示校验发现模型编造了它。', '']
    if warnings:
        head.append('> ⚠ **程序校验提示**（只提示，不改结论，请人工核对）：')
        for w in warnings:
            head.append('> - %s' % w)
        head.append('')
    # 证据清单附在末尾，方便人工复核。★ 日期照实写：没有就写"未标注"
    dated = sum(1 for b in blocks if b.get('date'))
    tail = ['', '---', '',
            '## 证据清单（共 %d 块，其中 %d 块带可核验日期）' % (len(blocks), dated), '']
    for b in blocks:
        when = b['date'] if b.get('date') else '日期未标注'
        tail.append('- **[S%s]** [%s](%s) — %s · %d 字'
                    % (b['sid'][1:], b['title'][:60], b['url'], when, len(b['text'])))
    return '\n'.join(head) + body + '\n'.join(tail)


# ------------------------------------------------------------------
def main():
    print('=' * 72)
    print(' 第 6 格：引用溯源（模型写报告，程序查它有没有撒谎）')
    print('=' * 72)

    mp = os.path.join(BASE, 'materials.json')
    if not os.path.exists(mp):
        print(' ✗ 没找到 materials.json —— 先双击 step5.cmd 跑一轮')
        return
    with open(mp, 'r', encoding='utf-8') as f:
        data = json.load(f)

    q = data['question']
    materials = data['materials']
    if not materials:
        print(' ✗ materials.json 里没有材料')
        return
    print(' 问题：%s' % q)
    print(' 材料：%d 篇（来自第 5 格）' % len(materials))

    # ① 切证据块
    blocks, evidence = build_evidence(materials)
    print(' 证据：切成 %d 块（S1–S%d），合计 %d 字\n'
          % (len(blocks), len(blocks), sum(len(b['text']) for b in blocks)))
    if not blocks:
        print(' ✗ 材料太短，切不出证据块')
        return

    if not P.find_key():
        print(' ✗ 没找到大模型 key —— 这一格必须调模型')
        return

    # ② 第一次生成
    print('【第 1 步 · 让模型写报告】')
    report, sec, usage = ask_model(q, evidence)
    if not report:
        print(' ✗ 模型没返回内容')
        return
    print('   写完：%d 字，用时 %.1f 秒，token 输入 %s / 输出 %s'
          % (len(report), sec, (usage or {}).get('in'), (usage or {}).get('out')))

    # ③ 校验
    print('\n【第 2 步 · 程序校验（模型自查不算数）】')
    res = verify(report, blocks)
    print('   引用总数 %d 处，覆盖 %d 块证据' % (res['total_cites'], len(res['cited'])))

    bad = bool(res['bad_ids'] or res['naked'])
    if res['bad_ids']:
        print('   ✗ 编造引用 %d 个：%s' % (len(res['bad_ids']), '、'.join(res['bad_ids'][:8])))
    else:
        print('   ✓ 没有编造的编号')
    if res['naked']:
        print('   ✗ 裸结论 %d 条（没有出处）：' % len(res['naked']))
        for s in res['naked'][:3]:
            print('      · %s' % s[:56])
    else:
        print('   ✓ 每条结论都带出处')
    if res['weak']:
        print('   ⚠ 引用对不上 %d 条（疑似张冠李戴，仅提示不判死）：' % len(res['weak']))
        for cids, s, cov in res['weak'][:3]:
            print('      · %s ← 引了 %s（重合度 %.0f%%）' % (s[:40], '、'.join(cids), cov * 100))

    # 校验器自测：证明它不是摆设
    selftest_verifier(report, blocks)

    # ④ 不合格 → 打回重写一次
    if bad:
        print('\n【第 3 步 · 打回重写（只重写一次，防止死循环）】')
        fix = problems_text(res, len(blocks))
        report2, sec2, usage2 = ask_model(q, evidence, fix_note=fix)
        if report2:
            res2 = verify(report2, blocks)
            print('   重写后：%d 字，用时 %.1f 秒' % (len(report2), sec2))
            print('   编造引用 %d 个 / 裸结论 %d 条'
                  % (len(res2['bad_ids']), len(res2['naked'])))
            if len(res2['bad_ids']) + len(res2['naked']) <= len(res['bad_ids']) + len(res['naked']):
                report, res = report2, res2
                print('   ✓ 采用了重写版（问题更少）')
            else:
                print('   ⚠ 重写版更差，保留第一版')
            if usage2:
                usage = {'in': (usage or {}).get('in', 0) + usage2['in'],
                         'out': (usage or {}).get('out', 0) + usage2['out']}

    # ⑤ 出报告
    md = render_md(report, blocks, q)
    with open(OUT_MD, 'w', encoding='utf-8') as f:
        f.write(md)
    print('\n【第 4 步 · 出报告】')
    print('   已写入 report.md（%d 字）' % len(md))
    print('   每条结论后面的编号都能点回原文；编造的编号会被标成删除线。')

    # 摘几行给屏幕看
    print('\n' + '-' * 72)
    shown = 0
    for line in report.split('\n'):
        if shown >= 14:
            print('   ...（完整内容见 report.md）')
            break
        if line.strip():
            print('   ' + line[:96])
            shown += 1

    print('\n' + '=' * 72)
    print(' 本格结论（这才是"求真"的立身之本）：')
    print('   · 模型写的每一句话，程序都拿编号回证据表里查过')
    print('   · 查不到编号 = 它编的；没编号 = 裸结论；编号对不上 = 张冠李戴')
    print('   · 这三类错误，光靠"问模型你引用得对吗"是抓不到的 —— 它永远说对')
    print('   · 累计 token：输入 %s / 输出 %s（第 7 格会把它换算成钱）'
          % ((usage or {}).get('in'), (usage or {}).get('out')))
    print('=' * 72)


if __name__ == '__main__':
    main()
