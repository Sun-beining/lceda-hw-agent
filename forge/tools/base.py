# -*- coding: utf-8 -*-
"""forge.tools.base —— 工具契约（骨架的地基之一）

设计取舍（为什么不是一个巨大的 script）：
  · 每个工具都是**纯函数 + schema + 自检**，这样 agent 才能"选工具"而不是"背流程"；
  · 每个结果都带 **evidence**（输入溯源），因为"说不清输入"的结论一律不可信；
  · 非幂等的工具必须登记 rollback，否则 agent 一次手滑就毁工程。

三条硬规矩（来自旧框架的教训，不是拍脑袋）：
  1. 没有 selftest 的工具不许接进 agent —— 验证器会撒谎，工具也一样；
  2. 同一个动作必须幂等或可回滚；
  3. ToolResult.evidence 为空的结论，judge 层有权直接判不通过。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass
class ToolResult:
    """一次工具调用的结果。ok=False 时必须给 error，且 error.code 要机器可判。"""
    ok: bool
    data: Optional[Dict[str, Any]] = None
    error: Optional[Dict[str, str]] = None          # {code, message, cause?}
    evidence: List[str] = field(default_factory=list)  # [src] path size mtime sha
    elapsed_ms: int = 0

    def brief(self) -> str:
        if self.ok:
            return "ok(%d keys, %d evidence)" % (len(self.data or {}), len(self.evidence))
        return "ERR %s: %s" % ((self.error or {}).get("code"), (self.error or {}).get("message"))


@dataclass
class ToolSpec:
    """工具的元信息。agent 只能看见 name/desc/schema，看不见实现。"""
    name: str
    desc: str
    schema: Dict[str, Any]
    run: Callable[..., ToolResult]
    selftest: Optional[Callable[[], bool]] = None
    idempotent: bool = True
    rollback: Optional[Callable[..., ToolResult]] = None
    gate: Optional[str] = None      # 该工具的产出由哪条 gate 验收

    def call(self, **kwargs) -> ToolResult:
        t0 = time.time()
        missing = [k for k in (self.schema.get("required") or []) if k not in kwargs]
        if missing:
            return ToolResult(ok=False,
                              error={"code": "MISSING_ARGS", "message": "缺少参数: %s" % ",".join(missing)},
                              elapsed_ms=int((time.time() - t0) * 1000))
        try:
            res = self.run(**kwargs)
        except Exception as e:                                    # noqa: BLE001
            return ToolResult(ok=False,
                              error={"code": "TOOL_EXCEPTION", "message": str(e)[:300]},
                              elapsed_ms=int((time.time() - t0) * 1000))
        res.elapsed_ms = int((time.time() - t0) * 1000)
        return res


REGISTRY: Dict[str, ToolSpec] = {}


def tool(name: str, desc: str, schema: Dict[str, Any],
         selftest: Optional[Callable[[], bool]] = None,
         idempotent: bool = True,
         rollback: Optional[Callable[..., ToolResult]] = None,
         gate: Optional[str] = None):
    """注册装饰器：把函数变成 ToolSpec 并登记到 REGISTRY。"""
    def deco(fn: Callable[..., ToolResult]) -> Callable[..., ToolResult]:
        REGISTRY[name] = ToolSpec(name=name, desc=desc, schema=schema, run=fn,
                                  selftest=selftest, idempotent=idempotent,
                                  rollback=rollback, gate=gate)
        return fn
    return deco


def audit() -> Dict[str, List[str]]:
    """上线前体检：谁没自检、谁不可回滚、谁的产出没有 gate 验收。"""
    no_selftest = [s.name for s in REGISTRY.values() if s.selftest is None]
    no_rollback = [s.name for s in REGISTRY.values()
                   if not s.idempotent and s.rollback is None]
    no_gate = [s.name for s in REGISTRY.values() if not s.gate]
    return {"no_selftest": no_selftest, "no_rollback": no_rollback, "no_gate": no_gate}
