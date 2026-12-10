# -*- coding: utf-8 -*-
"""
=========================================================
 求真 Veritas · 冒烟测试：我的大模型到底通不通？
=========================================================

【为什么要有这一步】
 真实项目接任何外部服务之前，第一件事是【单独验证它能通】。
 不然后面出了 bug，您根本分不清是"模型挂了"还是"我代码写错了"。
 这一步业界叫 smoke test（冒烟测试）—— 通电之后先看看冒不冒烟。

 它做三件事：
   ① 找 key（环境变量 / .env / 代码里的常量）
   ② 列出这家厂商现在有哪些模型能用（名字经常变，别靠记）
   ③ 用配置里那个模型发一句最短的话，看它回不回、花了多少 token

【怎么跑】
 先双击 setup_key.cmd 存 key，然后双击 check_llm.cmd
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import step4_plan as P          # 复用里面的 key 查找、base_url、模型名


def main():
    print('=' * 70)
    print(' 冒烟测试：Veritas 用的大模型通不通')
    print('=' * 70)

    # ---------- ① key ----------
    key = P.find_key()
    if not key:
        print(' ✗ 没找到 key。')
        print('   三种办法任选其一：')
        print('     a) 双击 setup_key.cmd，把 key 敲进去（推荐）')
        print('     b) 在 step4_plan.py 里给 LLM_API_KEY 赋值')
        print('     c) 在本目录建 .env 文件，写一行：DASHSCOPE_API_KEY=sk-xxx')
        return
    print(' ✓ 找到 key：%s...%s （长度 %d）' % (key[:6], key[-4:], len(key)))
    print('   接口地址：%s' % P.LLM_BASE_URL)
    print('   配置的模型：%s' % P.LLM_MODEL)

    try:
        from openai import OpenAI
    except Exception as e:
        print(' ✗ openai 包没装：%s' % e)
        return
    client = OpenAI(api_key=key, base_url=P.LLM_BASE_URL)

    # ---------- ② 这家现在有哪些模型 ----------
    print('-' * 70)
    print(' 这家厂商现在可用的模型（名字会变，以这里为准）：')
    try:
        models = client.models.list()
        names = sorted(m.id for m in models.data)
        if names:
            show = [n for n in names if any(k in n.lower()
                    for k in ('qwen', 'qwq', 'deepseek', 'glm', 'llama'))]
            for n in (show or names)[:25]:
                print('   · %s' % n)
            if len(names) > 25:
                print('   ...还有 %d 个' % (len(names) - 25))
        else:
            print('   （返回为空，可能是权限或接口版本问题）')
    except Exception as e:
        print('   列不出来：%s: %s' % (type(e).__name__, e))
        print('   （不影响使用，只是没法自动列；模型名要自己去控制台查）')

    # ---------- ③ 真发一句话 ----------
    print('-' * 70)
    print(' 用【%s】发一句最短的话试试：' % P.LLM_MODEL)
    t0 = time.time()
    try:
        resp = client.chat.completions.create(
            model=P.LLM_MODEL,
            messages=[{'role': 'user', 'content': '只回复两个字：正常'}],
            temperature=0,
            timeout=30,
        )
        sec = time.time() - t0
        txt = (resp.choices[0].message.content or '').strip()
        print(' ✓ 通了！耗时 %.1f 秒' % sec)
        print('   模型回的：%s' % txt[:100])
        try:
            u = resp.usage
            print('   token：输入 %d / 输出 %d / 合计 %d'
                  % (u.prompt_tokens, u.completion_tokens, u.total_tokens))
        except Exception:
            pass
        print('-' * 70)
        print(' 接下来：双击 step4.cmd，看它用真实模型怎么拆问题。')
        if P.LLM_MODEL not in str(names if 'names' in dir() else ''):
            print(' （小提示：如果上面列的模型里没有 %s，' % P.LLM_MODEL)
            print('   就把 step4_plan.py 里的 LLM_MODEL 改成列表里有的名字）')
    except Exception as e:
        print(' ✗ 调用失败：%s: %s' % (type(e).__name__, e))
        print('-' * 70)
        print(' 最常见的三种原因：')
        print('   1) 模型名不对 —— 看上面列出来的名单，改 LLM_MODEL')
        print('   2) 这个 key 没开通该模型 —— 去阿里云百炼控制台开通')
        print('   3) base_url 写错 —— 百炼的兼容口是 .../compatible-mode/v1')
    print('=' * 70)


if __name__ == '__main__':
    main()
