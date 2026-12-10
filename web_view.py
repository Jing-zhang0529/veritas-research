# -*- coding: utf-8 -*-
"""
求真 Veritas · 报告查看器（只读）

为什么单独写一个查看器而不是改引擎：
引擎（run_veritas.py 等 12 步）已经稳定，任何改动都要重跑评测集验证。
查看器只读 tasks/index.json 和 tasks/*.md，跟引擎完全解耦——
引擎出问题不影响看报告，看报告也不需要联网、不需要 key。

启动：python web_view.py  （或双击 Veritas_看报告网页.cmd）
依赖：无。只用 Python 标准库。
"""
import html
import json
import re
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
TASKS_DIR = ROOT / "tasks"
INDEX = TASKS_DIR / "index.json"
PORT = 8899

# ---------------------------------------------------------------- Markdown

MD_LINK = re.compile(r"\[([^\]]*)\]\((https?://[^\s)]+)\)")
BOLD = re.compile(r"\*\*([^*]+)\*\*")
STRIKE = re.compile(r"~~([^~]+)~~")


def _inline(s: str) -> str:
    s = MD_LINK.sub(r'<a href="\2" target="_blank" rel="noopener">\1</a>', s)
    s = BOLD.sub(r"<strong>\1</strong>", s)
    # 删除线在 Veritas 里有专门含义：校验判定模型编造了这个引用
    s = STRIKE.sub(r'<del class="fabricated" title="校验判定：此引用为模型编造">\1</del>', s)
    return s


def md_to_html(text: str) -> str:
    out, buf, in_ul = [], [], False

    def flush_p():
        if buf:
            out.append("<p>" + _inline(" ".join(buf)) + "</p>")
            buf.clear()

    def close_ul():
        nonlocal in_ul
        if in_ul:
            out.append("</ul>")
            in_ul = False

    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            flush_p()
            close_ul()
            continue
        if line.startswith("---") and set(line.strip()) == {"-"}:
            flush_p()
            close_ul()
            out.append("<hr>")
        elif line.startswith("#"):
            flush_p()
            close_ul()
            level = len(line) - len(line.lstrip("#"))
            # 文首的一级标题和二级标题都按 h2 走（h1 留给页头）；
            # 三级标题（报告的「一、二、三」）用 h3，带左侧竖线，是全篇的节奏点。
            tag = {1: "h2", 2: "h2", 3: "h3", 4: "h4"}.get(level, "h4")
            out.append(f"<{tag}>{_inline(line[level:].strip())}</{tag}>")
        elif line.startswith(">"):
            flush_p()
            close_ul()
            out.append(f"<blockquote>{_inline(line[1:].strip())}</blockquote>")
        elif re.match(r"^\s*[-*]\s+", line):
            flush_p()
            if not in_ul:
                out.append("<ul>")
                in_ul = True
            out.append("<li>" + _inline(re.sub(r"^\s*[-*]\s+", "", line)) + "</li>")
        else:
            close_ul()
            buf.append(line.strip())
    flush_p()
    close_ul()
    return "\n".join(out)


# ---------------------------------------------------------------- 数据

def load_index():
    if not INDEX.exists():
        return []
    try:
        rows = json.loads(INDEX.read_text(encoding="utf-8"))
    except Exception:
        return []
    return [r for r in rows if (ROOT / r.get("report_file", "")).exists()]


def stats(rows):
    n = len(rows)
    if not n:
        return {}
    return {
        "n": n,
        "materials": sum(r.get("materials", 0) for r in rows),
        "blocks": sum(r.get("blocks", 0) for r in rows),
        "cites": sum(r.get("cites", 0) for r in rows),
        "bad": sum(r.get("bad", 0) for r in rows),
        "naked": sum(r.get("naked", 0) for r in rows),
        "secs": round(sum(r.get("secs", 0) for r in rows) / n, 1),
        "tin": sum(r.get("tin", 0) for r in rows),
        "tout": sum(r.get("tout", 0) for r in rows),
    }


# ---------------------------------------------------------------- 模板

CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f7f7f8;color:#16181d;
  font:14px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
a{color:#1a4fa0;text-decoration:none}
a:hover{text-decoration:underline}
.wrap{max-width:1080px;margin:0 auto;padding:28px 22px 70px}
header{border-bottom:2px solid #16181d;padding-bottom:14px;margin-bottom:22px;
  display:flex;align-items:baseline;gap:14px;flex-wrap:wrap}
header h1{font-size:19px;margin:0;letter-spacing:-.2px}
header .tag{font-size:12px;color:#6b7280;border:1px solid #d1d5db;border-radius:3px;
  padding:1px 7px}
header .right{margin-left:auto;font-size:12px;color:#6b7280}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:1px;
  background:#e3e5e9;border:1px solid #e3e5e9;margin-bottom:24px}
@media(max-width:760px){.kpis{grid-template-columns:repeat(2,1fr)}}
.kpi{background:#fff;padding:13px 15px}
.kpi .k{font-size:11px;color:#6b7280;letter-spacing:.03em}
.kpi .v{font-size:22px;font-weight:650;font-variant-numeric:tabular-nums;margin-top:3px}
.kpi .v.good{color:#0d7a4a}
.kpi .v.zero{color:#0d7a4a}
.kpi .u{font-size:12px;color:#9ca3af;margin-left:3px;font-weight:400}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e3e5e9}
th{text-align:left;font-size:11.5px;color:#6b7280;font-weight:600;padding:9px 11px;
  border-bottom:1px solid #e3e5e9;background:#fbfbfc;white-space:nowrap}
td{padding:9px 11px;border-bottom:1px solid #f0f1f3;font-size:13px;vertical-align:top}
tr:hover td{background:#fafbfd}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;font-variant-numeric:tabular-nums}
td.q{max-width:520px}
td.q a{color:#16181d}
.bad{color:#b42318;font-weight:600}
.ok{color:#0d7a4a}
.mono{font-variant-numeric:tabular-nums}
.report{background:#fff;border:1px solid #e3e5e9;padding:34px 40px;max-width:820px}
.report h2{font-size:21px;line-height:1.45;margin:0 0 16px;letter-spacing:-.3px}
.report h3{font-size:16px;margin:26px 0 10px;padding-left:9px;border-left:3px solid #16181d}
.report h4{font-size:14px;margin:20px 0 8px;color:#374151}
.report p{margin:10px 0}
.report ul{margin:8px 0;padding-left:22px}
.report li{margin:6px 0}
.report blockquote{margin:12px 0;padding:9px 14px;background:#f9fafb;
  border-left:3px solid #d1d5db;color:#4b5563;font-size:13px}
.report hr{border:none;border-top:1px solid #e3e5e9;margin:24px 0}
sup{font-size:10.5px;line-height:0}
sup a{background:#eef2f9;color:#1a4fa0;padding:0 3px;border-radius:2px;font-weight:600}
sup a:hover{background:#dbe6f7;text-decoration:none}
del.fabricated{color:#b42318;text-decoration:line-through}
.back{font-size:12.5px;color:#6b7280;margin-bottom:14px;display:inline-block}
.note{margin-top:26px;padding:12px 15px;background:#fff;border:1px solid #e3e5e9;
  font-size:12px;color:#6b7280;line-height:1.75}
footer{margin-top:34px;font-size:11.5px;color:#9ca3af}
"""


def page(title, body):
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{html.escape(title)}</title><style>{CSS}</style></head><body>
<div class="wrap">{body}</div></body></html>"""


def render_home(rows):
    s = stats(rows)
    if not s:
        return page("求真 Veritas", "<header><h1>求真 Veritas</h1></header>"
                                    "<p>还没有任务记录。先跑一次 <code>python run_veritas.py \"问题\"</code>。</p>")

    kpis = [
        ("累计任务", s["n"], "", ""),
        ("抓取材料", s["materials"], "篇", ""),
        ("证据块", s["blocks"], "块", ""),
        ("引用角标", s["cites"], "处", ""),
        ("编造引用", s["bad"], "处", "zero" if s["bad"] == 0 else "bad"),
        ("最近 10 次裸结论", sum(r.get("naked", 0) for r in rows[-10:]), "处", "zero"),
        ("平均耗时", s["secs"], "秒", ""),
        ("累计 token", f"{s['tin'] + s['tout']:,}", "", ""),
    ]
    kpi_html = "".join(
        f'<div class="kpi"><div class="k">{k}</div>'
        f'<div class="v {cls}">{v}<span class="u">{u}</span></div></div>'
        for k, v, u, cls in kpis)

    trs = []
    for r in rows:
        bad = r.get("bad", 0)
        naked = r.get("naked", 0)
        trs.append(f"""<tr>
<td class="mono" style="color:#6b7280;white-space:nowrap">{html.escape(r.get('finished',''))[:16]}</td>
<td class="q"><a href="/t/{r['task_id']}">{html.escape(r.get('question',''))}</a></td>
<td class="n">{r.get('materials',0)}</td>
<td class="n">{r.get('cites',0)}</td>
<td class="n {'bad' if bad else 'ok'}">{bad}</td>
<td class="n {'bad' if naked else 'ok'}">{naked}</td>
<td class="n">{r.get('secs',0)}</td>
</tr>""")

    body = f"""<header>
<h1>求真 Veritas</h1><span class="tag">深度研究 · 每句带出处</span>
<span class="right">共 {s['n']} 次真实任务，全部来自 tasks/index.json</span>
</header>
<div class="kpis">{kpi_html}</div>
<table><thead><tr>
<th>完成时间</th><th>研究问题</th><th class="n">材料</th><th class="n">引用</th>
<th class="n">编造</th><th class="n">裸结论</th><th class="n">秒</th>
</tr></thead><tbody>{''.join(trs)}</tbody></table>
<div class="note">
<b>「编造」和「裸结论」是程序数出来的，不是模型自己报的。</b>
写作完之后，程序会拿报告里的每个编号回证据表里查：编号不存在 = 编造引用；
陈述句没有编号 = 裸结论；编号存在但那句话不在原文里 = 张冠李戴。
三项任意一项超限，报告会被打回重写，重写次数有上限。
</div>
<footer>Veritas · 报告查看器（只读）· 引擎与展示层解耦</footer>"""
    return page("求真 Veritas · 任务总览", body)


def render_task(row):
    path = ROOT / row.get("report_file", "")
    if not path.exists():
        return page("报告不存在", "<p>报告文件已丢失。</p>")
    md = path.read_text(encoding="utf-8", errors="ignore")
    body_html = md_to_html(md)
    meta = (f"材料 {row.get('materials',0)} 篇 · 证据 {row.get('blocks',0)} 块 · "
            f"引用 {row.get('cites',0)} 处 · 编造 {row.get('bad',0)} · "
            f"裸结论 {row.get('naked',0)} · 耗时 {row.get('secs',0)} 秒")
    return page(row.get("question", "报告"), f"""
<a class="back" href="/">← 返回任务列表</a>
<div class="report">
{body_html}
</div>
<div class="note">{html.escape(meta)}</div>""")


# ---------------------------------------------------------------- 服务

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, content, code=200, ctype="text/html; charset=utf-8"):
        data = content.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        rows = load_index()
        if u.path == "/":
            return self._send(render_home(rows))
        if u.path == "/api/tasks":
            return self._send(json.dumps(rows, ensure_ascii=False), ctype="application/json; charset=utf-8")
        m = re.match(r"^/t/([\w\-]+)$", u.path)
        if m:
            tid = m.group(1)
            row = next((r for r in rows if r.get("task_id") == tid), None)
            if not row:
                return self._send(page("未找到", "<p>没有这个任务。</p>"), 404)
            return self._send(render_task(row))
        self._send(page("404", "<p>页面不存在。</p>"), 404)


def main():
    port = PORT
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        port = int(sys.argv[1])
    rows = load_index()
    print("=" * 56)
    print("  求真 Veritas · 报告查看器")
    print("=" * 56)
    print(f"  任务  {len(rows)} 条")
    print(f"  地址  http://127.0.0.1:{port}")
    print("  关闭窗口即停止")
    print("=" * 56)
    try:
        webbrowser.open(f"http://127.0.0.1:{port}")
    except Exception:
        pass
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
