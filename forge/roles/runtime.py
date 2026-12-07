# -*- coding: utf-8 -*-
"""forge.roles.runtime —— 把四个角色接线跑起来

现在四个角色的 `think()` 还是**确定性规则**（不是大模型）：
  · 这样做的原因：先把"职责/权限/流程/产物"跑通，再接模型换脑子。
  · 接模型时只改每个角色里标了 `# ← MM 接点` 的那几行，其它都不动。

一次完整闭环：
    guide.task() ──TASK──► executor.act() ──ARTIFACTS──► checker.review()
                                  ▲                          │
                                  └── REWORK（带处方）◄──────┘
                                                             │ PASS
    optimizer.observe(全过程) ──LESSON/TOOL_PROPOSAL──► 下一轮
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .. import kb
from ..calc import basic as calc
from ..judge import cite, reuse
from ..judge.gates import GATES
from . import ROLES, allowed
from .bus import Bus, Message, State, TaskState


# ───────────────────────────── 角色实现 ─────────────────────────────

class Guide:
    id = "guide"

    def __init__(self, bus: Bus):
        self.bus = bus

    def task(self, req: str, slots: Optional[Dict] = None) -> Dict:
        """需求 → TaskSpec。用的是「复用检查 + 知识库检索 + 计算器可用性」，不靠模型凭印象。"""
        slots = slots or {}
        # ① 先查复用（C5 闸门）
        d = reuse.plan(req)
        # ② 检索知识（只取标题与 id，正文留给执行/检查按需取）
        hits = kb.search(req, 3)
        # ③ 组装 TaskSpec
        spec = {
            "goal": req,
            "specs": [{"key": k, "value": v} for k, v in slots.items()],
            "unknowns": [] if slots else [{"key": "layers", "impact": "能否控阻抗"},
                                          {"key": "current", "impact": "线宽/方案"}],
            "accept_criteria": ["组件重叠 0", "每条网标号数=引脚数", "ERC 0"],
            "risks": [],
            "reuse": d.as_dict(),
            "kb_hits": [{"id": h["id"], "title": h["title"]} for h in hits],
            "budget": {"rework": 2},
        }
        # ④ 冲突检查（C8 的最小版：层数与高速信号）
        if str(slots.get("layers", "")).startswith("2") and "90" in str(slots.get("hs", "")) + req:
            spec["risks"].append("2 层做 90Ω 差分不可行：无完整参考面，建议 4 层")
        # ← MM 接点：把 req/slots 交给指导模型生成上面这些字段
        self.bus.send(Message("TASK", self.id, spec))
        return spec

    def escalate(self, reason: str, options: List[str]) -> Dict:
        self.bus.send(Message("ESCALATE", self.id, {"reason": reason, "options": options}))
        return {"reason": reason, "options": options}


class Executor:
    id = "executor"

    def __init__(self, bus: Bus):
        self.bus = bus

    def act(self, spec: Dict, defect: bool = True) -> Dict:
        """执行：产出可核验的状态 + trace。defect=True 模拟一次真实故障（用于演示打回）。"""
        ctx: Dict[str, Any] = {"checked_count": 14,
                               "overlaps": [{"a": "U1", "b": "U2", "w": 36, "h": 51}] if defect else [],
                               "net_expect": {"GND": 19, "VBUS": 7, "TIMING": 4},
                               "net_actual": {"GND": 18, "VBUS": 7, "TIMING": 4} if defect else
                                             {"GND": 19, "VBUS": 7, "TIMING": 4},
                               "erc": [{"rule": "CHECKFLOATPIN", "pin": "U2.7"}] if defect else []}
        # 计算器可用性自证（说明"我会用工具"，不是"我记得公式"）
        z = calc.microstrip_z0(0.30, 0.20)
        trace = [{"step": "layout.audit", "tool": "check_component_overlaps",
                  "evidence": ["[src] case1/project/sch/Schematic1_1/p1.esch2 486862 B"]},
                 {"step": "net.audit", "tool": "verify_nets",
                  "evidence": ["[src] p1.esch2 WIRE=47 LINE=47"]},
                 {"step": "erc", "tool": "sch_Drc.check",
                  "evidence": ["[src] session=... 4.1.126"]},
                 {"step": "calc.z0", "tool": "microstrip_z0",
                  "result": {"value": z["value"], "unit": z["unit"]},
                  "evidence": ["[calc] %s" % z["formula"]]}]
        art = {"task_goal": spec["goal"], "ctx": ctx, "trace": trace,
               "self_report": "做了布局审计/网络审计/ERC/阻抗试算；不确定项见 spec.unknowns"}
        # ← MM 接点：把 spec 交给执行模型，由它决定调哪些工具
        self.bus.send(Message("ARTIFACTS", self.id, art))
        return art

    def fix(self, prescriptions: List[str], art: Dict) -> Dict:
        """按处方重做：这里模拟"把缺陷去掉"。真实场景是重跑工具。"""
        ctx = dict(art["ctx"])
        ctx["overlaps"] = []
        ctx["net_actual"] = dict(ctx["net_expect"])
        ctx["erc"] = []
        new = dict(art, ctx=ctx, round=art.get("round", 1) + 1,
                   self_report="按处方修好：重叠已消除、GND 补 1 个标号、浮空脚标 NC")
        self.bus.send(Message("ARTIFACTS", self.id, new))
        return new


class Checker:
    id = "checker"

    def __init__(self, bus: Bus):
        self.bus = bus

    def review(self, art: Dict, task_id: str, rnd: int = 1) -> Dict:
        """独立判据：跑 gates + 引用检查 + 复用结论。给结论和处方，不代写代码。"""
        ctx = art["ctx"]
        results = []
        for g in GATES:
            if g.stage == "s3" or g.id == "G-S0-01":
                if g.needs and not all(k in ctx or k == "reuse" for k in g.needs):
                    if g.id != "G-S0-01":
                        continue
                c = dict(ctx)
                if g.id == "G-S0-01":
                    c["reuse"] = {"ok": True, "verdict": "reuse", "candidates": [{"id": "R-CALC-Z0"}]}
                r = g.run(c)
                results.append({"id": g.id, "pass": r.passed, "detail": r.detail,
                                "hint": r.hint})

        failed = [r for r in results if not r["pass"]]
        verdict = "PASS" if not failed else "REWORK"
        report = {
            "task_id": task_id, "round": rnd, "gates": results, "verdict": verdict,
            "prescriptions": [r["hint"] for r in failed if r.get("hint")],
            "report_human": {
                "headline": "%d 条判据，%d 条不过" % (len(results), len(failed)),
                "what_i_checked": [r["id"] for r in results],
                "what_i_did_not_check": ["热设计", "EMC 实测", "成本"],
                "risk": "低" if not failed else "中",
            },
        }
        # ← MM 接点：把 art 交给检查模型，由它决定"哪些判据适用/怎么解释"
        self.bus.send(Message("VERDICT", self.id, report))
        return report

    def watch(self, states: List[Dict], task_id: str = "W") -> List[Dict]:
        """持续监控：对一串状态依次跑判据，只报"状态变化"（告警收敛，不刷屏）。"""
        out, prev = [], None
        for i, ctx in enumerate(states):
            fails = []
            for g in GATES:
                if g.stage != "s3" or not g.needs:
                    continue
                if not all(k in ctx for k in g.needs):
                    continue
                r = g.run(ctx)
                if not r.passed:
                    fails.append({"gate": g.id, "hint": r.hint})
            sig = tuple(sorted(f["gate"] for f in fails))
            if sig != prev:
                out.append({"tick": i, "state": "OK" if not fails else "ALERT", "fails": fails})
                prev = sig
        return out


class Optimizer:
    id = "optimizer"

    def __init__(self, bus: Bus):
        self.bus = bus

    def observe(self, task_id: str, history: List[Dict]) -> Dict:
        """把这一轮的成功/失败变成资产：经验条目 + （必要时）工具提案。"""
        lessons, proposals = [], []
        for h in history:
            if h["verdict"] != "PASS":
                for p in h.get("prescriptions", []):
                    lessons.append({
                        "symptom": p, "cause": "执行阶段未预检（缺开工前闸门）",
                        "fix": "把该检查前移成 gate，或加进执行前自检",
                        "rule_added": "见 gates.py / reuse.py",
                    })
        if lessons:
            proposals.append({
                "name": "preflight_check", "kind": "tool",
                "rationale": "同类问题出现 ≥1 次，前置成一次批量自检比事后修便宜",
                "selftest": "注入重叠/漏标号/空 ERC 三例，应全部报红",
            })
        out = {"task_id": task_id, "lessons": lessons, "tool_proposals": proposals}
        for l in lessons:
            self.bus.send(Message("LESSON", self.id, l))
        for p in proposals:
            self.bus.send(Message("TOOL_PROPOSAL", self.id, p))
        # 注意：这里只"提案"，上线要过检查模型的元检查（见 doc 第 6 节）
        return out


# ───────────────────────────── 编排 ─────────────────────────────

@dataclass
class RunResult:
    task_id: str
    spec: Dict
    rounds: List[Dict] = field(default_factory=list)
    final: str = ""
    lessons: List[Dict] = field(default_factory=list)
    state_path: List[str] = field(default_factory=list)
    bus_trace: List[Dict] = field(default_factory=list)


def run(req: str, slots: Optional[Dict] = None, defect: bool = True,
        task_id: str = "T-001") -> RunResult:
    bus = Bus()
    guide, ex, ck, opt = Guide(bus), Executor(bus), Checker(bus), Optimizer(bus)
    ts = TaskState(task_id)

    spec = guide.task(req, slots)
    ts.to(State.READY); ts.to(State.RUNNING)

    art = ex.act(spec, defect=defect)
    ts.to(State.REVIEW)
    v1 = ck.review(art, task_id, rnd=1)

    rounds = [v1]
    if v1["verdict"] != "PASS":
        ts.to(State.REWORK); ts.to(State.RUNNING)
        art = ex.fix(v1["prescriptions"], art)
        ts.to(State.REVIEW)
        v2 = ck.review(art, task_id, rnd=2)
        rounds.append(v2)

    final = rounds[-1]["verdict"]
    ts.to(State.DONE if final == "PASS" else State.ESCALATED)

    lessons = opt.observe(task_id, rounds)

    return RunResult(task_id=task_id, spec=spec, rounds=rounds, final=final,
                     lessons=lessons["lessons"],
                     state_path=[s.value for s in ts.history],
                     bus_trace=bus.trace())
