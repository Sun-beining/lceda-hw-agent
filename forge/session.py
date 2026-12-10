# -*- coding: utf-8 -*-
"""forge.session —— 按工作空间隔离的会话日志（借鉴 DSH）

用户要求（2026-12-10）：
  「上下文其实就是用户跟 agent 对话的聊天记录……
    根据不同的工作空间，模型们有不同的记忆和上下文」

DSH 官方依据（`D:/Tools/_refs/dsh_docs/docs__persistence-catalog.md`）：
  :125  一条 SessionEvent = immutable entry（seq / time / type / data）
  :100  surface 只有 system|developer|user|assistant|tool 五类
  :113  surfaceOp = append 或 replace(startSeq,endSeq)
  :145  不认识的事件若没标 ignorable ⇒ **拒绝重建**，不许静默丢弃
  :368  compaction/start → summary → prune → end，摘要记 shadowedSeqs + model + usage

═══════════════════════════════════════════════════════════════
我们和 DSH 的差别（诚实）
═══════════════════════════════════════════════════════════════
DSH 是单模型会话；我们是**四个模型共享一个会话日志，各投影自己的视图**。
checker/optimizer 额外看 `model/step`（旁听），这层是 DSH 没有的。

★ 事件日志不可变：只 append，不重写历史。
  压缩用 replace 事件遮蔽旧 surface 节点，旧事件仍在盘上。
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .paths import MEM_ROOT

INDEX = MEM_ROOT / "workspace_index.json"
WS_ROOT = MEM_ROOT / "workspaces"
ROLES = ("guide", "executor", "checker", "optimizer")

SURFACE_TYPES = ("system/message", "developer/message", "user/message",
                 "assistant/message", "tool/result")
LOG_ONLY_TYPES = ("model/step", "verdict", "consult", "tool_call",
                  "compaction/start", "compaction/summary",
                  "compaction/prune", "compaction/end")

# 每个角色看哪些 assistant 的话。checker/optimizer 看全量（旁听职责）。
ROLE_VIEWS: Dict[str, Optional[List[str]]] = {
    "guide": ["guide"],                 # 只看自己的历史回答 + 用户对话
    "executor": ["guide"],              # 执行只认指导给的规格
    "checker": None,                    # None = 看全部
    "optimizer": None,
}


def normalize_path(path: str) -> str:
    """路径归一化：同一目录的不同写法必须得到同一个 workspace。"""
    p = str(path or "").strip().replace("\\", "/")
    p = re.sub(r"/+", "/", p).rstrip("/")   # 合并连续斜杠（Git Bash / UNC 会带来双斜杠）
    return p.lower()


def workspace_id(path: str) -> str:
    """按项目目录生成**稳定** ID —— 不靠随机数，重启后还是同一个 workspace。"""
    norm = normalize_path(path)
    if not norm:
        return "default"
    return "ws-" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


def _load_index() -> Dict[str, Any]:
    if not INDEX.is_file():
        return {"unit": {"name": "forge-workspace", "version": 1},
                "workspaces": {}}
    try:
        return json.loads(INDEX.read_text(encoding="utf-8"))
    except Exception:                                       # noqa: BLE001
        return {"unit": {"name": "forge-workspace", "version": 1},
                "workspaces": {}}


def _save_index(d: Dict[str, Any]) -> None:
    INDEX.parent.mkdir(parents=True, exist_ok=True)
    INDEX.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def ws_dir(wid: str) -> Path:
    return WS_ROOT / wid


def mem_path(wid: str, role: str) -> Path:
    """四本记忆放在 workspace 目录下 —— 换项目就是换记忆。"""
    if role not in ROLES:
        raise ValueError("未知角色：%s（可选 %s）" % (role, "/".join(ROLES)))
    d = ws_dir(wid) / "memory"
    d.mkdir(parents=True, exist_ok=True)
    return d / ("%s.jsonl" % role)


def ensure_workspace(path: str, title: str = "") -> Dict[str, Any]:
    """登记/复用一个 workspace。path 是**本地项目目录**。"""
    wid = workspace_id(path)
    idx = _load_index()
    ws = idx["workspaces"].get(wid)
    if not ws:
        ws = {"path": str(path), "title": title or Path(path).name or "default",
              "sessionIds": [], "createdAt": round(time.time(), 2),
              "updatedAt": round(time.time(), 2)}
        idx["workspaces"][wid] = ws
        _save_index(idx)
    d = ws_dir(wid)
    (d / "sessions").mkdir(parents=True, exist_ok=True)
    (d / "memory").mkdir(parents=True, exist_ok=True)
    return {"id": wid, **ws, "dir": str(d)}


def list_workspaces() -> List[Dict[str, Any]]:
    idx = _load_index()
    return [{"id": k, **v} for k, v in idx["workspaces"].items()]


def workspace_of_session(session_id: str) -> str:
    """反查 session 属于哪个 workspace。"""
    for wid, ws in _load_index()["workspaces"].items():
        if session_id in (ws.get("sessionIds") or []):
            return wid
    return ""


def session_path(session_id: str, wid: str = "") -> Path:
    wid = wid or workspace_of_session(session_id)
    if not wid:
        # 兼容早期任务：落在 default 下，别丢数据
        wid = "ws-default"
    d = ws_dir(wid) / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d / ("%s.jsonl" % session_id)


def new_session(path: str, title: str = "", session_id: str = "") -> Dict[str, Any]:
    """建一个会话。传入 session_id 可与现有 task_id 对齐。"""
    ws = ensure_workspace(path, title)
    sid = session_id or ("session-" + uuid.uuid4().hex[:12])
    p = session_path(sid, ws["id"])
    if not p.is_file():
        p.write_text("", encoding="utf-8")
    idx = _load_index()
    entry = idx["workspaces"].setdefault(ws["id"], {})
    ids = entry.setdefault("sessionIds", [])
    if sid not in ids:
        ids.insert(0, sid)
        entry["updatedAt"] = round(time.time(), 2)
        _save_index(idx)
    return {"workspace": ws["id"], "session": sid, "path": str(p)}


def list_sessions(wid: str) -> List[str]:
    ws = _load_index()["workspaces"].get(wid) or {}
    return list(ws.get("sessionIds") or [])


def append_event(session_id: str, kind: str, data: Dict[str, Any],
                 role: str = "", surface: bool = False,
                 surface_op: Any = "append", source_seqs: Optional[List[int]] = None,
                 ignorable: bool = False, wid: str = "") -> Dict[str, Any]:
    """追加一条**不可变**事件。seq 在会话内单调递增。"""
    events = load_events(session_id, wid=wid)
    seq = (events[-1]["seq"] + 1) if events else 1
    item: Dict[str, Any] = {
        "seq": seq, "ts": round(time.time(), 3), "type": kind,
        "data": data, "surface": bool(surface),
    }
    if role:
        item["role"] = role
    if surface:
        item["surfaceOp"] = surface_op
        if source_seqs:
            item["sourceEventSeqs"] = list(source_seqs)
    if ignorable:
        item["ignorable"] = True
    p = session_path(session_id, wid=wid)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")
    return item


def load_events(session_id: str, wid: str = "") -> List[Dict[str, Any]]:
    p = session_path(session_id, wid=wid)
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except Exception:                                   # noqa: BLE001
            continue
    return out


def load_events_strict(session_id: str, wid: str = "") -> List[Dict[str, Any]]:
    """严格重建：遇到不认识的必需事件就拒绝，不静默丢弃（DSH :145-153）。"""
    out = []
    for ev in load_events(session_id, wid=wid):
        kind = ev.get("type", "")
        if kind not in SURFACE_TYPES and kind not in LOG_ONLY_TYPES:
            if not ev.get("ignorable"):
                raise ValueError(
                    "RECONSTRUCT_REFUSED: unknown required event type=%s seq=%s"
                    "（重建被拒绝：不认识的必需事件）" % (kind, ev.get("seq")))
        out.append(ev)
    return out


def _message_of(ev: Dict[str, Any]) -> Dict[str, str]:
    d = ev.get("data") or {}
    kind = ev["type"]
    if kind in ("system/message", "developer/message"):
        return {"role": "system", "content": str(d.get("message") or d.get("text") or "")}
    if kind == "user/message":
        return {"role": "user", "content": str(d.get("content") or d.get("text") or "")}
    if kind == "assistant/message":
        msg = str(d.get("content") or d.get("text") or "")
        role = ev.get("role") or ""
        return {"role": "assistant", "content": msg,
                **({"name": role} if role else {})}
    if kind == "tool/result":
        name = str(d.get("name") or "tool")
        val = str(d.get("content") or json.dumps(d, ensure_ascii=False))
        return {"role": "user", "content": "[TOOL %s] %s" % (name, val[:1200])}
    return {"role": "user", "content": ""}


def project_surface(session_id: str, role: str = "", wid: str = "",
                    strict: bool = False) -> List[Dict[str, Any]]:
    """重放事件日志 → 当前 surface 节点列表。

    `replace` 会把 startSeq..endSeq 范围内的旧节点遮蔽掉（旧事件仍在盘上）。
    """
    events = load_events_strict(session_id, wid=wid) if strict else load_events(session_id, wid=wid)
    nodes: List[Dict[str, Any]] = []
    for ev in events:
        if not ev.get("surface"):
            continue
        op = ev.get("surfaceOp") or "append"
        msg = _message_of(ev)
        if isinstance(op, dict) and op.get("op") == "replace":
            start, end = int(op.get("startSeq", 0)), int(op.get("endSeq", 0))
            nodes = [n for n in nodes if not (start <= n["seq"] <= end)]
        nodes.append({"seq": ev["seq"], "type": ev["type"],
                      "role": ev.get("role", ""), "msg": msg})
    # 各自视图：guide/executor 只看指导的话；checker/optimizer 看全部
    allowed = ROLE_VIEWS.get(role, None)
    if allowed is not None:
        nodes = [n for n in nodes
                 if n["type"] != "assistant/message" or n["role"] in allowed]
    return nodes


def rebuild_context(session_id: str, role: str = "", wid: str = "",
                    max_messages: int = 60, strict: bool = False) -> List[Dict[str, str]]:
    """**真正的上下文**：从会话日志重建带历史的 messages[]。"""
    nodes = project_surface(session_id, role=role, wid=wid, strict=strict)
    msgs = [n["msg"] for n in nodes]
    # 旁听：checker/optimizer 把模型内部动作作为 log-only 注入（不进 surface）
    if role in ("checker", "optimizer"):
        steps = [e for e in load_events(session_id, wid=wid)
                 if e.get("type") == "model/step"][-12:]
        if steps:
            lines = ["【旁听 · 其它模型本会话的行动与思考】"]
            for s in steps:
                d = s.get("data") or {}
                lines.append("- %s：%s｜%s" % (
                    s.get("role", "?"), str(d.get("action") or "")[:100],
                    str(d.get("thinking") or "")[:180]))
            msgs.append({"role": "user", "content": "\n".join(lines)})
    if not any(m["role"] == "system" for m in msgs):
        msgs.insert(0, {"role": "system", "content": "你是硬件开发 agent 的一个角色，按职责工作。"})
    return msgs[-max_messages:]


# 上下文窗口三档（对齐主流 agent：按模型档位切换，而不是永远一个口径）
WINDOWS: Dict[str, int] = {"300k": 300_000, "600k": 600_000, "1M": 1_000_000}
DEFAULT_WINDOW = "300k"


def window_tokens(name: str) -> int:
    return WINDOWS.get(str(name), WINDOWS[DEFAULT_WINDOW])


def context_size(session_id: str, role: str = "", wid: str = "",
                 window: str = DEFAULT_WINDOW) -> Dict[str, Any]:
    """上下文占用：人话层显示百分比，证据层给字符数与估算 token。"""
    msgs = rebuild_context(session_id, role=role, wid=wid)
    chars = sum(len(m.get("content", "")) for m in msgs)
    tokens = int(chars / 1.6)              # 中文粗估：1 汉字≈1.6 token
    cap = window_tokens(window)
    return {"messages": len(msgs), "chars": chars,
            "approx_tokens": tokens,
            "window": window, "window_tokens": cap,
            "used_ratio": round(tokens / cap, 4) if cap else 0,
            "note": "粗略估算，非官方 tokenizer；档位仅作预算口径"}


def set_window(wid: str, window: str) -> Dict[str, Any]:
    """把 workspace 的上下文档位写进 workspace_index.json。"""
    if window not in WINDOWS:
        return {"ok": False, "error": "未知档位：%s（可选 %s）"
                % (window, "/".join(WINDOWS))}
    idx = _load_index()
    ws = idx["workspaces"].get(wid)
    if not ws:
        # 用户可能刚建任务还没发过消息 ⇒ workspace 尚未登记。
        # 档位是 workspace 级偏好，先建一个再写，别让 UI 报"未知 workspace"。
        if not wid:
            return {"ok": False, "error": "没有 workspace"}
        ws = {"path": "", "title": wid, "sessionIds": [],
              "createdAt": round(time.time(), 2)}
        idx["workspaces"][wid] = ws
    ws["contextWindow"] = window
    ws["updatedAt"] = round(time.time(), 2)
    _save_index(idx)
    return {"ok": True, "workspace": wid, "window": window,
            "tokens": WINDOWS[window]}


def get_window(wid: str) -> str:
    ws = _load_index()["workspaces"].get(wid) or {}
    return str(ws.get("contextWindow") or DEFAULT_WINDOW)


def shadow_surface(session_id: str, seqs: List[int], reason: str,
                   wid: str = "") -> Dict[str, Any]:
    """撤回若干 surface 节点（信息素 revoke 时同步调用）。

    ★ 不删事件、不重写历史 —— 追加一条带 replace 的 user/message 遮蔽它们。
      这样聊天记录里不会留着"已经被检查模型退回的追问"。
    """
    nodes = project_surface(session_id, wid=wid)
    hit = [n["seq"] for n in nodes if n["seq"] in set(seqs)]
    if not hit:
        return {"ok": False, "error": "没有匹配的 surface 节点"}
    ev = append_event(
        session_id, "user/message",
        {"content": "【已撤回 %d 条旧内容】%s" % (len(hit), reason[:200]),
         "source": "shadow"},
        surface=True,
        surface_op={"op": "replace", "startSeq": min(hit), "endSeq": max(hit)},
        source_seqs=hit, wid=wid)
    return {"ok": True, "shadowed": hit, "replacementSeq": ev["seq"]}


def write_compaction(session_id: str, summary: str, model: str = "",
                     usage: Optional[Dict] = None, wid: str = "",
                     window: str = DEFAULT_WINDOW,
                     keep_recent: int = 4) -> Dict[str, Any]:
    """压缩：日志事件四连 + 一条 replace 的 user/message 遮蔽旧 surface。

    ★ 按档位保留最近 `keep_recent` 条 —— 300k 档压得狠，1M 档可以松一些；
      前台传档位，后端据此决定保留范围。原始事件一条不删。
    """
    nodes = project_surface(session_id, wid=wid)
    if not nodes:
        return {"ok": False, "error": "没有可压缩的 surface"}
    cap = window_tokens(window)
    if cap >= 1_000_000:
        keep_recent = max(keep_recent, 8)
    elif cap >= 600_000:
        keep_recent = max(keep_recent, 6)
    keep = nodes[-max(1, keep_recent):]
    if len(nodes) <= len(keep):
        return {"ok": False, "error": "没有足够的历史可压缩（已有 %d 条）" % len(nodes)}
    cut = len(nodes) - len(keep)
    start, end = nodes[0]["seq"], nodes[cut - 1]["seq"]
    seqs = [n["seq"] for n in nodes[:cut]]
    cid = uuid.uuid4().hex[:12]
    append_event(session_id, "compaction/start", {"compactionId": cid},
                 wid=wid)
    append_event(session_id, "compaction/summary",
                 {"compactionId": cid, "summary": summary[:4000],
                  "shadowedRange": {"start": start, "end": end},
                  "shadowedSeqs": seqs, "shadowedTokenCount":
                      sum(len(n["msg"].get("content", "")) for n in nodes) // 2,
                  "model": model, "usage": usage or {}, "window": window,
                  "keptRecent": [n["seq"] for n in keep]}, wid=wid)
    repl = append_event(
        session_id, "user/message",
        {"content": "【会话摘要 · %s 档压缩自更早的 %d 条对话】\n%s"
                    % (window, len(seqs), summary[:4000]),
         "source": "compaction", "window": window},
        surface=True,
        surface_op={"op": "replace", "startSeq": start, "endSeq": end},
        source_seqs=seqs, wid=wid)
    append_event(session_id, "compaction/end", {"compactionId": cid}, wid=wid)
    return {"ok": True, "compactionId": cid, "replacementSeq": repl["seq"],
            "shadowed": len(seqs)}
