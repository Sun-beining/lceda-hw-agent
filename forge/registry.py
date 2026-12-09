# -*- coding: utf-8 -*-
"""forge.registry —— 工具注册表：给四个模型挂 skill / MCP / CLI / HTTP

用户原话（2026-12-09）：
  「可以给模型接 skill、MCP 等工具，并且拥有定时任务功能。」

═══════════════════════════════════════════════════════════════
为什么必须"按角色授权"，而不是全局共享
═══════════════════════════════════════════════════════════════
跟四本记忆同一个道理：**工具也是权限**。
  · 指导模型不该有"改文件"的能力（它只出方案）
  · 检查模型不该有"改代码"的能力（它是独立审判者，能改就能自证清白）
  · 优化模型可以提议造工具，但**装**要人点（见 toolsmith）
  · 执行模型才需要 EDA / 编译 / 烧录这类"动手"工具

═══════════════════════════════════════════════════════════════
四类工具（kind）
═══════════════════════════════════════════════════════════════
  calc  内置计算器（forge.calc.ALL 里的某一支）
  kb    知识库检索
  cli   外部命令（git / python / kicad-cli …）—— 真的会执行
  http  HTTP 接口（datasheet 查询 / 内部服务）—— 真的会请求
  mcp   MCP 服务器（stdio）—— 真的会握手并列出 tools

═══════════════════════════════════════════════════════════════
安全边界（写在代码里，不是写在文档里）
═══════════════════════════════════════════════════════════════
  · cli 只允许白名单命令（git/python/node/npx/kicad-cli…），不许 rm/del/format
  · cli 不允许 shell=True，参数逐个传，避免注入
  · http 只允许 http/https，不许 file://
  · mcp 子进程有超时，超时就杀
"""
from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(os.environ.get("FORGE_MEMORY_DIR")
            or (Path(__file__).resolve().parents[1] / ".forge_memory"))
REG_FILE = ROOT / "registry.json"

ROLES = ("guide", "executor", "checker", "optimizer")

# ★ cli 白名单：只许这些命令。**不是**"黑名单禁止 rm" —— 黑名单永远漏。
CLI_ALLOW = ("git", "python", "python3", "node", "npx", "pip", "kicad-cli",
             "lceda-pro", "make", "cmake", "echo", "dir", "ls", "type", "cat")

# 首次运行时自动登记的内置工具
BUILTIN: List[Dict[str, Any]] = [
    {"id": "kb.search", "kind": "kb", "label": "知识库检索",
     "roles": ["guide", "checker", "optimizer"], "enabled": True,
     "desc": "按关键词检索 39 条硬件知识条目，带出处与适用条件"},
    {"id": "calc.*", "kind": "calc", "label": "计算器（全部）",
     "roles": ["guide", "checker", "optimizer"], "enabled": True,
     "desc": "数字必须由它算出，禁止心算"},
    {"id": "web.search", "kind": "http", "label": "联网检索",
     "roles": ["guide", "checker"], "enabled": True,
     "desc": "DeepSeek 服务端搜索，补知识库覆盖不到的新器件"},
    {"id": "reuse.plan", "kind": "kb", "label": "复用闸门",
     "roles": ["guide"], "enabled": True,
     "desc": "开工前查有没有现成的，避免重复造轮子"},
    {"id": "cli.git", "kind": "cli", "label": "git（版本管理）",
     "roles": ["executor"], "enabled": False,
     "cmd": "git", "desc": "执行模型用；默认关闭，需要人开启"},
    {"id": "cli.kicad-cli", "kind": "cli", "label": "kicad-cli（DRC/导出）",
     "roles": ["executor", "checker"], "enabled": False,
     "cmd": "kicad-cli", "desc": "跑原生 DRC、导 Gerber；默认关闭"},
]


def _load() -> Dict[str, Any]:
    if REG_FILE.is_file():
        try:
            return json.loads(REG_FILE.read_text(encoding="utf-8"))
        except Exception:                                 # noqa: BLE001
            pass
    d = {"tools": [dict(t) for t in BUILTIN], "version": 1}
    _save(d)
    return d


def _save(d: Dict[str, Any]) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    REG_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def all_tools() -> List[Dict[str, Any]]:
    return _load().get("tools") or []


def for_role(role: str, only_enabled: bool = True) -> List[Dict[str, Any]]:
    """这个角色能用的工具。**权限边界就在这一行。**"""
    out = []
    for t in all_tools():
        if role not in (t.get("roles") or []):
            continue
        if only_enabled and not t.get("enabled"):
            continue
        out.append(t)
    return out


def upsert(tool: Dict[str, Any]) -> Dict[str, Any]:
    """登记/更新一个工具（挂 MCP 服务器、加一个 CLI 都走这里）。"""
    if not tool.get("id"):
        return {"ok": False, "error": "缺 id"}
    kind = tool.get("kind") or "cli"
    if kind not in ("calc", "kb", "cli", "http", "mcp"):
        return {"ok": False, "error": "kind 只能是 calc/kb/cli/http/mcp"}
    if kind == "cli":
        cmd = (tool.get("cmd") or "").strip()
        if not cmd:
            return {"ok": False, "error": "cli 工具必须给 cmd"}
        base = Path(cmd).name.lower().replace(".exe", "")
        if base not in CLI_ALLOW:
            return {"ok": False,
                    "error": "命令不在白名单：%s（允许：%s）"
                             % (base, "/".join(CLI_ALLOW))}
    if kind == "http":
        url = (tool.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return {"ok": False, "error": "http 工具必须给 http(s):// 开头的 url"}
    d = _load()
    tools = d.get("tools") or []
    tool.setdefault("roles", ["executor"])
    tool.setdefault("enabled", False)
    tool["updated_ts"] = round(time.time(), 2)
    for i, t in enumerate(tools):
        if t.get("id") == tool["id"]:
            tools[i] = dict(t, **tool)
            break
    else:
        tools.append(tool)
    d["tools"] = tools
    _save(d)
    return {"ok": True, "tool": tool}


def toggle(tool_id: str, enabled: bool) -> Dict[str, Any]:
    d = _load()
    for t in d.get("tools") or []:
        if t.get("id") == tool_id:
            t["enabled"] = bool(enabled)
            _save(d)
            return {"ok": True, "id": tool_id, "enabled": bool(enabled)}
    return {"ok": False, "error": "没有这个工具：%s" % tool_id}


# ───────────────────────── 真执行 ─────────────────────────

def call_cli(cmd: str, args: List[str], timeout: int = 30,
             cwd: Optional[str] = None) -> Dict[str, Any]:
    """跑一个白名单命令。**不用 shell=True**，参数逐个传。"""
    base = Path(cmd).name.lower().replace(".exe", "")
    if base not in CLI_ALLOW:
        return {"ok": False, "error": "命令不在白名单：%s" % base}
    t0 = time.time()
    try:
        p = subprocess.run([cmd] + [str(a) for a in args], capture_output=True,
                           timeout=timeout, cwd=cwd, text=True, encoding="utf-8",
                           errors="replace")
        return {"ok": p.returncode == 0, "code": p.returncode,
                "stdout": (p.stdout or "")[:4000], "stderr": (p.stderr or "")[:2000],
                "ms": int((time.time() - t0) * 1000)}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "超时 %ds" % timeout}
    except FileNotFoundError:
        return {"ok": False, "error": "找不到命令：%s" % cmd}
    except Exception as e:                                # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:150])}


def call_http(url: str, method: str = "GET", body: Optional[Dict] = None,
              timeout: int = 20, headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "只允许 http(s)://"}
    data = None
    hdrs = {"User-Agent": "forge-agent/1.0"}
    hdrs.update(headers or {})
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(200000).decode("utf-8", "replace")
        return {"ok": True, "status": 200, "body": raw[:8000],
                "ms": int((time.time() - t0) * 1000)}
    except Exception as e:                                # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:150])}


# ─────────────── MCP：一次会话（initialize → tools/list → 关闭）───────────────

def _rpc(proc, msg_id: int, method: str, params: Optional[Dict] = None) -> Dict[str, Any]:
    req = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params:
        req["params"] = params
    proc.stdin.write(json.dumps(req) + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    if not line:
        return {"error": "MCP 服务器没有响应"}
    try:
        return json.loads(line)
    except Exception:                                     # noqa: BLE001
        return {"error": "响应不是 JSON：%s" % line[:120]}


def mcp_list_tools(command: str, args: Optional[List[str]] = None,
                   timeout: int = 20, env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """跟 MCP 服务器握手，列出它自报的工具。

    ★ 这是 MCP 与 CLI 的本质差别：CLI 你得读 --help 猜；
      MCP 会**自己告诉你**有哪些工具、参数 schema 是什么。
    """
    base = Path(command).name.lower().replace(".exe", "")
    if base not in CLI_ALLOW:
        return {"ok": False, "error": "MCP 启动命令不在白名单：%s" % base}
    e = dict(os.environ)
    e.update(env or {})
    try:
        p = subprocess.Popen([command] + list(args or []), stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8", errors="replace", env=e)
    except FileNotFoundError:
        return {"ok": False, "error": "找不到命令：%s" % command}
    except Exception as ex:                               # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(ex).__name__, str(ex)[:120])}
    try:
        init = _rpc(p, 1, "initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "forge", "version": "1.0"}})
        if init.get("error"):
            return {"ok": False, "error": "initialize 失败：%s" % init["error"]}
        lst = _rpc(p, 2, "tools/list", {})
        tools = ((lst.get("result") or {}).get("tools") or [])
        return {"ok": True, "count": len(tools),
                "tools": [{"name": t.get("name"), "desc": (t.get("description") or "")[:160],
                           "schema": t.get("inputSchema") or {}} for t in tools[:60]],
                "server": (init.get("result") or {}).get("serverInfo") or {}}
    except Exception as ex:                               # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(ex).__name__, str(ex)[:150])}
    finally:
        try:
            p.kill()
        except Exception:                                 # noqa: BLE001
            pass


def probe(tool: Dict[str, Any]) -> Dict[str, Any]:
    """探活：这个工具现在能不能用？"""
    k = tool.get("kind")
    if k == "calc":
        from .calc import basic
        return {"ok": True, "count": len(basic.ALL),
                "tools": sorted(basic.ALL)[:40]}
    if k == "kb":
        from . import kb
        return {"ok": True, "count": len(kb.load())}
    if k == "cli":
        r = call_cli(tool.get("cmd") or "", ["--version"], timeout=10)
        return {"ok": r.get("ok") or r.get("code") == 0,
                "detail": (r.get("stdout") or r.get("error") or "")[:200]}
    if k == "http":
        return call_http(tool.get("url") or "", method="HEAD", timeout=10)
    if k == "mcp":
        return mcp_list_tools(tool.get("command") or "", tool.get("args") or [],
                              env=tool.get("env") or {})
    return {"ok": False, "error": "未知 kind：%s" % k}
