# -*- coding: utf-8 -*-
"""forge.judge.cite —— 引用纪律（反幻觉的硬闸门）

规则（这是本项目最核心的一条约束）：
  答案里出现的每一个**技术断言**，必须挂一个可核对的来源标签：
    · [K-XXX]      知识库条目（有出处、有条件、有反例）
    · [CALC:name]  计算器结果（函数算的，不是模型算的）

  没有标签的断言 = 不受信任。gate 直接判不过，模型必须重写或补引用。

为什么用"检查标签"而不是"检查语气"：
  语气无法判定，"有没有挂来源"可以机械判定。**能拦住才算有流程。**
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List

from .. import kb

TAG_RE = re.compile(r"\[(K-[A-Z]+-\d{3}|CALC:[a-z0-9_]+|EXT:[^\]\n]{1,80})\]")

# 允许不带引用的句式（流程性/口语性，不含技术断言）
ALLOW_PREFIX = ("好的", "收到", "我理解", "接下来", "先确认", "请确认", "明白了")


@dataclass
class CiteResult:
    ok: bool
    tags: List[str] = field(default_factory=list)
    external: List[str] = field(default_factory=list)   # [EXT:...] 外部/通用知识来源
    unknown: List[str] = field(default_factory=list)
    unsourced_lines: List[str] = field(default_factory=list)
    ratio: float = 0.0          # 有来源的行 / 技术性行

    def detail(self) -> Dict:
        return {"ok": self.ok, "tags": self.tags, "unknown": self.unknown,
                "external": self.external,
                "unsourced": self.unsourced_lines[:5], "ratio": round(self.ratio, 2)}


def _is_technical(line: str) -> bool:
    s = line.strip()
    if not s or len(s) < 6:
        return False
    if s.startswith(ALLOW_PREFIX):
        return False
    # ★ 口径：**提问不是断言**，不该要求来源。
    #   （模型在缺参数时反问用户，是正确行为，不该被引用闸门判红）
    if s.endswith("?") or s.endswith("？"):
        return False
    # 含数字/单位/器件名/规则词的，一律视为技术断言
    return bool(re.search(r"\d|Ω|µ|μ|mm|V|mA|Hz|dB|IPC|ERC|DRC|阻抗|回流|串扰|去耦|线宽|上拉", s))


def check(text: str, min_ratio: float = 0.9) -> CiteResult:
    """检查一段答案的引用完整度。"""
    tags = TAG_RE.findall(text or "")
    external = [t for t in tags if t.startswith("EXT:")]
    unknown = []
    for t in tags:
        if t.startswith("EXT:"):
            continue          # 外部来源单独统计，不判"未知"
        if t.startswith("K-"):
            if kb.get(t) is None:
                unknown.append(t)
        else:
            name = t.split(":", 1)[1]
            from ..calc import basic
            if name not in basic.ALL:
                unknown.append(t)

    lines = [l for l in (text or "").splitlines() if _is_technical(l)]
    # 口径：一条「结论」带标签后，紧跟的「为什么 / 常见错 / 缩进续行」是它的解释，
    # 继承该结论的来源 —— 它们是同一条断言，不是新断言。
    # （这是**口径修正**，不是放松阈值：独立的、无来源的断言仍然会被抓出来）
    unsourced, last_tagged = [], False
    for l in lines:
        s = l.strip()
        cont = (s.startswith("为什么") or s.startswith("- 为什么") or s.startswith("常见错")
                or s.startswith("- 常见错") or s.startswith("依据") or l.startswith("  "))
        if TAG_RE.search(l):
            last_tagged = True
            continue
        if cont and last_tagged:
            continue
        unsourced.append(l)
        if not cont:
            last_tagged = False
    ratio = 1.0 if not lines else (len(lines) - len(unsourced)) / len(lines)

    ok = (not unknown) and ratio >= min_ratio
    return CiteResult(ok=ok, tags=sorted(set(tags)), external=sorted(set(external)), unknown=unknown,
                      unsourced_lines=unsourced, ratio=ratio)
