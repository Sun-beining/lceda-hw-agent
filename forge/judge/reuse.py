# -*- coding: utf-8 -*-
"""forge.judge.reuse —— C5：开工前查"有没有可复用的东西"

用户点名的检查项：「是否重复造轮子（开工前须先检查是否存在可复用的方案）」

为什么必须放在**开工前**、而且必须由**检查模型**做：
  · 执行模型天然倾向"我现在就写"——它的目标是完成手头任务，不是省未来的力；
  · 事后再查复用，代码已经写完了，人只会说"下次注意"；
  · 只有把它做成**闸门**（没有复用结论就不许开工），才拦得住。

四路查（对应文档 C5）：
  ① 本项目工具   forge/tools 里的 REGISTRY
  ② 本项目计算器 forge/calc
  ③ 本项目知识库 forge/kb
  ④ 外部与旧资产 forge/reuse_index.json

结论只有三种：
  reuse  直接用（effort=0）
  adapt  改一改用（effort 1~2）
  build  新建 —— **必须写理由**，否则闸门判不过
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

_INDEX = Path(__file__).resolve().parents[1] / "reuse_index.json"


def _tokens(text: str) -> List[str]:
    out: List[str] = []
    for chunk in re.findall(r"[\u4e00-\u9fff]+|[A-Za-z0-9_.+\-]+", text or ""):
        if re.match(r"[\u4e00-\u9fff]", chunk):
            out += [chunk] + ([chunk[i:i + 2] for i in range(len(chunk) - 1)] if len(chunk) > 1 else [])
        else:
            out.append(chunk.lower())
    return out


def load_index() -> List[Dict]:
    return json.loads(_INDEX.read_text(encoding="utf-8"))["items"]


@dataclass
class Decision:
    task: str
    candidates: List[Dict] = field(default_factory=list)
    verdict: str = "build"          # reuse | adapt | build
    reason: str = ""                # build 时必须写
    ok: bool = False

    def as_dict(self) -> Dict:
        return {"task": self.task, "verdict": self.verdict, "ok": self.ok,
                "reason": self.reason,
                "candidates": [{"id": c["id"], "name": c["name"], "effort": c["effort"],
                                "entry": c["entry"], "note": c.get("note", ""),
                                "_score": c.get("_score")} for c in self.candidates]}


def plan(task: str, top_k: int = 4) -> Decision:
    """开工前先跑这个：给候选 + 结论。verdict 由候选质量决定，不由执行模型自说自话。"""
    qt = set(_tokens(task))
    scored = []
    for it in load_index():
        hay = " ".join([it["name"], " ".join(it.get("covers", [])), it.get("note", "")])
        ht = set(_tokens(hay))
        s = len(qt & ht) * 1.0 + len(qt & set(_tokens(it["name"]))) * 2.0
        if s > 0:
            scored.append((s, it))
    scored.sort(key=lambda x: (-x[0], x[1]["effort"]))
    cands = [dict(it, _score=round(s, 2)) for s, it in scored[:top_k]]

    d = Decision(task=task, candidates=cands)
    if not cands:
        d.verdict, d.ok = "build", False          # 没候选也要写理由
        return d
    best = cands[0]
    if best["effort"] == 0:
        d.verdict, d.ok = "reuse", True
    elif best["effort"] <= 2:
        d.verdict, d.ok = "adapt", True
    else:
        d.verdict, d.ok = "build", False
    return d


def confirm(d: Decision, reason: str = "") -> Decision:
    """执行模型对结论的确认。选 build 必须给理由，否则 ok 仍为 False。"""
    d.reason = (reason or "").strip()
    if d.verdict == "build":
        d.ok = len(d.reason) >= 10      # 理由太短等于没写
    else:
        d.ok = True
    return d


def gate_check(d: Decision) -> Dict:
    """给 gates.py 用的结果：该红则红。"""
    if d.verdict == "build" and not d.ok:
        return {"passed": False, "detail": {"verdict": d.verdict, "reason": d.reason or "(空)"},
                "hint": "选 build 必须写清'为什么上面三路都不行'（≥10 字），否则不许开工"}
    return {"passed": d.ok, "detail": {"verdict": d.verdict,
                                       "top": d.candidates[0]["id"] if d.candidates else None}}
