# -*- coding: utf-8 -*-
"""forge.roles —— 四模型的"角色卡"与能力边界

为什么先做角色卡，而不是先接大模型：
  接上模型很容易，**难的是它不知道自己该干什么、能用什么、不许干什么**。
  角色卡就是把这三件事写成**代码里的约束**（不是提示词里的建议）：
    · may       它被允许调用的工具/库
    · must_not  它绝对不能做的事（越权由总线拒绝，不靠自觉）
    · outputs   它必须交出的产物

  接模型时，只把 `think()` 换掉就行；权限、流程、校验都不动。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List


@dataclass
class Role:
    id: str
    name: str
    duty: str                                  # 一句话职责
    may: List[str] = field(default_factory=list)        # 允许的能力（工具名/库名/动作名）
    must_not: List[str] = field(default_factory=list)   # 明确禁止
    knowledge: List[str] = field(default_factory=list)  # 该角色应熟悉的库/域
    outputs: List[str] = field(default_factory=list)    # 必须交的产物
    refuse_when: List[str] = field(default_factory=list)  # 该拒绝的情形

    def card(self) -> str:
        lines = ["─" * 66, "%s（%s）" % (self.name, self.id), "%s" % self.duty, ""]
        lines.append("  可用：" + "、".join(self.may))
        lines.append("  禁止：" + "、".join(self.must_not))
        if self.knowledge:
            lines.append("  熟悉：" + "、".join(self.knowledge))
        lines.append("  交付：" + "、".join(self.outputs))
        if self.refuse_when:
            lines.append("  拒绝：" + "；".join(self.refuse_when))
        return "\n".join(lines)


ROLES: Dict[str, Role] = {}


def _add(r: Role) -> None:
    ROLES[r.id] = r


_add(Role(
    id="guide",
    name="指导模型",
    duty="把用户的话变成可执行的 TaskSpec：拆需求、定验收、标风险，做不了要说做不了。",
    may=["kb.search", "kb.get", "calc.*", "reuse.plan", "ask_user"],
    must_not=["tools.eda.*", "tools.fab.*", "gates.run", "kb.write", "project.write", "gate.relax"],
    knowledge=["知识库 kb（含经验库）", "计算器 calc（7 支）", "复用索引 reuse_index"],
    outputs=["TaskSpec(specs/unknowns/accept_criteria/risks/budget)"],
    refuse_when=["需求自相矛盾（如 2 层 + 90Ω 差分）",
                 "关键参数缺失且用户拒绝回答 → 只能给方向，不许给数字",
                 "超出物理/工艺上限（如 1A 走 0.1mm 内层）"],
))

_add(Role(
    id="executor",
    name="执行模型",
    duty="按 TaskSpec 动手：调工具、改工程、产出可核验的产物；不判断对错，只交证据。",
    may=["tools.eda.*", "tools.fab.*", "calc.*", "kb.get", "reuse.plan"],
    must_not=["gates.run", "kb.write", "verdict.write", "gate.relax"],
    knowledge=["嘉立创 CLI（lceda-pro）", ".eprj3 文件夹格式", "计算器", "工具契约 ToolSpec"],
    outputs=["Artifacts(路径+哈希)", "Trace(每步 tool/args/evidence)", "self_report"],
    refuse_when=["要求它自己宣布'通过'（那是检查模型的活）",
                 "要求它改判据或跳过 gate"],
))

_add(Role(
    id="checker",
    name="检查模型",
    duty="持续监控 + 独立判据：产物够不够格、行为合不合规、有没有重复造轮子；有权打回并要求重做。",
    may=["gates.run", "cite.check", "reuse.gate_check", "calc.*", "kb.get",
         "sim.run", "watch.start"],
    must_not=["project.write", "task.write", "gate.relax", "fix.code"],
    knowledge=["判据表 gates（三关）", "引用闸门 cite", "仿真工具（ngspice 等）",
               "双真值：官方结果 vs 自算结果"],
    outputs=["Verdict(PASS|REWORK|ESCALATE)", "审查报告(含 what_i_did_not_check)",
             "处方 prescriptions（只给方向，不代写代码）"],
    refuse_when=["被要求放松判据让它变绿",
                 "被要求替执行模型改代码（会失去独立性）"],
))

_add(Role(
    id="optimizer",
    name="优化模型",
    duty="把每一次成功与失败变成资产：造/改工具、沉淀经验、收紧判据；有权改 agent 自身代码，但改完要过元检查。",
    may=["kb.write", "tool.propose", "tool.register", "gate.tighten", "patch.propose",
         "reuse.plan", "calc.*"],
    must_not=["gate.relax", "verdict.write", "bypass.checker", "project.write"],
    knowledge=["工具契约 ToolSpec", "经验库 K-LESSON-*", "判据单调性规则", "本项目代码结构"],
    outputs=["ToolProposal(spec/selftest/rationale)", "Lesson(symptom/cause/fix)",
             "patch 提案（只许改 forge/ 下，且必须过 meta_check）"],
    refuse_when=["为了通过检查而放宽判据（只能收紧）",
                 "上线没有 selftest 的工具",
                 "绕开检查直接改产物"],
))


# ── 能力矩阵：谁能碰什么（总线按这个拒绝越权） ────────────────────

def allowed(role_id: str, capability: str) -> bool:
    """capability 形如 'calc.trace_width_ipc2221' / 'tools.eda.place' / 'gates.run'。

    支持前缀通配：may 里写 'calc.*' 可匹配 'calc.xxx'。
    """
    r = ROLES.get(role_id)
    if not r:
        return False
    for grant in r.may:
        if grant.endswith(".*"):
            if capability.startswith(grant[:-1]):
                return True
        elif capability == grant:
            return True
    return False


def denied(role_id: str, capability: str) -> bool:
    r = ROLES.get(role_id)
    if not r:
        return True
    for ban in r.must_not:
        if ban.endswith(".*"):
            if capability.startswith(ban[:-1]):
                return True
        elif capability == ban:
            return True
    return False


def matrix() -> List[Dict]:
    """给文档/界面用的能力矩阵。"""
    caps = ["kb.search", "kb.write", "calc.*", "reuse.plan", "tools.eda.*",
            "gates.run", "cite.check", "watch.start", "tool.propose", "gate.tighten", "gate.relax"]
    return [{"role": r.name,
             "caps": {c: ("✔" if allowed(r.id, c) else ("✘" if denied(r.id, c) else "·")) for c in caps}}
            for r in ROLES.values()]
