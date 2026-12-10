# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 第 1 格：在您自己的文件里找答案（离线版）
=========================================================

【这一格要解决的问题】
 您有一个装了几百个文件的文件夹（课程 HTML、笔记、作业说明……），
 想就里面的内容问个问题。但模型一次能读的字数是有限的（上下文窗口），
 而且塞得越多越贵、越容易被无关内容带偏。
 所以必须先做一件事 —— 【检索】：先把最相关的几小段挑出来。

 【这一步是所有 RAG 和研究型 Agent 的地基。】
 真实项目里模型答非所问，十次有八次病根不在模型，在这一步。

【数据源】
 只认这四种：.md  .txt  .html  .py
 默认指向用户的工作区（那里现在有 61 个 md + 8 个课程 HTML）。
 想换地方？改下面 CORPUS_ROOT 那一行。

【怎么跑】
 双击 step1.cmd，或者命令行：python step1_search.py 您想问的话
"""

import os
import re
import html
import sys
from collections import Counter

# ============ 三个可以随便改的旋钮 ============
CORPUS_ROOT = r"D:\projects\2026-09-21-14-46-39"   # 搜哪个文件夹
TOP_K = 5          # 返回几条结果
CHUNK_SIZE = 300   # 每段多少字
# ============================================

# 这些目录跳过（都是机器生成的东西，不是人写的资料）
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".pytest_cache", ".venv", "site-packages", "courses"}
READ_EXTS = {".md", ".txt", ".html", ".py"}
MAX_FILES = 400          # 最多读多少个文件（防止扫太久）
MAX_FILE_CHARS = 300000  # 单个文件最多读多少字


def read_file_text(path):
    """读一个文件。HTML 必须剥掉标签，否则搜出来全是 <div class=...> 这种垃圾"""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            raw = f.read(MAX_FILE_CHARS)
    except Exception:
        return ""
    if path.lower().endswith(".html"):
        # 先删脚本和样式（这俩占了一大半，而且全是噪音）
        raw = re.sub(r"<script[\s\S]*?</script>", " ", raw, flags=re.I)
        raw = re.sub(r"<style[\s\S]*?</style>", " ", raw, flags=re.I)
        raw = re.sub(r"<[^>]+>", " ", raw)     # 剩下的尖括号全删
        raw = html.unescape(raw)               # &nbsp; 这类还原成正常字符
    return raw


def split_chunks(text, size=CHUNK_SIZE):
    """把长文切成小段。为什么不整篇给？因为要能精确到"第几段"——后面引用溯源要用"""
    text = re.sub(r"\s+", " ", text).strip()
    return [text[i:i + size] for i in range(0, len(text), size)]


def load_corpus(root):
    """把文件夹里所有能读的文件都读进来，返回 [(相对路径, 正文), ...]"""
    docs = []
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if os.path.splitext(fn)[1].lower() not in READ_EXTS:
                continue
            p = os.path.join(dirpath, fn)
            t = read_file_text(p)
            if len(t) < 50:        # 太短的文件没意义
                continue
            docs.append((os.path.relpath(p, root), t))
            n += 1
            if n >= MAX_FILES:
                return docs
    return docs


def make_keys(query):
    """把问题拆成关键词。英文按空格拆；中文没有空格，所以切成"两字一组" """
    keys = set()
    cleaned = re.sub(r"[^\w\u4e00-\u9fff]+", "", query)
    for i in range(len(cleaned) - 1):
        bg = cleaned[i:i + 2]
        if re.search(r"[\u4e00-\u9fff]", bg):
            keys.add(bg)
    for w in cleaned.split():
        if w:
            keys.add(w.lower())
    return keys


def search(corpus, query, top_k=TOP_K):
    """打分：一段里命中的关键词越多分越高。就这么朴素，但真的能用"""
    keys = make_keys(query)
    hits = []
    for path, text in corpus:
        for idx, chunk in enumerate(split_chunks(text)):
            low = chunk.lower()
            score = sum(1 for k in keys if k in low)
            if score:
                hits.append((score, path, idx, chunk))
    hits.sort(key=lambda x: -x[0])
    return hits[:top_k]


def main():
    q = " ".join(sys.argv[1:]).strip()
    if not q:
        q = input("您想查什么：").strip()

    print("=" * 64)
    print("第 1 格：在您自己的文件里找答案")
    print("=" * 64)
    print("资料库：%s" % CORPUS_ROOT)

    corpus = load_corpus(CORPUS_ROOT)

    # ---- 先让您看清楚：这个"数据源"里到底装了什么 ----
    by_ext = Counter()
    chars_by_ext = Counter()
    for path, text in corpus:
        ext = os.path.splitext(path)[1].lower()
        by_ext[ext] += 1
        chars_by_ext[ext] += len(text)
    print("-" * 64)
    print("读进来了 %d 个文件，构成如下：" % len(corpus))
    for ext, cnt in by_ext.most_common():
        print("   %-6s %3d 个   约 %6d 字" % (ext, cnt, chars_by_ext[ext] // 1000 * 1000))
    total_chars = sum(len(t) for _, t in corpus)
    print("   合计约 %d 万字" % (total_chars // 10000))
    print("-" * 64)

    hits = search(corpus, q)
    if not hits:
        print("没找到相关片段。换个说法试试，或者把 CORPUS_ROOT 指到别的文件夹。")
        return

    print("您的问题：%s" % q)
    print("-" * 64)
    for rank, (score, path, idx, chunk) in enumerate(hits, 1):
        print("[%d] 相关度 %-3d  来自：%s  （第 %d 段）" % (rank, score, path, idx + 1))
        print("    " + chunk[:110].strip() + " ...")
        print()

    picked = sum(len(c) for _, _, _, c in hits)
    print("=" * 64)
    print("就是这几段了：从约 %d 万字里，只挑出 %d 段（约 %d 字）"
          % (total_chars // 10000, len(hits), picked))
    print("模型还没出场。但它出场之前，必须先有这一步 —— 这就叫【检索】。")
    print("=" * 64)


if __name__ == "__main__":
    main()
