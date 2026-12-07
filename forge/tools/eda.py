# -*- coding: utf-8 -*-
"""forge.tools.eda —— 与嘉立创 EDA 交互的工具（第一批）

原则：**这一层只做"翻译"，不做"判断"**。
  · 判断交给 judge/gates；
  · 这里负责：找到 lceda-pro、拼参数、解析 JSON、把"输入是什么"记进 evidence。

为什么要单独一层：CLI 的输出有三种噪声（NODE_OPTION 警告、证书警告、空行），
每次调用都要过滤；过滤逻辑只写一次，别在每个脚本里复制粘贴。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional

from .base import ToolResult, tool

# lceda-pro 可能的落点：PATH 里的 shim / D 盘安装目录
CANDIDATES = [
    os.environ.get("LCEDA_PRO_EXE", ""),
    shutil.which("lceda-pro") or "",
    r"D:\lceda-pro\lceda-pro.exe",
]
NOISE = ("NODE_OPTION", "Warning: Ignoring")


def _exe() -> Optional[str]:
    for c in CANDIDATES:
        if c and os.path.isfile(c):
            return c
    return None


def _run(args, timeout: int = 120) -> tuple[Optional[dict], str, float]:
    """跑 lceda-pro，返回 (解析后的 JSON, 原始输出, 耗时)。JSON 解析失败时返回 None。"""
    exe = _exe()
    if not exe:
        return None, "lceda-pro 未找到（试过 PATH / D:\\lceda-pro\\lceda-pro.exe）", 0.0
    t0 = time.time()
    try:
        p = subprocess.run([exe] + args, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        raw = p.stdout or ""
    except subprocess.TimeoutExpired:
        return None, "timeout after %ds" % timeout, time.time() - t0
    payload = None
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("{") and not any(n in s for n in NOISE):
            try:
                payload = json.loads(s)
                break
            except Exception:                                     # noqa: BLE001
                continue
    return payload, raw, time.time() - t0


def _evidence(*paths: str) -> list[str]:
    """输入溯源：路径 + 大小 + 时间 + 短哈希（铁律：说不清输入的结论不算数）。"""
    import hashlib
    out = []
    for p in paths:
        if not p:
            continue
        fp = Path(p)
        if not fp.exists():
            out.append("[src] %s **MISSING**" % fp)
            continue
        st = fp.stat()
        h = hashlib.sha256(fp.read_bytes()[:65536]).hexdigest()[:8] if fp.is_file() else "(dir)"
        out.append("[src] %s  %d B  %s  sha=%s"
                   % (fp.resolve(), st.st_size,
                      time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)), h))
    return out


# ─────────────────────────────── 工具 1：环境探针 ───────────────────────────────

def _selftest_probe() -> bool:
    r = probe_env()
    return bool(r.ok and (r.data or {}).get("endpoint"))


@tool("probe_env", "探测嘉立创EDA客户端与 CLI 是否可用（读端点/版本/连接状态）",
      schema={"type": "object", "properties": {}, "required": []},
      selftest=_selftest_probe, idempotent=True, gate="G-ENV-01")
def probe_env() -> ToolResult:
    payload, raw, dt = _run(["doctor"], timeout=60)
    if payload is None:
        return ToolResult(ok=False,
                          error={"code": "NO_PAYLOAD", "message": raw[:200]},
                          evidence=_evidence(_exe() or ""), elapsed_ms=int(dt * 1000))
    v = payload.get("value") or {}
    return ToolResult(ok=bool(payload.get("ok")), data={
        "endpoint": v.get("endpoint"), "connected": v.get("connected"),
        "bridgeVersion": v.get("bridgeVersion"), "versionMatch": v.get("versionMatch"),
        "exe": _exe(),
    }, evidence=_evidence(_exe() or ""), elapsed_ms=int(dt * 1000))


# ─────────────────────────────── 工具 2：读工程 ───────────────────────────────

def _selftest_project_info() -> bool:
    """自检要求：必须有一个已打开的会话；没有就返回 False（而不是假装通过）。"""
    r = project_info()
    return bool(r.ok)


@tool("project_info", "读当前打开工程的树结构（板/原理图/图页），只读",
      schema={"type": "object", "properties": {}, "required": []},
      selftest=_selftest_project_info, idempotent=True, gate="G-S3-00")
def project_info() -> ToolResult:
    sess, raw_s, _ = _run(["session", "list"], timeout=60)
    if not sess or not sess.get("ok"):
        return ToolResult(ok=False, error={"code": "NO_SESSION", "message": raw_s[:160]})
    sessions = sess.get("value") or []
    alive = [s for s in sessions if s.get("status") == "alive" and s.get("path")]
    if not alive:
        return ToolResult(ok=False,
                          error={"code": "NO_PROJECT_SESSION",
                                 "message": "没有带工程路径的存活会话；先 lceda-pro open --path"},
                          evidence=[])
    sid = alive[0]["sessionId"]
    code = "const c = await eda.dmt_Project.getCurrentProjectInfo(); return c ? {name:c.friendlyName, uuid:c.uuid} : null;"
    payload, raw, dt = _run(["invoke", "--session", sid, "--code", code], timeout=120)
    if not payload or not payload.get("ok"):
        return ToolResult(ok=False,
                          error={"code": "INVOKE_FAILED", "message": raw[:200]},
                          elapsed_ms=int(dt * 1000))
    return ToolResult(ok=True, data={"session": sid, "project": payload.get("value")},
                      evidence=_evidence(alive[0].get("path", "")), elapsed_ms=int(dt * 1000))
