# -*- coding: utf-8 -*-
"""forge.kb —— 知识库（检索 + 引用）

为什么不是"让模型自己记"：
  模型的参数记忆是概率压缩，细节会漂（数字、条件、例外）。
  这里把知识做成**带出处的条目**：每条都有 claim / when / why / evidence / counter_example。
  模型只允许"引用条目 + 用计算器算数"，不允许自己编数字。

检索策略（无第三方依赖）：
  · 中文按 2-gram 切，英文/型号按词切
  · 打分 = 标题命中×3 + claim/why 命中×1 + tags 命中×2
  · 返回前 k 条，并附带各自的 evidence —— 让答案可下钻
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Optional

_DATA = Path(__file__).with_name("entries.json")
_CACHE: Optional[List[Dict]] = None


def load() -> List[Dict]:
    global _CACHE
    if _CACHE is None:
        _CACHE = json.loads(_DATA.read_text(encoding="utf-8"))
    return _CACHE


def get(entry_id: str) -> Optional[Dict]:
    for e in load():
        if e["id"] == entry_id:
            return e
    return None


def _tokens(text: str) -> List[str]:
    """粗分词：连续的汉字每 2 字一片；字母数字按词。够用且零依赖。"""
    out: List[str] = []
    for chunk in re.findall(r"[\u4e00-\u9fff]+|[A-Za-z0-9_.+\-]+", text or ""):
        if re.match(r"[\u4e00-\u9fff]", chunk):
            if len(chunk) == 1:
                out.append(chunk)
            else:
                out += [chunk[i:i + 2] for i in range(len(chunk) - 1)]
        else:
            out.append(chunk.lower())
    return out


def search(query: str, top_k: int = 5) -> List[Dict]:
    qt = set(_tokens(query))
    if not qt:
        return []
    scored = []
    for e in load():
        title = set(_tokens(e["title"]))
        body = set(_tokens(e["claim"] + " " + e["why"] + " " + e["when"]))
        tags = set(t.lower() for t in e.get("tags", []))
        s = 0.0
        s += 3.0 * len(qt & title)
        s += 1.0 * len(qt & body)
        s += 2.0 * len(qt & tags)
        if s > 0:
            scored.append((s, e))
    scored.sort(key=lambda x: -x[0])
    return [dict(e, _score=round(s, 2)) for s, e in scored[:top_k]]


def stats() -> Dict[str, int]:
    by: Dict[str, int] = {}
    for e in load():
        by[e["domain"]] = by.get(e["domain"], 0) + 1
    return by


def cite_line(e: Dict) -> str:
    ev = e.get("evidence") or {}
    return "[%s] %s —— %s（%s, %s）" % (
        e["id"], e["title"], ev.get("source", "?"), ev.get("locator", ""), ev.get("confidence", "?"))
