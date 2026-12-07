# -*- coding: utf-8 -*-
"""forge.roles.bus —— 消息总线 + 状态机 + 越权拦截

三件事，缺一不可：
  1. **消息有类型**：TASK / ARTIFACTS / VERDICT / ESCALATE / LESSON / TOOL_PROPOSAL / PATCH
  2. **谁能发什么**是固定的（不是靠模型自觉）
  3. **越权即报错**：执行模型想调 gates.run 会当场被拒，而不是"提示一下"

这一层是四模型能协同的前提：没有它，四个模型只是四个各说各话的 chatbot。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from . import allowed, denied


class State(str, Enum):
    DRAFT = "DRAFT"
    READY = "READY"
    RUNNING = "RUNNING"
    REVIEW = "REVIEW"
    REWORK = "REWORK"
    DONE = "DONE"
    ESCALATED = "ESCALATED"


# 每个角色"有权发出"的消息类型
EMIT: Dict[str, set] = {
    "guide":     {"TASK", "ESCALATE"},
    "executor":  {"ARTIFACTS"},
    "checker":   {"VERDICT", "ESCALATE"},
    "optimizer": {"LESSON", "TOOL_PROPOSAL", "PATCH"},
}

# 每条消息的默认收件人
TO: Dict[str, str] = {
    "TASK": "executor",
    "ARTIFACTS": "checker",
    "VERDICT": "executor",
    "ESCALATE": "guide",
    "LESSON": "kb",
    "TOOL_PROPOSAL": "checker",   # 工具上线要过元检查
    "PATCH": "checker",
}


class PermissionDenied(RuntimeError):
    pass


@dataclass
class Message:
    kind: str
    sender: str
    payload: Dict[str, Any]
    to: str = ""
    ts: float = field(default_factory=time.time)

    def __post_init__(self):
        if not self.to:
            self.to = TO.get(self.kind, "")


class Bus:
    def __init__(self):
        self.log: List[Message] = []

    # ── 发送（含越权检查）──────────────────────────────────────
    def send(self, msg: Message) -> Message:
        if msg.kind not in EMIT.get(msg.sender, set()):
            raise PermissionDenied("%s 无权发出 %s（只许发 %s）"
                                   % (msg.sender, msg.kind, sorted(EMIT.get(msg.sender, []))))
        self.log.append(msg)
        return msg

    # ── 能力调用（含越权检查）──────────────────────────────────
    def call(self, role: str, capability: str, fn: Callable[[], Any]) -> Any:
        if denied(role, capability):
            raise PermissionDenied("%s 被明确禁止调用 %s" % (role, capability))
        if not allowed(role, capability):
            raise PermissionDenied("%s 没有 %s 的权限（不在 may 列表里）" % (role, capability))
        return fn()

    # ── 便于测试与展示 ────────────────────────────────────────
    def trace(self) -> List[Dict]:
        return [{"t": round(m.ts % 10000, 2), "from": m.sender, "to": m.to,
                 "kind": m.kind} for m in self.log]

    def of(self, kind: str) -> List[Message]:
        return [m for m in self.log if m.kind == kind]


class TaskState:
    """一个任务的状态机。只允许合法转移，非法转移直接报错。"""

    _OK = {
        State.DRAFT: {State.READY, State.ESCALATED},
        State.READY: {State.RUNNING},
        State.RUNNING: {State.REVIEW, State.ESCALATED},
        State.REVIEW: {State.DONE, State.REWORK, State.ESCALATED},
        State.REWORK: {State.RUNNING, State.ESCALATED},
        State.DONE: set(),
        State.ESCALATED: {State.DONE},
    }

    def __init__(self, task_id: str):
        self.task_id = task_id
        self.state = State.DRAFT
        self.history: List[State] = [State.DRAFT]

    def to(self, nxt: State) -> State:
        if nxt not in self._OK[self.state]:
            raise RuntimeError("非法状态转移 %s → %s" % (self.state.value, nxt.value))
        self.state = nxt
        self.history.append(nxt)
        return nxt
