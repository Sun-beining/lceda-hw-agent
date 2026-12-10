# -*- coding: utf-8 -*-
"""forge.memory —— 四个模型各一个记忆库（带上下文思考）

用户要求（2026-12-07）：
  「对 agent 必须的记忆功能还得补上，要给四个模型建立四个记忆库，带着上下文思考的功能」

为什么要**分开**四本，而不是共用一本：
  · 指导记住的是"用户要什么、确认过什么、拒绝过什么"
  · 执行记住的是"哪些工具在什么情况下失败/慢"
  · 检查记住的是"哪些判据常红、哪些处方真的有效"
  · 优化记住的是"哪些经验已固化、哪些工具提案被否"
  混在一起会让每个角色读到自己不该管的噪声 —— 记忆也要讲权限。

存储形态：`.forge_memory/<role>.jsonl`（一行一条，追加写，方便 trace 与复盘）
用户偏好：`.forge_memory/user.json`（跨角色共享，因为"用户喜欢什么"对四个角色都成立）

写入时机：一次任务结束后由角色自己 append（谁的经历谁记）。
读取时机：每次调用模型前，`context(role)` 拼进 prompt —— 这就是"带上下文思考"。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import os

from ..paths import MEM_ROOT
ROOT = MEM_ROOT
ROLES = ("guide", "executor", "checker", "optimizer")

# ★ 2026-12-10：四本记忆按 workspace 隔离。
#   默认（未设置）= 旧的全局路径，保证老数据与回归测试不受影响。
_WS = threading.local()


def set_workspace(wid: str) -> None:
    """把当前线程切到某个 workspace —— 之后的 append/context 都读写它那四本记忆。"""
    _WS.wid = str(wid or "")


def cur_workspace() -> str:
    return getattr(_WS, "wid", "") or ""


def _path(role: str) -> Path:
    if role not in ROLES:
        raise ValueError("未知角色：%s（可选 %s）" % (role, "/".join(ROLES)))
    wid = cur_workspace()
    if wid:
        # 延迟导入避免循环：session 只依赖 paths，不依赖 memory
        from ..session import mem_path
        return mem_path(wid, role)
    ROOT.mkdir(parents=True, exist_ok=True)
    return ROOT / ("%s.jsonl" % role)


# ───────────────────────────── 写 ─────────────────────────────

def append(role: str, kind: str, key: str, value: str,
           tags: Optional[List[str]] = None, task_id: str = "") -> Dict[str, Any]:
    """追加一条记忆。kind 建议：requirement / decision / failure / lesson / preference / result"""
    item = {"ts": round(time.time(), 2), "role": role, "kind": kind,
            "key": key, "value": str(value)[:1200], "tags": tags or [], "task_id": task_id}
    with _path(role).open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")
    return item


def user_set(k: str, v: str) -> Dict[str, str]:
    ROOT.mkdir(parents=True, exist_ok=True)
    p = ROOT / "user.json"
    d = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    d[k] = v
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return d


def user_all() -> Dict[str, str]:
    p = ROOT / "user.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


# ───────────────────────────── 读 ─────────────────────────────

def load(role: str) -> List[Dict[str, Any]]:
    p = _path(role)
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:                                     # noqa: BLE001
            continue
    return out


def recent(role: str, limit: int = 8) -> List[Dict[str, Any]]:
    return load(role)[-limit:]


def search(role: str, q: str, limit: int = 5) -> List[Dict[str, Any]]:
    """朴素相关：关键词命中 + 近因加权。够用，且结果可解释（没有黑箱向量）。"""
    if not q.strip():
        return []
    toks = [t for t in q.replace("，", " ").replace("。", " ").split() if t]
    items = load(role)
    scored = []
    for i, it in enumerate(items):
        hay = (it.get("key", "") + " " + it.get("value", "") + " " + " ".join(it.get("tags", [])))
        hit = sum(1 for t in toks if t and t in hay)
        if hit:
            scored.append((hit + i / max(len(items), 1) * 0.5, it))
    scored.sort(key=lambda x: -x[0])
    return [it for _, it in scored[:limit]]


def context(role: str, query: str = "", limit: int = 6, max_chars: int = 1500) -> str:
    """拼成可直接塞进 prompt 的"记忆片段"。空记忆时返回空串，不占 token。"""
    rel = search(role, query, limit=3) if query else []
    rec = recent(role, limit=limit)
    seen, picked = set(), []
    for it in rel + rec:
        k = (it.get("kind"), it.get("key"), it.get("value")[:40])
        if k in seen:
            continue
        seen.add(k)
        picked.append(it)
    if not picked:
        return ""
    lines = []
    for it in picked[:limit]:
        lines.append("- [%s] %s：%s" % (it.get("kind"), it.get("key"), it.get("value")[:200]))
    txt = "\n".join(lines)
    if len(txt) > max_chars:
        txt = txt[:max_chars] + "…"
    head = "你记得（本角色历史，可能过时，冲突时以用户当前说法为准）："
    pref = user_all()
    if pref:
        head += "\n用户偏好：" + "；".join("%s=%s" % (k, v) for k, v in pref.items())
    return head + "\n" + txt


def stats() -> Dict[str, int]:
    return {r: len(load(r)) for r in ROLES}
