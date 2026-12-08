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
from typing import Dict, List, Optional

from .. import kb

# ★ 2026-12-08 踩坑：原来写 [a-z0-9_]+，匹配不到大写字母，
#   于是 solar_daily_mAh / charge_mAh / battery_capacity_mAh 这些**真被模型调用了**的
#   计算器全部漏判 —— 文档里留着没执行的 [CALC:xxx(...)]，看起来像"模型在瞎编"，
#   实际是正则吃了它。**验证器 bug 伪装成被测缺陷**，第 30+ 次。
TAG_RE = re.compile(r"\[(K-[A-Z]+-\d{3}|CALC:[A-Za-z0-9_]+|EXT:[^\]\n]{1,80})\]")
# 带参数的计算器调用：[CALC:name(I=1.0, dT=10)]
CALC_CALL_RE = re.compile(r"\[CALC:([A-Za-z0-9_]+)\(([^)\n]*)\)\]")
# 算式行：含 = 或 ≈ 且右侧有数字（"150mA × 25s = 3750 mA·s"）
ARITH_RE = re.compile(r"(?:=|≈)\s*[-+]?[\d.]")
OP_RE = re.compile(r"[×÷*/+]")

# 允许不带引用的句式（流程性/口语性，不含技术断言）
ALLOW_PREFIX = ("好的", "收到", "我理解", "接下来", "先确认", "请确认", "明白了")


@dataclass
class CiteResult:
    ok: bool
    tags: List[str] = field(default_factory=list)
    external: List[str] = field(default_factory=list)   # [EXT:...] 外部/通用知识来源
    unknown: List[str] = field(default_factory=list)
    unsourced_lines: List[str] = field(default_factory=list)
    ratio: float = 0.0          # 有来源的断言行 / 技术断言行（算式行另算）
    # ★ 2026-12-08 新增分账：算式行不该要"文献出处"，它该由**计算器**背书。
    #   混在一起算会得出"引用率 0.07"这种既冤枉又没指导意义的数。
    calc_lines: List[str] = field(default_factory=list)      # 算式行总数
    mental_math: List[str] = field(default_factory=list)     # 心算：有算式没 [CALC:] 标签
    calc_ratio: float = 1.0     # 走计算器的算式行 / 算式行
    # ★ 挂了计算器名头但后端根本没执行过的 —— 比"心算"更危险，因为它看起来合规
    unexecuted: List[str] = field(default_factory=list)

    def detail(self) -> Dict:
        return {"ok": self.ok, "tags": self.tags, "unknown": self.unknown,
                "external": self.external,
                "unsourced": self.unsourced_lines[:5], "ratio": round(self.ratio, 2),
                "calc_lines": len(self.calc_lines), "calc_ratio": round(self.calc_ratio, 2),
                # 心算判据：算式行里有多少没走计算器。与"缺文献"是两回事，分开报。
                "calc_ok": self.calc_ratio >= 0.5 and not self.unexecuted,
                "mental_math": self.mental_math[:5],
                "unexecuted": self.unexecuted[:5]}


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


def _is_arith(line: str) -> bool:
    """算式行：既有运算符、又有 `= 数字` —— 这类行该由计算器背书，不是文献。

    ★ 修过一次：原先只看第一个等号**左边**有没有运算符，
      而 `150mA × 25s = 3750 mA·s` 的运算符在左边没错，
      `单次电荷量 = 150mA × 25s = 1.04 mAh` 的运算符却在右边 → 漏判。
      现在两边都看：整行有运算符即可。
    """
    s = line.strip()
    if not ARITH_RE.search(s):
        return False
    return bool(OP_RE.search(s))


def check(text: str, min_ratio: float = 0.9,
          executed: Optional[set] = None) -> CiteResult:
    """检查一段答案的引用完整度。断言行看文献标签，算式行看计算器标签。

    executed: 后端**真正执行过**的计算器名集合。给了它，`[CALC:name]` 才算数 ——
              否则模型只要挂个名字就能骗过闸门（2026-12-08 实测：5 个 CALC 标签、0 次执行）。
    """
    tags = TAG_RE.findall(text or "")
    external = [t for t in tags if t.startswith("EXT:")]
    unknown = []
    unexecuted: List[str] = []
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
            elif executed is not None and name not in executed:
                unexecuted.append(name)

    lines = [l for l in (text or "").splitlines() if _is_technical(l)]
    # 口径：一条「结论」带标签后，紧跟的「为什么 / 常见错 / 缩进续行」是它的解释，
    # 继承该结论的来源 —— 它们是同一条断言，不是新断言。
    # （这是**口径修正**，不是放松阈值：独立的、无来源的断言仍然会被抓出来）
    unsourced, last_tagged = [], False
    calc_lines: List[str] = []
    mental: List[str] = []
    for l in lines:
        s = l.strip()
        cont = (s.startswith("为什么") or s.startswith("- 为什么") or s.startswith("常见错")
                or s.startswith("- 常见错") or s.startswith("依据") or l.startswith("  "))
        has_tag = bool(TAG_RE.search(l))
        if _is_arith(l):
            # ★ 算式行单独归类：不参与"文献引用率"，只看有没有真的调计算器
            calc_lines.append(l)
            if not has_tag:
                mental.append(l)
            last_tagged = last_tagged or has_tag
            continue
        if has_tag:
            last_tagged = True
            continue
        if cont and last_tagged:
            continue
        unsourced.append(l)
        if not cont:
            last_tagged = False
    ratio = 1.0 if not lines else max(0.0, (len(lines) - len(unsourced) - len(calc_lines))) / max(
        1, len(lines) - len(calc_lines))
    calc_ratio = 1.0 if not calc_lines else (len(calc_lines) - len(mental)) / len(calc_lines)

    ok = (not unknown) and (not unexecuted) and ratio >= min_ratio
    return CiteResult(ok=ok, tags=sorted(set(tags)), external=sorted(set(external)), unknown=unknown,
                      unsourced_lines=unsourced, ratio=ratio,
                      calc_lines=calc_lines, mental_math=mental, calc_ratio=calc_ratio,
                      unexecuted=sorted(set(unexecuted)))
