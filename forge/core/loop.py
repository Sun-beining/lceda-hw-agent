# -*- coding: utf-8 -*-
"""forge.core.loop —— 任务循环（骨架）

和"脚本流水线"的区别只有一句：**每做完一件事，先问一句"这算过吗"，过了才继续。**

    plan ──► act ──► verify ──┬─ 过 ──► 记账 → 下一步
                              └─ 不过 ─► 分类
                                   ├─ 可局部修 → 处方 → 重试（同一步最多 2 次）
                                   ├─ 需回退   → 回滚到检查点 → 换方案
                                   └─ 不可解   → 停下，输出"缺什么"，**不猜**

预算（步数/时间/调用次数）在这里统一管：超了就降级（少做几件事），不是崩。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from ..judge.gates import GATES, Gate, GateResult


@dataclass
class Budget:
    max_steps: int = 40
    max_seconds: int = 600
    max_retries_per_step: int = 2
    steps_used: int = 0
    seconds_used: float = 0.0

    def can_step(self) -> bool:
        return self.steps_used < self.max_steps

    def spend(self, sec: float = 0.0) -> None:
        self.steps_used += 1
        self.seconds_used += sec


@dataclass
class Step:
    """一步 = 一个动作 + 它必须过的 gate。"""
    name: str
    act: Callable[[Dict[str, Any]], Any]
    gates: List[str] = field(default_factory=list)
    rollback: Optional[Callable[[Dict[str, Any]], None]] = None


@dataclass
class Trace:
    """可回放的执行记录（评审要看"怎么走到这一步的"）。"""
    events: List[Dict[str, Any]] = field(default_factory=list)

    def add(self, **kw) -> None:
        self.events.append(kw)


class Loop:
    def __init__(self, ctx: Dict[str, Any], budget: Optional[Budget] = None):
        self.ctx = ctx
        self.budget = budget or Budget()
        self.trace = Trace()
        self.checkpoints: List[Dict[str, Any]] = []
        self.gate_index: Dict[str, Gate] = {g.id: g for g in GATES}

    # ── 检查点 / 回滚 ────────────────────────────────────────────
    def checkpoint(self) -> None:
        import copy
        self.checkpoints.append(copy.deepcopy(self.ctx))

    def rollback(self) -> bool:
        if not self.checkpoints:
            return False
        self.ctx.clear()
        self.ctx.update(self.checkpoints.pop())
        return True

    # ── 单步 ────────────────────────────────────────────────────
    def run_step(self, step: Step) -> Dict[str, Any]:
        attempt = 0
        while attempt <= self.budget.max_retries_per_step:
            self.budget.spend()
            self.checkpoint()
            try:
                out = step.act(self.ctx)
            except Exception as e:                                # noqa: BLE001
                out = {"error": str(e)[:300]}

            results = [self.gate_index[g].run(self.ctx) for g in step.gates
                       if g in self.gate_index]
            failed = [r for r in results if not r.passed]
            self.trace.add(step=step.name, attempt=attempt,
                           gates={g: r.passed for g, r in zip(step.gates, results)},
                           failed=[r.hint for r in failed])

            if not failed:
                return {"ok": True, "out": out, "attempt": attempt}

            # 失败分类
            hint = failed[0].hint or ""
            if attempt < self.budget.max_retries_per_step and "回退" not in hint:
                attempt += 1
                continue
            if step.rollback:
                step.rollback(self.ctx)
            return {"ok": False, "failed": [r.detail for r in failed], "hint": hint,
                    "attempt": attempt}
        return {"ok": False, "failed": "retries exhausted"}

    # ── 主循环 ──────────────────────────────────────────────────
    def run(self, steps: List[Step]) -> Dict[str, Any]:
        report = []
        for st in steps:
            if not self.budget.can_step():
                report.append({"step": st.name, "ok": False, "reason": "budget exhausted"})
                break
            r = self.run_step(st)
            report.append({"step": st.name, **r})
            if not r["ok"]:
                # fail-closed：一步不过就停，不带着问题往下走
                break
        return {"ok": all(x.get("ok") for x in report), "steps": report,
                "budget": {"steps": self.budget.steps_used,
                           "seconds": round(self.budget.seconds_used, 1)},
                "trace": self.trace.events}
