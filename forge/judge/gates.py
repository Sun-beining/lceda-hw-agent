# -*- coding: utf-8 -*-
"""forge.judge.gates —— 判据契约（骨架的地基之二）

三关（沿用旧框架，不是新发明）：
  structure  东西齐不齐、连不连得上
  function   算出来的数对不对
  compliance 能不能造

每条 gate 必须能"该红则红"：counter_example 是**故意造错的输入**，
用来证明这条判据不是永远返回 True 的摆设。没有反例的判据 = 没判据。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass
class GateResult:
    passed: bool
    detail: Dict[str, Any] = field(default_factory=dict)
    counter_example: Optional[str] = None   # 这条判据"应该红"的反例说明
    hint: Optional[str] = None              # 给 agent 的处方（不是给人看的）


@dataclass
class Gate:
    id: str
    stage: str          # s1..s6
    kind: str           # structure | function | compliance
    title: str
    check: Callable[[Dict[str, Any]], GateResult]
    severity: str = "block"     # block | warn
    needs: List[str] = field(default_factory=list)   # 依赖的上下文字段

    def run(self, ctx: Dict[str, Any]) -> GateResult:
        missing = [k for k in self.needs if k not in ctx]
        if missing:
            # ★ fail-closed：算不出来就是不过，不是"跳过"
            return GateResult(passed=False,
                              detail={"missing": missing},
                              hint="缺少上下文：%s；先补齐再判" % ",".join(missing))
        return self.check(ctx)


GATES: List[Gate] = []


def gate(id: str, stage: str, kind: str, title: str,
         needs: Optional[List[str]] = None, severity: str = "block"):
    def deco(fn: Callable[[Dict[str, Any]], GateResult]) -> Callable:
        GATES.append(Gate(id=id, stage=stage, kind=kind, title=title, check=fn,
                          severity=severity, needs=needs or []))
        return fn
    return deco


# ─────────────────────────── 示例判据（骨架自带 2 条） ───────────────────────────

@gate("G-S3-01", "s3", "structure", "组件画布包围盒不得重叠",
      needs=["overlaps", "checked_count"])
def _no_overlap(ctx):
    """来自官方 checkComponentOverlaps 的结果，这里只做判定不重算。"""
    n_overlap = len(ctx["overlaps"])
    detail = {"checked": ctx["checked_count"], "overlaps": ctx["overlaps"][:5],
              "n_overlap": n_overlap}
    return GateResult(passed=n_overlap == 0, detail=detail,
                      counter_example="两个 0603 放在同一坐标 → overlaps≥1",
                      hint="用 layout 规划器重排，或调 autoLayout(uuids=[...]) 局部紧凑")


@gate("G-S3-02", "s3", "structure", "每条网络至少两个引脚，且标号数与引脚数一致",
      needs=["net_expect", "net_actual"])
def _nets_consistent(ctx):
    exp, act = ctx["net_expect"], ctx["net_actual"]
    bad = {k: (exp[k], act.get(k, 0)) for k in exp if act.get(k, 0) != exp[k]}
    return GateResult(passed=not bad, detail={"expect": exp, "actual": act, "mismatch": bad},
                      counter_example="漏放一个 GND 标号 → 该网标号数 -1",
                      hint="核对 NET 标号是否被别的导线合并；只保留一种机制")


@gate("G-S3-03", "s3", "compliance", "ERC 无违规",
      needs=["erc"])
def _erc_clean(ctx):
    errs = ctx["erc"]
    return GateResult(passed=len(errs) == 0,
                      detail={"n": len(errs), "sample": errs[:5]},
                      counter_example="留一个浮空引脚不标 NC → CHECKFLOATPIN",
                      hint="浮空脚：要么标 NC，要么接 GND（屏蔽/固定脚必须接地）")

@gate("G-S0-01", "s0", "process", "开工前必须查过复用（不重复造轮子）",
      needs=["reuse"])
def _reuse_checked(ctx):
    """C5：没有复用结论，不许开工；选 build 必须写理由。

    为什么放在 s0（第 0 阶段）而不是事后：事后查复用，代码已经写完了，
    人只会说「下次注意」。只有开工前拦，才叫流程。
    """
    r = ctx["reuse"]
    cands = r.get("candidates") or []
    top = cands[0]["id"] if cands else None
    passed = bool(r.get("ok"))
    return GateResult(
        passed=passed,
        detail={"verdict": r.get("verdict"), "top_candidate": top,
                "reason": r.get("reason") or "", "n_candidates": len(cands)},
        counter_example="要算微带阻抗却新建一个计算器 → verdict=build 且无理由 → 红",
        hint="先跑 `python -m forge reuse \"<要做的事>\"`；若确需新建，写清为什么三路都不行")
