# query_rewriter.py
"""查询改写：三档清晰度判定，只调用后台 DashScope LLM。

  2 = 清晰    → 直接用原查询检索；
  1 = 略模糊  → 后台静默改写（原查询 + 最多 N 条改写，RRF 融合）；
  0 = 很模糊  → 生成恰好两条不同意图候选，前端展示供用户下轮澄清，
               同时原查询 + 两条候选一起参与检索。

本地 0.5B 学生模型仅负责安全过滤，与本模块无关。
任何失败/超时一律退回原查询，绝不阻塞检索链路。
"""
import json
import threading
from functools import lru_cache
from typing import List, Tuple

from langchain_openai import ChatOpenAI
from config import (
    logger, API_KEY, BASE_URL,
    REWRITE_ENABLED, MODEL_NAME, REWRITE_TIMEOUT, REWRITE_MAX_VARIANTS,
)

_llm = None
_llm_lock = threading.Lock()


def _get_llm() -> ChatOpenAI:
    global _llm
    if _llm is None:
        with _llm_lock:
            if _llm is None:
                _llm = ChatOpenAI(
                    api_key=API_KEY,
                    base_url=BASE_URL,
                    model=MODEL_NAME,   # 复用 .env 里配置的后台模型
                    temperature=0.0,
                    timeout=REWRITE_TIMEOUT,
                    max_retries=0,
                )
    return _llm


_CLARITY_SYSTEM = (
    "你是检索查询清晰度判定器。判断用户查询作为知识库检索词的清晰程度，分三档：\n"
    "2 = 清晰：主题明确、术语具体、无歧义，可直接用于向量检索。\n"
    "1 = 略模糊：口语化、措辞不规范、轻度指代（如\u201c那个\u201d\u201c这个\u201d），"
    "但意图基本可确定，可自动改写成规范表达。\n"
    "0 = 很模糊：存在两种以上明显不同的意图解读，或缺少关键信息，"
    "无法确定用户到底想要什么。\n"
    "只输出 2、1 或 0，不要输出其它文字。"
)

_REWRITE_SYSTEM = (
    "你是知识库检索查询改写器。用户查询口语化或有歧义，"
    f"请生成最多 {REWRITE_MAX_VARIANTS} 条等价或互补的检索表达：\n"
    "1. 口语转正式书面表达，补全领域术语（如\u201cAI看片子\u201d→\u201c深度学习医学影像辅助诊断\u201d）；\n"
    "2. 同义词/近义词替换，覆盖不同措辞；\n"
    "3. 若有歧义，按不同可能意图各给一条。\n"
    "要求：保持原意，不回答问题，不添加原文没有的具体事实。\n"
    "只输出 JSON 数组，如 [\"表达1\", \"表达2\"]，不要输出其它文字。"
)

_INTENT_SYSTEM = (
    "用户查询非常模糊，存在多种明显不同的意图。"
    "请给出恰好两条最可能的不同意图解读，每条是一句完整、明确的检索表达。\n"
    "要求：两条解读必须指向明显不同的方向，覆盖用户最可能的两种需求；"
    "保持克制，不添加原文没有的具体事实，不回答问题。\n"
    "只输出 JSON 数组，如 [\"解读1\", \"解读2\"]，不要输出其它文字。"
)


def _clarity_level(query: str) -> int:
    """三档清晰度判定：2清晰 / 1略模糊 / 0很模糊。失败按清晰处理（不阻塞）。"""
    try:
        resp = _get_llm().invoke([
            ("system", _CLARITY_SYSTEM),
            ("user", query),
        ])
        text = (resp.content or "").strip()
        if text and text[-1] in ("0", "1", "2"):
            return int(text[-1])
        logger.warning(f"[Rewrite] 清晰度判定输出异常，按清晰处理: {text!r}")
        return 2
    except Exception as e:
        logger.warning(f"[Rewrite] 清晰度判定失败，按清晰处理: {e}")
        return 2


def _parse_rewrites(text: str, original: str) -> List[str]:
    """ robust 解析 JSON 数组：剥代码围栏、截取首尾方括号、过滤非法项。"""
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        items = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return []
    if not isinstance(items, list):
        return []
    out, seen = [], {original}
    for it in items:
        if isinstance(it, str):
            it = it.strip()
            if it and it not in seen:
                seen.add(it)
                out.append(it)
    return out[:REWRITE_MAX_VARIANTS]


def _rewrite(query: str) -> List[str]:
    """略模糊：多表达改写。失败返回空列表（只用原查询）。"""
    try:
        resp = _get_llm().invoke([
            ("system", _REWRITE_SYSTEM),
            ("user", query),
        ])
        return _parse_rewrites(resp.content, query)
    except Exception as e:
        logger.warning(f"[Rewrite] 改写失败，退回原查询: {e}")
        return []


def _intent_options(query: str) -> List[str]:
    """很模糊：恰好两条不同意图候选。失败返回空列表（降级为略模糊处理）。"""
    try:
        resp = _get_llm().invoke([
            ("system", _INTENT_SYSTEM),
            ("user", query),
        ])
        return _parse_rewrites(resp.content, query)[:2]
    except Exception as e:
        logger.warning(f"[Rewrite] 意图候选生成失败，降级为改写: {e}")
        return []


@lru_cache(maxsize=256)
def _analyze_cached(query: str) -> Tuple[int, Tuple[str, ...], Tuple[str, ...]]:
    """返回 (清晰度档位, 检索查询元组, 意图候选元组)。lru_cache 缓存避免重复调 LLM。"""
    level = _clarity_level(query)
    if level == 2:
        logger.info(f"[Rewrite] 判定=清晰，直接检索: {query[:40]!r}")
        return 2, (query,), ()
    if level == 0:
        options = _intent_options(query)
        if len(options) >= 2:
            logger.info(f"[Rewrite] 判定=很模糊，两条意图候选: {options}")
            return 0, (query, *options), tuple(options)
        level = 1  # 拿不到两条候选时降级为略模糊
    variants = _rewrite(query)
    logger.info(f"[Rewrite] 判定=略模糊，原查询+{len(variants)}条改写: {[query] + variants}")
    return 1, (query, *variants), ()


def analyze_query(query: str) -> dict:
    """三档分析入口：{level: 2|1|0, queries: [...], options: [...]}。

    queries 永远含原查询；options 仅在很模糊（level=0）时为两条意图候选。
    与 expand_query 共享同一份缓存，同一条问题不会重复调 LLM。
    """
    q = (query or "").strip()
    if not REWRITE_ENABLED or not q:
        return {"level": 2, "queries": [query], "options": []}
    level, queries, options = _analyze_cached(q)
    return {"level": level, "queries": list(queries), "options": list(options)}


def expand_query(query: str) -> List[str]:
    """返回检索用查询列表（原查询永远保留）。工具检索侧接口，与 analyze_query 共享缓存。"""
    return analyze_query(query)["queries"]


def rrf_merge(weighted_lists: List[Tuple[float, List[Tuple[str, float]]]],
              rrf_k: int = 60) -> List[Tuple[str, float, float]]:
    """RRF（排名倒数融合）：只看排名不看原始分数，规避距离/相似度口径问题。

    weighted_lists: [(权重, [(内容, 相似度), ...]), ...]
    返回 [(内容, 最高相似度, RRF分)]，按 RRF 分降序（平分按相似度）。
    """
    fused = {}
    for weight, items in weighted_lists:
        for rank, (content, sim) in enumerate(items, start=1):
            entry = fused.setdefault(content, [0.0, sim])
            entry[0] += weight / (rrf_k + rank)
            entry[1] = max(entry[1], sim)
    ranked = sorted(fused.items(), key=lambda x: (x[1][0], x[1][1]), reverse=True)
    return [(c, v[1], v[0]) for c, v in ranked]
