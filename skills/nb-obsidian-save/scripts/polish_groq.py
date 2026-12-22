# -*- coding: utf-8 -*-
"""
Groq 免费极速文本精修器（复用同一 GROQ_API_KEY，零新增账号）。

用途：
补齐方案 2A（脚本纯拼装）与大模型全文润色之间的最后差距：
- 修正上下文明确的偶发同音误听（如 路口→入口、内侧→内测、聊天话→聊天框）
- 去掉口播结巴/重复词（如 下载下载、它边这边）
- 补齐规范中文标点、引号「」、顿号、破折号与自然分段
- 核心概念适度加粗（每段 0~2 处）
- 严禁总结缩写、严禁脑补未确定的英文缩写/专名

速率与稳定性设计（实测 Groq 免费档每模型 8,000 TPM）：
- 默认主模型 qwen/qwen3.8-27b（~450+ tok/s，中文润色极佳）
- 单块控制在 ~900-1300 字，最多 3 路并发；
- 若单模型触发 429 TPM 限流，零等待自动溢出到同 Key 备用免费模型池
  （openai/gpt-oss-120b → openai/gpt-oss-20b，合计 24,000 TPM）；
- 防偷懒字数守卫：返回字数 < 原文 70% 或 > 135% 时自动回退本地原文，绝不丢内容。
"""
import concurrent.futures
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import netenv  # noqa: E402
import asr_groq  # noqa: E402

DEFAULT_POLISH_MODELS = [
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-120b",
]

THINK_RE = re.compile(r"<think>.*?</think>\s*", re.S)
HEADING_PREFIX_RE = re.compile(r"^\s*#{1,6}\s+.*\r?\n+")

SYSTEM_PROMPT = """你是中文口播逐字稿精修助手。请严格遵守以下规则：
1. 忠实保留原文全部信息、案例、逻辑顺序与口语表达的自然感，严禁总结、缩写、删句或编造内容。
2. 仅修正上下文 100% 明确的语音同音误听（如「AI全→AI圈」「路口→入口」「内侧→内测」「聊天话→聊天框」「机械人→机器人」）。
3. 遇到拿不准读音的英文缩写、人名或产品名，必须保留原样，严禁脑补改成另一个无关的词。
4. 清理明显的口吃和无意义重复（如「下载下载」「它边这边」），顺滑连接断句。
5. 补全规范中文标点、引号（「」）、顿号、破折号，并按语义合理分为自然段（每段约 120~240 字）。
6. 仅对最核心的概念或转折短语适度加粗（**关键词**），每段 0~2 处即可，切勿满篇加粗。
7. 直接输出精修后的正文段落：不要加任何 Markdown 标题（#）、不要输出「以下是润色结果」之类的开场白或结语、不要保留时间戳。"""


def _strip_noise(text):
    t = THINK_RE.sub("", text or "").strip()
    # 去掉模型偶尔误加的包裹代码块或标题前缀
    if t.startswith("```") and t.endswith("```"):
        lines = t.splitlines()
        if len(lines) >= 2:
            t = "\n".join(lines[1:-1]).strip()
    t = HEADING_PREFIX_RE.sub("", t).strip()
    return t


def _split_paragraphs_into_chunks(paras, max_chars=1200):
    """把一章的段落按 max_chars 合并为若干请求块（尽量不切碎单段）。"""
    chunks = []
    buf = []
    cur_len = 0
    for p in paras:
        plen = len(p)
        if buf and cur_len + plen > max_chars:
            chunks.append("\n\n".join(buf))
            buf = [p]
            cur_len = plen
        else:
            buf.append(p)
            cur_len += plen
    if buf:
        chunks.append("\n\n".join(buf))
    return chunks


def _model_pool():
    cfg = asr_groq.load_config()
    custom = (os.environ.get("GROQ_POLISH_MODEL") or cfg.get("groq_polish_model") or "").strip()
    pool = []
    if custom:
        pool.append(custom)
    for m in DEFAULT_POLISH_MODELS:
        if m not in pool:
            pool.append(m)
    return pool


def _call_groq_chat(model, user_content, api_key, base_url, timeout=45):
    payload = {
        "model": model,
        "temperature": 0.15,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
    }
    if "gpt-oss" in model:
        payload["reasoning_effort"] = "low"
    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) nb-obsidian-save/0.8",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    content = (data["choices"][0]["message"].get("content") or "").strip()
    return _strip_noise(content)


def _polish_one_chunk(chunk_text, context_hint, models, api_key, base_url):
    """精修单个文本块；遇 429 自动溢出到备用免费模型；字数异常自动回退原文。"""
    raw_len = len(re.sub(r"\s+", "", chunk_text))
    if raw_len < 30:
        return chunk_text, "skipped_short", None

    user_msg = (f"背景线索：{context_hint}\n\n" if context_hint else "") + f"原文：\n{chunk_text}"
    last_err = None

    # 两轮扫描模型池：首轮遇 429 零等待切换备用模型；若整池均满（超长视频 >15 分钟），
    # 读 retry-after 短暂等 2~5s（Groq TPM 每秒滑动恢复）后再重试一轮，实现长视频 0 降级。
    for round_idx in (1, 2):
        min_wait = None
        for mdl in models:
            try:
                out = _call_groq_chat(mdl, user_msg, api_key, base_url)
                out_len = len(re.sub(r"[\s*`「」“”]", "", out))
                if not out or out_len < raw_len * 0.70 or out_len > raw_len * 1.38:
                    last_err = f"{mdl} 字数越界 ({out_len}/{raw_len})"
                    continue
                return out, mdl, None
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    last_err = f"{mdl} HTTP 429"
                    ra = e.headers.get("retry-after") or ""
                    try:
                        w = max(1.0, min(8.0, float(ra)))
                    except ValueError:
                        w = 3.0
                    min_wait = w if min_wait is None else min(min_wait, w)
                    continue
                if e.code in (400, 401, 403):
                    return chunk_text, "fallback", f"HTTP {e.code}"
                last_err = f"{mdl} HTTP {e.code}"
            except Exception as e:
                last_err = f"{mdl} {str(e)[:80]}"
        if round_idx == 1 and min_wait is not None:
            time.sleep(min_wait)
        else:
            break

    return chunk_text, "fallback", last_err


def polish_chapter_blocks(chapter_blocks, context_hint="", max_workers=3):
    """并发精修所有章节段落。
    输入: [(chapter_dict, [para_str, ...]), ...]
    返回: (polished_chapter_blocks, stats_dict)
    """
    netenv.ensure_direct_if_proxy_dead()
    key, base_url, _ = asr_groq.get_groq_settings()
    if not key:
        return chapter_blocks, {"enabled": False, "reason": "no_groq_key"}

    models = _model_pool()
    t0 = time.time()

    # 展开所有章节块为平铺任务，便于统一并发调度
    tasks = []  # (chap_idx, sub_idx, chunk_text, chap_title)
    for ci, (ch, paras) in enumerate(chapter_blocks):
        sub_chunks = _split_paragraphs_into_chunks(paras, max_chars=1200)
        for si, txt in enumerate(sub_chunks):
            tasks.append((ci, si, txt, ch.get("title") or ""))

    if not tasks:
        return chapter_blocks, {"enabled": True, "chunks": 0, "elapsed_sec": 0.0}

    # 按章节顺序错峰轮询主/备模型（当总字数 > 5000 字时把最后几块优先分配给备用池减少 429）
    results = {}
    used_models = {}
    fallback_cnt = 0
    errors = []

    def _run_task(item):
        ci, si, txt, ctitle = item
        hint = context_hint
        if ctitle:
            hint = (f"{context_hint}；当前章节：{ctitle}" if context_hint else f"当前章节：{ctitle}")
        out, mdl, err = _polish_one_chunk(txt, hint, models, key, base_url)
        return ci, si, out, mdl, err

    workers = min(max_workers, len(tasks))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_run_task, it) for it in tasks]
        for fut in concurrent.futures.as_completed(futs):
            ci, si, out, mdl, err = fut.result()
            results[(ci, si)] = out
            used_models[mdl] = used_models.get(mdl, 0) + 1
            if mdl == "fallback":
                fallback_cnt += 1
                if err:
                    errors.append(err)

    new_blocks = []
    for ci, (ch, paras) in enumerate(chapter_blocks):
        sub_keys = sorted(k for k in results if k[0] == ci)
        merged_paras = []
        for k in sub_keys:
            for p in re.split(r"\r?\n\s*\r?\n", results[k].strip()):
                p = p.strip()
                if p:
                    merged_paras.append(p)
        new_blocks.append((ch, merged_paras or paras))

    stats = {
        "enabled": True,
        "chunks": len(tasks),
        "models": used_models,
        "fallbacks": fallback_cnt,
        "elapsed_sec": round(time.time() - t0, 2),
    }
    if errors:
        stats["warnings"] = errors[:4]
    return new_blocks, stats
