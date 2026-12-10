# -*- coding: utf-8 -*-
"""forge.pheromone —— 四模型交接：**信息素，不是报告**

用户原话（2026-12-09）：
  「四个模型之间靠什么交接工作呢？我之前看到一个蚂蚁的工作流程，
    一只蚂蚁干完活后会留下信息素给下一只蚂蚁，两只蚂蚁不需要报告沟通，
    只看留下的信息就知道该怎么做。所以我需要 agent 的内部工作流是这种模式。」

这个类比在生物学里叫 **stigmergy（共识主动性）**：个体不直接通信，
通过改变环境留下痕迹，后来者读环境。蚂蚁、白蚁筑巢都是这个机制。

为什么四模型必须用这个，而不是"互相发消息"：
  · **省 token**：模型间对话要来回好几轮，信息素只写一次、只读一次
  · **不失真**：对话是散文，下游要重新理解；信息素是**结构化字段**，直接可用
  · **可审计**：谁在什么时候留下什么，一条条列得出来
  · **可失效**：这是关键 —— 真信息素会挥发。上游改了，下游的旧信息自动作废，
    不会出现"拿着过期规格干活"

═══════════════════════════════════════════════════════════════
三条铁律（违反就不是信息素，是日志）
═══════════════════════════════════════════════════════════════
1. **只写"下一个角色需要的"，不写"我做了什么"**
   ✗ {"做了什么":"我查了 6 条知识库"}      ← 这是日志，下游不需要
   ✓ {"specs":{"layers":"2层"}, "must_hold":[...]}  ← 这是契约，下游直接用

2. **必须声明依赖**（deps）
   一条 spec 若依赖用户确认的 5 个参数，就要记下它们。参数一变，这条 spec 蒸发。

3. **必须给可信度**（confidence 0~1）
   下游据此决定要不要复核。0.6 以下的结论，检查模型必须重算。

═══════════════════════════════════════════════════════════════
与"记忆"的区别（别做成两套重复的东西）
═══════════════════════════════════════════════════════════════
  记忆 `.forge_memory/<role>.jsonl` —— 角色**自己**的经历，跨任务，用于"带着经验思考"
  信息素 `.forge_memory/pheromone/<task>.jsonl` —— **一次任务内**的交接痕迹，任务结束归档

═══════════════════════════════════════════════════════════════
跨角色对话：只能"申请"，不能直接说
═══════════════════════════════════════════════════════════════
用户要求：「可以提出对话交流或者报告交流的请求给用户，同意后可以沟通。」
所以 `consult()` 只留一条 status=pending 的信息素，**不会**自动唤醒对方。
用户批准（approve）后才转 approved，对方下次开工时读到它才回答。
"""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .paths import MEM_ROOT
ROOT = MEM_ROOT / "pheromone"
# ★ 独立打回日志：人能直接打开查，检查模型也能随时回看（不随任务板删除而消失）
REWORK_LOG = MEM_ROOT / "rework_log.jsonl"

ROLES = ("guide", "executor", "checker", "optimizer")

# ═══════════════════════════════════════════════════════════════
# 交接契约：谁需要什么、谁必须留下什么
#   这是整套机制的核心 —— 不写契约，信息素就退化成"随便记点啥"。
# ═══════════════════════════════════════════════════════════════
CONTRACTS: Dict[str, Dict[str, List[str]]] = {
    "guide": {
        # 指导模型不依赖上游（它面对的是人）
        "needs": [],
        # 必须留下：规格（可执行）+ 假设（供下游证伪）+ 决策（谁定的、凭什么）
        "leaves": ["spec", "decision"],
    },
    "executor": {
        # 执行模型只要规格和假设，**不要**指导模型的思考过程
        "needs": ["spec"],
        "leaves": ["artifact", "gate_result"],
    },
    "checker": {
        # 检查模型要"规格 + 产物"才能对照审
        "needs": ["spec", "artifact"],
        "leaves": ["verdict"],
    },
    "optimizer": {
        # 优化模型要判据结果，才能知道哪里常红
        "needs": ["verdict"],
        "leaves": ["lesson"],
    },
}

# 每种信息素的"下游该怎么读" —— 写进 prompt，让模型知道哪些字段是给它用的
KIND_DOC = {
    "meta": "任务元信息：标题 / 工作空间（文件夹）/ 创建时间",
    "requirement": "用户原话：**未加工输入**，不是可执行规格（别拿它当 spec 开工）",
    "spec": "可执行规格：每个参数都已定值，未定的不许出现（要写进 open_risks）",
    "decision": "决策：谁定的（user/ai）、依据、代价、可否推翻",
    "assumption": "假设：下游可以证伪的命题，附'如果错了会怎样'",
    "questions": "指导模型的提问草案：**要先经检查模型实审**才发给用户（不是最终答案）",
    "precheck": "检查模型对提问的审查结论（含 LLM 实审 + 规则兜底）",
    "question_audit": "检查模型对追问的逐条意见：必要性/重复/价值判断越界/依据",
    "trace": "**行动+思考痕迹**：每个模型干了什么、凭什么、用了哪些记忆 —— 供检查/优化旁听",
    "observation": "检查/优化模型的旁听报告：读全板痕迹后发现了什么",
    "rework_log": "**打回留痕**：谁打回、原文、意见、第几次 —— 可被检查模型随时回看",
    "draft": "指导文件草稿：**待检查模型终审**，未通过前不许发布、不许当产物",
    "artifact": "产物：文件路径/网表/几何数据，以及生成它的工具与版本",
    "gate_result": "判据结果：ERC/DRC/重叠/网表一致性，逐项 pass/fail + 证据",
    "verdict": "审查结论：pass/rework + 缺陷清单（定位到原文 + 处方）",
    "lesson": "经验：症状 → 根因 → 改法 → 适用条件",
    "tool_gap": "缺工具：名字｜公式｜参数｜为什么要",
    "ask_user": "**要用户拍板**：弹卡片给用户，答完才继续（不是问下游）",
    "user_input": "用户对 ask_user 的回答（下游可直接用）",
    "consult": "跨角色提问（**须用户批准**，未批准前对方看不到）",
    "consult_reply": "对上一条 consult 的回答",
}


def _task_path(task_id: str) -> Path:
    ROOT.mkdir(parents=True, exist_ok=True)
    return ROOT / ("%s.jsonl" % task_id)


def new_task(requirement: str = "", workspace: str = "", title: str = "") -> str:
    """开一个新任务板。任务号带时间戳，便于按时间归档与蒸发。

    ★ 2026-12-09 加 workspace：用户要求「新建任务时选择工作空间（就是文件夹）」。
      任务 = 一个文件夹 + 一段对话 + 一份产物。文件夹先只记路径（产物落盘下一步做）。
    """
    tid = "T-%s-%s" % (time.strftime("%m%d%H%M"), uuid.uuid4().hex[:4])
    _task_path(tid).touch()
    leave(tid, "user", "meta",
          {"title": (title or requirement or "未命名任务")[:80],
           "workspace": workspace or "",
           "created": round(time.time(), 2)},
          summary=(title or requirement or "未命名任务")[:60], confidence=1.0)
    if requirement:
        # ★ 用户原话是 `requirement` 不是 `spec`：
        #   前者是**未加工输入**，后者是**可执行规格**（每个参数都定值了）。
        #   混成一个 kind，执行模型会以为"用户说了一句就能开工"。
        leave(tid, "user", "requirement", {"raw": requirement},
              summary="用户需求原话", confidence=1.0)
    return tid


def meta(task_id: str) -> Dict[str, Any]:
    """任务的标题 / 工作空间 / 创建时间。"""
    for it in _load(task_id):
        if it["kind"] == "meta":
            return it.get("payload") or {}
    return {}


def _safe_name(s: str, fallback: str) -> str:
    """把任务名变成合法的文件夹名（Windows 禁 \\/:*?"<>|）。"""
    import re as _re
    out = _re.sub(r'[\\/:*?"<>|\r\n\t]', "_", (s or "").strip())
    out = out.strip(" .")[:40]
    return out or fallback


def ensure_workspace(task_id: str, title: str = "", root: str = "") -> Dict[str, Any]:
    """在工作空间里**真的建出任务文件夹**，并写一份 task.json。

    用户实测反馈（2026-12-10）：
      「如果不选工作空间的文件目录，默认把任务建立到软件的任务存放目录里，
        按照不同的任务分好类」
      —— 之前默认目录用**任务号**命名（`tasks/T-12101930-0dcb/`），
         而自选目录用**任务名**（`Desktop/LDO供电板/`），两套规则、人看不懂。

    现在统一：**文件夹一律用任务名**。
      · 选了目录 → `<所选目录>/<任务名>/`
      · 没选     → `<软件数据目录>/tasks/<任务名>/`
      · 同名被别的任务占了 → 加任务号后 4 位：`<任务名>-ce8c/`
    任务号写在 task.json 里，靠它反查，不靠目录名。
    """
    name = _safe_name(title, task_id)
    base = Path(root) if root else (ROOT.parent / "tasks")
    d = base / name
    # 同名目录已被**另一个**任务占用 → 加后缀，避免两个任务写进同一个文件夹
    try:
        if d.is_dir() and (d / "task.json").is_file():
            old = json.loads((d / "task.json").read_text(encoding="utf-8"))
            if old.get("task_id") not in (None, "", task_id):
                d = base / ("%s-%s" % (name, task_id[-4:]))
    except Exception:                                     # noqa: BLE001
        pass
    created = False
    try:
        if not d.is_dir():
            d.mkdir(parents=True, exist_ok=True)
            created = True
        tf = d / "task.json"
        if not tf.is_file():
            tf.write_text(json.dumps({
                "task_id": task_id, "title": title or name,
                "workspace_root": root or "", "created": round(time.time(), 2),
                "note": "这个文件由铸板 Forge 生成，记录任务元信息；产物会写在同一目录下。",
            }, ensure_ascii=False, indent=1), encoding="utf-8")
        return {"ok": True, "path": str(d), "created": created,
                "workspace_root": root or ""}
    except Exception as e:                                # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:160]),
                "path": str(d)}


def set_workspace(task_id: str, workspace: str) -> Dict[str, Any]:
    items = _load(task_id)
    for it in items:
        if it["kind"] == "meta":
            it["payload"]["workspace"] = workspace
            _save(task_id, items)
            return {"ok": True, "task_id": task_id, "workspace": workspace}
    return {"ok": False, "error": "这个任务没有 meta"}


def del_task(task_id: str) -> Dict[str, Any]:
    """删任务。**不真删** —— 移到 .forge_memory/trash/，删错了还能捞回来。"""
    p = _task_path(task_id)
    if not p.is_file():
        return {"ok": False, "error": "没有这个任务：%s" % task_id}
    trash = ROOT.parent / "trash"
    try:
        trash.mkdir(parents=True, exist_ok=True)
        dst = trash / ("%s.%s.jsonl" % (task_id, time.strftime("%m%d%H%M%S")))
        p.replace(dst)
        return {"ok": True, "task_id": task_id, "moved_to": str(dst)}
    except Exception as e:                                # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:150])}


def _next_id(task_id: str) -> str:
    n = sum(1 for _ in _task_path(task_id).open(encoding="utf-8")) if \
        _task_path(task_id).is_file() else 0
    return "P-%04d" % (n + 1)


def leave(task_id: str, from_role: str, kind: str, payload: Dict[str, Any],
          summary: str = "", deps: Optional[List[str]] = None,
          confidence: float = 1.0, needs_approval: bool = False,
          to_role: str = "") -> Dict[str, Any]:
    """留下一条信息素。**这是唯一的交接通道。**"""
    if from_role not in ROLES + ("user",):
        raise ValueError("未知来源：%s" % from_role)
    item = {
        "id": _next_id(task_id),
        "ts": round(time.time(), 2),
        "task_id": task_id,
        "from": from_role,
        "to": to_role,
        "kind": kind,
        "payload": payload,
        "summary": str(summary)[:300],
        "deps": deps or [],
        "confidence": round(float(confidence), 2),
        "status": "pending" if needs_approval else "active",
        "needs_approval": bool(needs_approval),
        "consumed_by": [],
    }
    with _task_path(task_id).open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")
    return item


def log_rework(task_id: str, from_role: str, target_role: str,
               original: str, issues: Any, round_no: int = 1,
               content_kind: str = "doc") -> Dict[str, Any]:
    """每次打回**双份留痕**：信息素板（模型读）+ 独立日志（人/检查器查）。

    用户要求（2026-12-10）：「保留其它模型每次被打回的内容，放到可以被检查的日志里」。
    ★ 必须留**原文**，不只留意见 —— 否则检查模型无法判断这次打回是否成立。
    """
    item = {
        "ts": round(time.time(), 2), "task_id": task_id,
        "from": from_role, "target": target_role,
        "content_kind": content_kind, "round": round_no,
        "original": str(original)[:1200],
        "issues": issues if isinstance(issues, (list, dict)) else str(issues)[:1200],
    }
    try:
        REWORK_LOG.parent.mkdir(parents=True, exist_ok=True)
        with REWORK_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    except Exception:                                       # noqa: BLE001
        pass
    return leave(task_id, from_role, "rework_log", item,
                 summary="第%d次打回%s：%s" % (round_no, content_kind,
                                              str(issues)[:80]),
                 confidence=1.0)


def rework_history(task_id: str = "") -> List[Dict[str, Any]]:
    """从独立日志读打回历史（不依赖信息素板，任务归档后仍可查）。"""
    if not REWORK_LOG.is_file():
        return []
    out = []
    for line in REWORK_LOG.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except Exception:                                   # noqa: BLE001
            continue
        if not task_id or d.get("task_id") == task_id:
            out.append(d)
    return out


def _load(task_id: str) -> List[Dict[str, Any]]:
    p = _task_path(task_id)
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:                                 # noqa: BLE001
            continue
    return out


def _save(task_id: str, items: List[Dict[str, Any]]) -> None:
    p = _task_path(task_id)
    p.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items),
                 encoding="utf-8")


def board(task_id: str, kind: Optional[str] = None,
          for_role: str = "", include_pending: bool = False) -> List[Dict[str, Any]]:
    """读板子。默认只看 active（approved 的 consult 才算 active）。"""
    items = _load(task_id)
    by_id = {x["id"]: x for x in items}
    out = []
    for it in items:
        if kind and it["kind"] != kind:
            continue
        if not include_pending and it["status"] != "active":
            continue
        if for_role and it["to"] and it["to"] != for_role:
            continue                      # 定向信息素只给指定角色看
        # ★ 蒸发：上游被撤销/失效 ⇒ 这条也失效（真信息素会挥发）
        if any(by_id.get(d, {}).get("status") != "active" for d in it["deps"]):
            continue
        out.append(it)
    return out


def check_contract(task_id: str, role: str) -> Dict[str, Any]:
    """开工前自检：我需要的都齐了吗？缺什么？"""
    c = CONTRACTS.get(role)
    if not c:
        return {"ok": False, "error": "未知角色：%s" % role, "missing": []}
    have = {it["kind"] for it in board(task_id)}
    missing = [k for k in c["needs"] if k not in have]
    return {"ok": not missing, "role": role, "missing": missing,
            "have": sorted(have),
            "note": "" if not missing else
                    "缺 %s —— 上游还没交接完，不许开工（这是闸门，不是建议）"
                    % "、".join(missing)}


def check_delivery(task_id: str, role: str) -> Dict[str, Any]:
    """干完自检：我该留的都留了吗？"""
    c = CONTRACTS.get(role)
    if not c:
        return {"ok": False, "error": "未知角色：%s" % role, "missing": []}
    mine = {it["kind"] for it in board(task_id) if it["from"] == role}
    missing = [k for k in c["leaves"] if k not in mine]
    return {"ok": not missing, "role": role, "missing": missing,
            "note": "" if not missing else
                    "还差 %s 没交接 —— 下游会卡住" % "、".join(missing)}


def digest(task_id: str, for_role: str, limit: int = 8) -> str:
    """把板子上"该这个角色读的"拼成一段 prompt。

    ★ 一般角色：只拿它需要的契约字段（省 token、不失真）。
    ★ 2026-12-10 用户要求：检查/优化模型**时刻旁听**其它模型的行动与思考，
      所以这两个角色额外拿全板 trace / 打回历史 / 已有旁听报告。
    """
    c = CONTRACTS.get(for_role, {})
    items = board(task_id, for_role=for_role)
    if not items:
        return ""
    watching = for_role in ("checker", "optimizer")
    lines = ["【信息素板 · 你（%s）需要读的】" % for_role,
             "（这不是聊天记录。每条都是结构化交接，读完就动手，不必回复。）", ""]
    for it in items[-limit:]:
        lines.append("· [%s] %s ← %s（可信度 %s）"
                     % (it["kind"], it["summary"] or it["id"], it["from"], it["confidence"]))
        if it["kind"] in (c.get("needs") or []):
            lines.append("  " + json.dumps(it["payload"], ensure_ascii=False)[:600])
        if it["confidence"] < 0.7:
            lines.append("  ⚠ 可信度低：你必须自己复核，不许直接采信")
    # ★ 旁听：检查/优化模型读全部行动和思考（不是只看 needs，也不是只看最后 N 条）
    if watching:
        traces = [x for x in items if x["kind"] == "trace"]
        if traces:
            lines += ["", "【旁听 · 各模型的行动与思考（全量 %d 条）】" % len(traces)]
            for t in traces:
                p = t.get("payload") or {}
                lines.append("· %s｜行动：%s｜思考：%s｜用了哪些记忆：%s" % (
                    t["from"], str(p.get("action") or "")[:140],
                    str(p.get("thinking") or "")[:260],
                    str(p.get("context_used") or "")[:120]))
        reworks = [x for x in items if x["kind"] == "rework_log"]
        if reworks:
            lines += ["", "【打回记录 · 原文+意见（共 %d 条，可回看）】" % len(reworks)]
            for r in reworks:
                p = r.get("payload") or {}
                lines.append("· %s→%s 第%s次%s：原文「%s」｜意见「%s」" % (
                    r["from"], p.get("target") or "", p.get("round") or "",
                    p.get("content_kind") or "",
                    str(p.get("original") or "")[:120],
                    str(p.get("issues") or "")[:180]))
        obs = [x for x in items if x["kind"] == "observation"]
        if obs:
            lines += ["", "【已有旁听报告（别重复同样的发现）】"]
            for o in obs[-4:]:
                lines.append("· %s：%s" % (o["from"],
                             str((o.get("payload") or {}).get("summary") or "")[:160]))
    # 待用户回答的问题：告诉模型"有东西在等用户"，别重复问
    asks = pending_of(task_id, "ask_user")
    if asks:
        lines += ["", "【有 %d 个问题在等用户回答（别再重复问）】" % len(asks)]
        for x in asks:
            lines.append("· %s：%s" % (x["from"], x["summary"][:80]))
    # 待批准的咨询请求：只提示"有请求"，不给内容（没批准就不许看）
    pend = [x for x in _load(task_id)
            if x["kind"] == "consult" and x["to"] == for_role and x["status"] == "pending"]
    if pend:
        lines += ["", "【有人申请跟你对话，等你点头】"]
        for x in pend:
            lines.append("· %s 问：%s（待用户批准，批准后你才看得到全文）"
                         % (x["from"], x["summary"][:80]))
    lines += ["", "【你干完必须留下】%s" % "、".join(c.get("leaves") or []),
              "（留不下这些，下游会卡住 —— 这算没干完）"]
    return "\n".join(lines)


def consult(task_id: str, from_role: str, to_role: str, question: str,
            why: str = "") -> Dict[str, Any]:
    """申请跟另一个角色对话。**不会自动唤醒对方** —— 要用户批准。"""
    if to_role not in ROLES:
        raise ValueError("未知目标角色：%s" % to_role)
    return leave(task_id, from_role, "consult",
                 {"question": question[:600], "why": why[:300]},
                 summary=question[:120], needs_approval=True, to_role=to_role)


def ask_user(task_id: str, from_role: str, question: str,
             options: Optional[List[str]] = None,
             why: str = "") -> Dict[str, Any]:
    """**干活中途要用户拍板** —— 弹一张卡给用户，答完继续。

    用户要求（2026-12-10）：「agent 干活的时候需要用户回答问题或者做什么操作的时候
    可以直接弹出来卡片让用户去回答和操作，等用户处理完了，把内容输回去，agent 继续处理任务。」
    """
    if from_role not in ROLES:
        raise ValueError("未知角色：%s" % from_role)
    return leave(task_id, from_role, "ask_user",
                 {"question": question[:600], "options": (options or [])[:6],
                  "why": why[:300]},
                 summary=question[:120], needs_approval=True)


def answer(task_id: str, pid: str, text: str) -> Dict[str, Any]:
    """用户答完了。写一条 user_input，并把原问题标成已解决。"""
    items = _load(task_id)
    src = next((x for x in items if x["id"] == pid), None)
    if not src:
        return {"ok": False, "error": "没找到这个问题：%s" % pid}
    if src["kind"] not in ("ask_user", "consult"):
        return {"ok": False, "error": "这不是要用户回答的条目：%s" % src["kind"]}
    src["resolved"] = round(time.time(), 2)
    src["status"] = "active"          # 从 pending 转正（内容已交付给用户看过）
    _save(task_id, items)
    it = leave(task_id, "user", "user_input",
               {"answer": str(text)[:1200], "to_ask": pid,
                "question": (src.get("payload") or {}).get("question", "")},
               summary=("用户答：" + str(text)[:80]), deps=[pid], confidence=1.0)
    return {"ok": True, "id": it["id"], "answered": pid}


def pending_of(task_id: str, kind: str = "") -> List[Dict[str, Any]]:
    """还没被处理的待批/待答条目。"""
    out = []
    for x in _load(task_id):
        if x["status"] != "pending" or x.get("resolved"):
            continue
        if kind and x["kind"] != kind:
            continue
        out.append(x)
    return out


def approve(task_id: str, pid: str, ok: bool = True) -> Dict[str, Any]:
    """用户批准/驳回一条待批信息素。"""
    items = _load(task_id)
    for it in items:
        if it["id"] == pid and it["needs_approval"]:
            it["status"] = "active" if ok else "revoked"
            it["approved_ts"] = round(time.time(), 2)
            _save(task_id, items)
            return {"ok": True, "id": pid, "status": it["status"]}
    return {"ok": False, "error": "没找到待批的 %s" % pid}


def reply(task_id: str, from_role: str, to_pid: str, answer: str) -> Dict[str, Any]:
    """回答一条已批准的 consult。"""
    src = next((x for x in _load(task_id) if x["id"] == to_pid), None)
    if not src:
        return {"ok": False, "error": "没找到 %s" % to_pid}
    if src["status"] != "active":
        return {"ok": False, "error": "%s 还没被批准（status=%s）" % (to_pid, src["status"])}
    return leave(task_id, from_role, "consult_reply",
                 {"answer": answer[:800], "to_consult": to_pid},
                 summary=answer[:120], deps=[to_pid])


def consume(task_id: str, pid: str, by_role: str) -> Dict[str, Any]:
    """标记一条跨模型沟通**已经被下游读过**。

    用户批准 consult 后，指导模型下一轮会读到它并重生成；
    读过就打 consumed_by 标记，避免"批准一次、无限重生成"。
    痕迹本身保留（仍可审计），只是不再触发动作。
    """
    items = _load(task_id)
    for it in items:
        if it["id"] == pid:
            cb = it.setdefault("consumed_by", [])
            if by_role not in cb:
                cb.append(by_role)
                it["consumed_ts"] = round(time.time(), 2)
                _save(task_id, items)
            return {"ok": True, "id": pid, "consumed_by": cb}
    return {"ok": False, "error": "没找到 %s" % pid}


def unconsumed(task_id: str, kind: str = "consult", to_role: str = "") -> List[Dict[str, Any]]:
    """已批准、但下游还没读过的痕迹 —— 下一轮开工时要消费掉。"""
    out = []
    for it in board(task_id, kind=kind):
        if to_role and it.get("to") != to_role:
            continue
        if it.get("consumed_by"):
            continue
        out.append(it)
    return out


def revoke(task_id: str, pid: str, why: str = "") -> Dict[str, Any]:
    """撤销一条信息素 —— 依赖它的下游会跟着失效（这是蒸发机制）。"""
    items = _load(task_id)
    for it in items:
        if it["id"] == pid:
            it["status"] = "revoked"
            it["revoked_why"] = why[:200]
            _save(task_id, items)
            affected = [x["id"] for x in items if pid in x.get("deps", [])]
            return {"ok": True, "id": pid, "evaporated": affected}
    return {"ok": False, "error": "没找到 %s" % pid}


def stats(task_id: str) -> Dict[str, Any]:
    items = _load(task_id)
    by_kind: Dict[str, int] = {}
    by_role: Dict[str, int] = {}
    for it in items:
        by_kind[it["kind"]] = by_kind.get(it["kind"], 0) + 1
        by_role[it["from"]] = by_role.get(it["from"], 0) + 1
    return {"task_id": task_id, "total": len(items),
            "active": len(board(task_id)),
            "pending_approval": sum(1 for x in items if x["status"] == "pending"),
            "by_kind": by_kind, "by_role": by_role,
            "contracts": {r: check_contract(task_id, r) for r in ROLES},
            "delivery": {r: check_delivery(task_id, r) for r in ROLES}}


def tasks() -> List[str]:
    """列出所有任务板（新到旧）。"""
    if not ROOT.is_dir():
        return []
    return sorted((p.stem for p in ROOT.glob("*.jsonl")), reverse=True)


def task_index(limit: int = 30) -> List[Dict[str, Any]]:
    """任务列表（左栏用）：每个板子的标题、条数、状态、最后活动时间。

    标题取 requirement 那条的原话前 40 字 —— 用户扫一眼就知道是哪个项目。
    """
    out = []
    for tid in tasks()[:limit]:
        items = _load(tid)
        if not items:
            continue
        m = next((x for x in items if x["kind"] == "meta"), {})
        mp = (m.get("payload") or {}) if m else {}
        req = next((x for x in items if x["kind"] == "requirement"), None)
        title = mp.get("title") or ""
        if not title and req:
            title = str((req.get("payload") or {}).get("raw") or req.get("summary") or "")
        if not title:
            title = next((x.get("summary") or "" for x in items if x.get("summary")), tid)
        kinds = {x["kind"] for x in items}
        pend = sum(1 for x in items if x["status"] == "pending")
        verdict = next((x for x in reversed(items) if x["kind"] == "verdict"), None)
        if verdict:
            st = "通过" if (verdict.get("payload") or {}).get("verdict") == "pass" else "待返修"
        elif "spec" in kinds:
            st = "已出稿"
        else:
            st = "进行中"
        out.append({"id": tid, "title": title[:60], "n": len(items),
                    "status": st, "pending": pend,
                    "workspace": mp.get("workspace") or "",
                    "created": mp.get("created") or 0,
                    "ts": items[-1].get("ts") or 0,
                    "roles": sorted({x["from"] for x in items if x["from"] != "user"})})
    return out
