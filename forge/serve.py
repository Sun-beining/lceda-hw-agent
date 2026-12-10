# -*- coding: utf-8 -*-
"""forge/serve.py —— 本地服务：让界面真的"想一下"

为什么要这个文件（用户当场点破的两个问题）：
  「为什么模型反应的这么快？不需要思考吗？」
  「知识库、经验库和计算器部署到位了吗？」

  诚实的答案是：之前**没有模型在跑**，界面里那份 knowledge 是硬编码的第二份，
  Python 侧的 14 条知识 / 7 支计算器根本没接进来。420ms 是 setTimeout 装出来的。

这个服务把三件事接上：
  1. 检索：kb.search（含 K-LESSON 经验库）
  2. 计算：calc.*（数字由函数算，模型只选不编）
  3. 思考：DeepSeek（没有 key 时降级为"规则拼装"，并在返回里标明）

启动：
  python -m forge.serve            # http://127.0.0.1:8777
  python -m forge.serve --port 9000
"""
from __future__ import annotations

import argparse
import inspect
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import kb, memory, pheromone, registry, session as session_store, toolsmith, workflow
from .calc import basic as calc
from .judge import cite, reuse
from .judge.cite import CALC_CALL_RE

def _env(name: str) -> str:
    """读环境变量；进程里没有就回读 Windows 用户级设置（setx 之后老进程读不到）。"""
    v = os.environ.get(name)
    if v:
        return v
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            val, _ = winreg.QueryValueEx(k, name)
            return str(val or "")
    except Exception:                                     # noqa: BLE001
        return ""


from .paths import MEM_ROOT, WEB_DIR           # noqa: E402
ROOT = WEB_DIR.parent
WEB = WEB_DIR

# S1 槽位（与 web 侧暂有重复 —— 已登记为技术债，下一步用 /api/slots 下发统一）
SLOTS = [
    {"k": "layers", "name": "层数", "q": "这块板做几层？",
     "opts": ["2 层（成本优先）", "4 层（能控阻抗 + 完整地平面）", "还没定"],
     "why": "层数直接决定能不能做受控阻抗、有没有完整参考面", "gate": "G-S5-01"},
    {"k": "current", "name": "最大电流", "q": "最大工作电流大概多少？",
     "opts": ["< 300mA", "300mA ~ 1A", "1A ~ 2A", "> 2A"],
     "why": "决定走线宽度、连接器额定、电源方案（LDO 还是 Buck）", "gate": "G-S4-01"},
    {"k": "supply", "name": "供电来源", "q": "电从哪来？",
     "opts": ["Type-C", "DC 适配器", "锂电池", "其它/未定"],
     "why": "决定输入保护、CC 下拉、防反接", "gate": "G-S3-04"},
    {"k": "size", "name": "板框尺寸", "q": "板框大概多大？",
     "opts": ["< 20×20mm", "20~50mm 见方", "> 50mm", "还没定"],
     "why": "决定布局分区与器件密度", "gate": ""},
    {"k": "hs", "name": "高速信号", "q": "有没有要控阻抗的高速信号？",
     "opts": ["没有（GPIO/I²C/按键）", "有 USB 2.0", "有其它差分/射频"],
     "why": "决定是否需要叠层设计与阻抗计算", "gate": "G-S5-02"},
]


def missing_slots(req: str, slots: Dict[str, str]) -> List[Dict]:
    """能从需求文本读出的就不再问。规则简单但明确，误判可查。"""
    known = dict(slots)
    low = req.lower()
    if not known.get("supply"):
        if "type-c" in low or "type c" in low:
            known["supply"] = "Type-C"
        elif "锂电" in req or "电池" in req:
            known["supply"] = "锂电池"
        elif "适配器" in req or "直流" in req:
            known["supply"] = "DC 适配器"
    import re
    m = re.search(r"(\d+(?:\.\d+)?)\s*(m?A)\b", req, re.I)
    if m and not known.get("current"):
        known["current"] = m.group(1) + m.group(2).upper()
    m2 = re.search(r"(\d)\s*层", req)
    if m2 and not known.get("layers"):
        known["layers"] = m2.group(1) + " 层"
    if re.search(r"没有.*(高速|差分|射频)|低速", req) and not known.get("hs"):
        known["hs"] = "没有（GPIO/I²C/按键）"
    return [s for s in SLOTS if not known.get(s["k"]) or "未定" in known.get(s["k"], "")]


def _stage(name: str, t0: float, **extra) -> Dict:
    return {"stage": name, "ms": int((time.time() - t0) * 1000), **extra}


# ───────────────────────────── LLM ─────────────────────────────

LAST_USAGE: Dict[str, Any] = {}
CALLS: List[Dict[str, Any]] = []      # 本次请求的完整"干了什么"轨迹

# ★ 2026-12-10：实时思考流。CALLS 只活到请求结束，前端在那之前看不到任何东西，
#   只能显示一个假转圈。这里按 task_id 留一份"当前正在做的事"，
#   前端每 800ms 轮询 /api/trace 就能像 WorkBuddy/DSH 那样看到逐步进展。
LIVE: Dict[str, Dict[str, Any]] = {}
_LIVE_LOCK = threading.Lock()


def trace_start(task_id: str, role: str = "guide") -> None:
    with _LIVE_LOCK:
        LIVE[task_id] = {"task_id": task_id, "role": role, "start": time.time(),
                         "steps": [], "done": False}


def trace_add(task_id: str, kind: str, name: str, detail: str = "",
              ok: bool = True) -> None:
    """每个工具/模型调用后调用一次 —— 前端立刻能看到这一步。"""
    if not task_id:
        return
    with _LIVE_LOCK:
        cur = LIVE.setdefault(task_id, {"task_id": task_id, "start": time.time(),
                                        "steps": [], "done": False})
        cur["steps"].append({
            "ts": round(time.time(), 2), "kind": kind, "name": name,
            "detail": str(detail)[:200], "ok": bool(ok),
            "ms": int((time.time() - cur["start"]) * 1000),
        })
        cur["steps"] = cur["steps"][-60:]
        # role 由 trace_start 设置；这里不再引用局部未定义变量


def trace_done(task_id: str, state: str = "") -> None:
    with _LIVE_LOCK:
        cur = LIVE.setdefault(task_id, {"steps": [], "start": time.time()})
        cur["done"] = True
        cur["state"] = state


def trace_of(task_id: str) -> Dict[str, Any]:
    with _LIVE_LOCK:
        cur = LIVE.get(task_id)
        return dict(cur) if cur else {"task_id": task_id, "steps": [], "done": False}

# ── 常驻监控（优化模型的"眼睛"）─────────────────────────────────
from collections import deque

ACTIVITY: "deque[Dict[str, Any]]" = deque(maxlen=300)
WATCH: Dict[str, Any] = {"running": False, "interval": 300, "ticks": 0,
                         "alerts": [], "last": None, "_cooldown": {}}
ALERT_RULES = [
    # (名字, 判定函数, 说明, 冷却秒)
    ("错误率高", lambda m: m["n"] >= 5 and m["err_rate"] > 0.2,
     "最近窗口里有超过 20% 的请求失败（模型/网络/参数）", 900),
    ("引用率低", lambda m: m["n"] >= 3 and m["cite_fail_rate"] > 0.5,
     "超过一半的产出引用不达标 —— 多半是知识库没覆盖这个领域", 1800),
    ("单次成本偏高", lambda m: m["max_cost"] > 0.05,
     "有一次请求花费超过 ¥0.05（可能开了深度思考或用了 Pro）", 1800),
    ("响应过慢", lambda m: m["avg_ms"] > 60000,
     "平均耗时超过 60s（思考模式 + 长文档）", 1800),
]


def _record(kind: str, ms: int, ok: bool = True, tokens: int = 0, cost: float = 0.0,
            cite_ok: Optional[bool] = None, model: str = "", err: str = "",
            first_pass: Optional[bool] = None, task_id: str = "", role: str = "",
            headline: str = "") -> None:
    """记一条活动。task_id/role/headline 是给"工作日志"用的 ——
    ★ 日志必须**归属到任务**，否则四个模型的记录会糊成一锅（用户 2026-12-09 指出）。"""
    tools = [c.get("name") for c in CALLS if c.get("kind") == "tool"]
    item = {"ts": round(time.time(), 1), "kind": kind, "ms": ms, "ok": ok,
            "tokens": tokens, "cost": cost, "cite_ok": cite_ok,
            "model": model, "err": err, "first_pass": first_pass,
            "task_id": task_id, "role": role, "headline": headline,
            "tools": tools}
    ACTIVITY.append(item)
    # ★ 落盘：日志不能重启就没（否则"工作日志"不可信）
    try:
        p = memory.ROOT / "activity.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    except Exception:                                     # noqa: BLE001
        pass


def load_activity(limit: int = 800) -> int:
    """启动时把历史活动读回内存（只保留最近 limit 条）。"""
    p = memory.ROOT / "activity.jsonl"
    if not p.is_file():
        return 0
    try:
        lines = p.read_text(encoding="utf-8").splitlines()[-limit:]
    except Exception:                                     # noqa: BLE001
        return 0
    n = 0
    for line in lines:
        try:
            ACTIVITY.append(json.loads(line))
            n += 1
        except Exception:                                 # noqa: BLE001
            continue
    return n


def watch_metrics(window: int = 20) -> Dict[str, Any]:
    items = list(ACTIVITY)[-window:]
    n = len(items)
    if not n:
        return {"n": 0, "err_rate": 0.0, "cite_fail_rate": 0.0, "avg_ms": 0,
                "max_cost": 0.0, "sum_cost": 0.0, "sum_tokens": 0,
                "first_pass_rate": None, "n_audit": 0}
    cites = [i for i in items if i.get("cite_ok") is not None]
    audits = [i for i in items if i.get("first_pass") is not None]
    return {
        "n": n,
        "err_rate": sum(1 for i in items if not i["ok"]) / n,
        "cite_fail_rate": (sum(1 for i in cites if not i["cite_ok"]) / len(cites)) if cites else 0.0,
        "avg_ms": int(sum(i["ms"] for i in items) / n),
        "max_cost": max(i["cost"] for i in items),
        "sum_cost": round(sum(i["cost"] for i in items), 5),
        "sum_tokens": sum(i["tokens"] for i in items),
        # ★ 一次通过率：检查模型第一次就判 pass 的比例。这是"四模型协同"的总分。
        "n_audit": len(audits),
        "first_pass_rate": (round(sum(1 for i in audits if i["first_pass"]) / len(audits), 3)
                            if audits else None),
    }


def roles_payload() -> Dict[str, Any]:
    """对话框里的角色选择器用这个 —— 四个模型各自能干什么、用什么模型、有什么工具。"""
    m = pick_role_models()
    meta = {
        "guide": ("指导模型", "跟你聊需求、追问、出原理图设计指导文件", True),
        "executor": ("执行模型", "画图 / 布线 / 跑 EDA 工具（暂未接入，产物以指导文件代替）", False),
        "checker": ("检查模型", "独立审查别人的产出，只挑毛病不给面子", True),
        "optimizer": ("优化模型", "看运行数据，改 agent 自己（prompt / 知识库 / 判据）", True),
    }
    out = []
    for r in pheromone.ROLES:
        label, desc, can_chat = meta[r]
        out.append({
            "id": r, "label": label, "desc": desc, "model": m.get(r, ""),
            "can_chat": can_chat,
            "tools": [t["id"] for t in registry.for_role(r)],
            "tools_all": [t["id"] for t in registry.for_role(r, only_enabled=False)],
            "needs": pheromone.CONTRACTS[r]["needs"],
            "leaves": pheromone.CONTRACTS[r]["leaves"],
        })
    return {"roles": out, "default": "guide"}


def registry_payload() -> Dict[str, Any]:
    return {"tools": registry.all_tools(),
            "by_role": {r: [t["id"] for t in registry.for_role(r, only_enabled=False)]
                        for r in pheromone.ROLES},
            "cli_allow": list(registry.CLI_ALLOW),
            "kinds": {"calc": "内置计算器", "kb": "知识库", "cli": "外部命令",
                      "http": "HTTP 接口", "mcp": "MCP 服务器"}}


# ── 定时任务（用户 2026-12-09：要有定时任务功能）────────────────
ROLE_LABEL = {"guide": "指导模型", "executor": "执行模型",
              "checker": "检查模型", "optimizer": "优化模型"}


def pick_folder(prompt: str = "选择工作空间") -> Dict[str, Any]:
    """弹一个**系统原生的选文件夹对话框**（Windows）。

    ★ 为什么值得做：浏览器给不了绝对路径（webkitdirectory 只给相对路径），
      而这个 agent 跑在本机 —— 那就用本机的方式解决，别让用户手打路径。
      这就是"是个软件不是网页"的一个具体差别。
    """
    ps = (
        # ★ 中文 Windows 的控制台默认 GBK，直接输出会变成乱码路径。
        #   先把 PS 的输出编码强制成 UTF-8，再从字节层解码（下面还有 GBK 回退）。
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8;"
        "$OutputEncoding = [System.Text.Encoding]::UTF8;"
        "Add-Type -AssemblyName System.Windows.Forms | Out-Null;"
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
        "$d.Description = '%s';"
        "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK)"
        " { Write-Output $d.SelectedPath }" % prompt.replace("'", "''")
    )
    exe = "pwsh" if shutil.which("pwsh") else "powershell"
    try:
        r = subprocess.run([exe, "-NoProfile", "-STA", "-Command", ps],
                           capture_output=True, timeout=180)
        raw = r.stdout or b""
        text = ""
        for enc in ("utf-8", "gbk", "cp936", "mbcs"):
            try:
                text = raw.decode(enc)
                break
            except Exception:                             # noqa: BLE001
                continue
        lines = [x.strip() for x in text.strip().splitlines() if x.strip()]
        path = lines[-1] if lines else ""
        if not path or "\ufffd" in path:
            return {"ok": False, "error": "读到的路径含乱码，请手动粘贴路径"}
        return {"ok": True, "path": path}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "对话框超时（180s）"}
    except Exception as e:                                # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:120])}


def open_folder(path: str) -> Dict[str, Any]:
    """在资源管理器里打开这个文件夹（本机工具才有的动作）。"""
    if not path:
        return {"ok": False, "error": "这个任务还没设工作空间"}
    p = Path(path)
    if not p.is_dir():
        return {"ok": False, "error": "文件夹不存在：%s" % path}
    try:
        os.startfile(str(p))                              # Windows
        return {"ok": True, "path": str(p)}
    except Exception as e:                                # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:120])}


# ── 本地操作权限（用户要求：允许 agent 操作本地电脑，但必须用户授权）──
PERMS: Dict[str, Any] = {"local_fs": False, "shell": False}


def _perms_path() -> Path:
    return memory.ROOT / "permissions.json"


def get_perms() -> Dict[str, Any]:
    p = _perms_path()
    if p.is_file():
        try:
            PERMS.update(json.loads(p.read_text(encoding="utf-8")) or {})
        except Exception:                                 # noqa: BLE001
            pass
    return dict(PERMS)


def set_perms(local_fs=None, shell=None) -> Dict[str, Any]:
    if local_fs is not None:
        PERMS["local_fs"] = bool(local_fs)
    if shell is not None:
        PERMS["shell"] = bool(shell)
    try:
        p = _perms_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(PERMS, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:                                # noqa: BLE001
        return {"ok": False, "error": str(e)[:150]}
    return {"ok": True, "perms": dict(PERMS)}


# ★ 模型主动"停下来问用户"的通道（用户 2026-12-10 要求）
#   写 〔问用户：问题｜选项1｜选项2〕 → 后端变成一张卡片弹给用户，答完继续
USER_ASK_RE = re.compile(r"〔问用户[:：]\s*([^〕]{2,400})〕")


def _leave_user_asks(task_id: str, role: str, md: str) -> int:
    """扫正文里的 〔问用户：…〕，转成待答卡片。返回条数。"""
    if not task_id:
        return 0
    n = 0
    for m in USER_ASK_RE.finditer(md or ""):
        body = m.group(1)
        parts = [p.strip() for p in re.split(r"[｜|]", body) if p.strip()]
        if not parts:
            continue
        q, opts = parts[0], parts[1:6]
        try:
            pheromone.ask_user(task_id, role, q, opts, why="模型在干活中途需要用户拍板")
            n += 1
        except Exception:                                 # noqa: BLE001
            pass
    return n


CLIENT_LOG = memory.ROOT / "client.log"


def client_log_append(level: str, msg: str, stack: str = "", url: str = "") -> None:
    """把前端控制台的错误落到服务端 —— 否则我看不到用户屏幕上发生了什么。"""
    try:
        CLIENT_LOG.parent.mkdir(parents=True, exist_ok=True)
        with CLIENT_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": round(time.time(), 1), "level": level[:12],
                                "msg": str(msg)[:800], "stack": str(stack)[:1200],
                                "url": str(url)[:300]}, ensure_ascii=False) + "\n")
    except Exception:                                     # noqa: BLE001
        pass


def client_log_tail(n: int = 60) -> List[Dict[str, Any]]:
    if not CLIENT_LOG.is_file():
        return []
    out = []
    for line in CLIENT_LOG.read_text(encoding="utf-8").splitlines()[-n:]:
        try:
            out.append(json.loads(line))
        except Exception:                                 # noqa: BLE001
            continue
    return out


def log_for(task_id: str) -> Dict[str, Any]:
    """某个任务的**工作日志**：四个角色各一条概括 + 可展开的详情。

    ★ 用户要求（2026-12-09）：「四个模型的工作日志也应该分属于不同的任务，
      可以在产物栏内看到日志，内部能看到四个模型自己声明的工作情况非常简短的概括，
      点进去会弹出详细的情况（调用了什么工具、留下了什么信息素痕迹、
      交接了什么文件、提出了什么申请）」

    所以这里刻意分两层：
      headline  —— 一句话，给"扫一眼"
      traces / tools / handoff / requests —— 给"点开看"
    """
    items = pheromone.board(task_id, include_pending=True)
    acts = [a for a in ACTIVITY if a.get("task_id") == task_id]
    roles = []
    for role in pheromone.ROLES:
        traces = [x for x in items if x["from"] == role]
        mine = [a for a in acts if a.get("role") == role]
        reqs = [x for x in items if x["kind"] == "consult" and x["to"] == role]
        if mine:
            headline = mine[-1].get("headline") or "（无概括）"
        elif traces:
            headline = "%d 条痕迹" % len(traces)
        else:
            headline = "还没干活"
        roles.append({
            "role": role, "label": ROLE_LABEL[role],
            "headline": headline,
            "runs": len(mine),
            "ms": sum(a["ms"] for a in mine),
            "tokens": sum(a.get("tokens") or 0 for a in mine),
            "cost": round(sum(a.get("cost") or 0 for a in mine), 6),
            "tools": sorted({t for a in mine for t in (a.get("tools") or []) if t}),
            "traces": [{"id": x["id"], "kind": x["kind"], "summary": x["summary"],
                        "confidence": x["confidence"], "status": x["status"]}
                       for x in traces],
            "handoff": [{"id": x["id"], "kind": x["kind"], "summary": x["summary"]}
                        for x in traces if x["kind"] in ("artifact", "gate_result")],
            "requests": [{"id": x["id"], "from": x["from"], "to": x["to"],
                          "summary": x["summary"], "status": x["status"]}
                         for x in reqs],
        })
    return {"task_id": task_id, "meta": pheromone.meta(task_id), "roles": roles,
            "pending": [{"id": x["id"], "from": x["from"], "to": x["to"],
                         "kind": x["kind"], "summary": x["summary"],
                         "question": (x.get("payload") or {}).get("question", ""),
                         "options": (x.get("payload") or {}).get("options", []),
                         "why": (x.get("payload") or {}).get("why", "")}
                        for x in items
                        if x["status"] == "pending" and not x.get("resolved")]}


ROUTE_SYSTEM = """你是这个硬件设计 agent 的「前台」。判断用户这句话属于哪一类，只输出 JSON。

你会看到上下文：当前有没有任务、上一轮是不是在等用户回答参数。

分类（五选一）：
- "answer"  在回答我们刚问的参数（通常是简短选项、数值、"按你建议"）
- "task"    描述了一个要做的硬件，或要求继续/修改某个设计
- "chat"    打招呼、闲聊、测试、让你等一下、道谢、跟硬件设计无关
- "meta"    问你是谁、能干什么、刚才为什么那样做、怎么用
- "unclear" 像要做事，但信息不足以判断做什么

reply 规则：
- "answer" / "task" → 空字符串（什么都别说，直接去干活）
- "chat" / "meta" / "unclear" → 给一句自然的回复，1~3 句，不要客套话
  · chat 且是"等一下/别动" → 确认你不动，并说清怎么开始
  · meta → 直接回答，别绕圈子
  · unclear → 问一句最关键的澄清问题

只输出：
{"intent":"answer|task|chat|meta|unclear","reply":"...","why":"一句理由"}"""


def route_intent(message: str, has_task: bool = False, awaiting: bool = False,
                 model: str = "") -> Dict[str, Any]:
    """**让模型判断这句话要不要干活** —— 不是正则。

    ★ 2026-12-10 用户点破：「人家的 agent 都能合理理解意图，怎么咱这个我随便发一句
      还需要后端预设模板进行意图拦截啊？」—— 他说得对，`if 正则` 判意图就是架子。

    这里多花一次极小的调用（约 200~400 tokens ≈ ¥0.0004），换掉所有正则：
      · answer / task  → 交给管线
      · chat / meta / unclear → 直接用模型给的 reply 回话，不建任务、不跑管线

    失败兜底：当成 task（宁可多干一步，也不要因为判断失败把用户的话吞了）。
    """
    ctx = "上下文：当前任务=%s；上一轮在等用户回答参数=%s" % (
        "有" if has_task else "无", "是" if awaiting else "否")
    out, used, err = _llm(ROUTE_SYSTEM, ctx + "\n\n用户说：" + (message or "")[:1500],
                          timeout=60, model=model, thinking=False, max_tokens=400)
    if err:
        return {"intent": "task", "reply": "", "model": used, "error": err}
    d = _parse_json_loose(out) or {}
    intent = str(d.get("intent") or "task").strip().lower()
    if intent not in ("answer", "task", "chat", "meta", "unclear"):
        intent = "task"
    reply = str(d.get("reply") or "").strip()
    if intent in ("chat", "meta", "unclear") and not reply:
        reply = "我在。说说你要做什么板子，或者点左上 ＋ 新建一个任务。"
    return {"intent": intent, "reply": reply, "why": str(d.get("why") or "")[:120],
            "model": used, "usage": _total_usage()}


def chat_with_role(role: str, message: str, slots: Optional[Dict] = None,
                   model: str = "", task_id: str = "") -> Dict:
    """对话框里选了哪个角色，就走哪条路。

    用户要求：「我需要在对话框内可以选择跟哪一个模型对话」。
    这不是"换个 prompt"——**每个角色的输入契约不同**：
      · 指导模型：要需求（人话）
      · 检查模型：要**待审的文件**（你贴一段文档进去）
      · 优化模型：不看你的话，看运行数据
      · 执行模型：还没接
    所以这里必须按角色分流，而不是把同一句话塞给四个模型。
    """
    role = role or "guide"
    if role == "executor":
        return {"ok": False, "kind": "reply", "role": role,
                "reply": "执行模型还没接入 —— 它要能真的画图/布线/跑 EDA，不是聊天。"
                         "现在它只接收指导文件当产物登记（见日志页）。",
                "elapsed_ms": 0}
    if role == "checker":
        if len((message or "").strip()) < 40:
            return {"ok": False, "kind": "reply", "role": role,
                    "reply": "检查模型要看**待审的文件**。把文档正文贴进来（至少几十字），"
                             "它才能挑毛病 —— 跟它聊天没意义，它是审判者不是顾问。",
                    "elapsed_ms": 0}
        r = audit(message, "（用户直接提交的文档，需求未知）", model=model, task_id=task_id)
        r["role"] = role
        r["kind"] = "audit"
        return r
    if role == "optimizer":
        r = optimize(12, model=model, task_id=task_id)
        r["role"] = role
        r["kind"] = "optimize"
        return r
    r = ask(message, slots or {}, model=model, task_id=task_id)
    r["role"] = "guide"
    return r


def watch_tick(now: Optional[float] = None) -> List[Dict[str, Any]]:
    """跑一轮检查。命中规则就记一条告警（带冷却，避免刷屏）。"""
    now = now or time.time()
    m = watch_metrics()
    WATCH["ticks"] += 1
    WATCH["last"] = m
    fired = []
    for name, cond, why, cd in ALERT_RULES:
        try:
            hit = cond(m)
        except Exception:                                 # noqa: BLE001
            hit = False
        if not hit:
            continue
        if now - WATCH["_cooldown"].get(name, 0) < cd:
            continue
        WATCH["_cooldown"][name] = now
        a = {"ts": round(now, 1), "rule": name, "why": why, "metrics": m}
        WATCH["alerts"].append(a)
        WATCH["alerts"] = WATCH["alerts"][-50:]
        fired.append(a)
        try:
            memory.append("optimizer", "alert", name,
                          "%s｜窗口 n=%d 错误率 %.0f%% 引用失败 %.0f%% 均耗时 %dms 花费 ¥%.4f"
                          % (why, m["n"], m["err_rate"] * 100, m["cite_fail_rate"] * 100,
                             m["avg_ms"], m["sum_cost"]))
        except Exception:                                 # noqa: BLE001
            pass
    return fired


def _watch_loop(interval: int) -> None:
    while WATCH["running"]:
        try:
            watch_tick()
        except Exception:                                 # noqa: BLE001
            pass
        for _ in range(int(interval)):
            if not WATCH["running"]:
                break
            time.sleep(1)


def watch_start(interval: int = 300) -> Dict[str, Any]:
    WATCH["interval"] = max(30, int(interval))
    if not WATCH["running"]:
        WATCH["running"] = True
        import threading
        threading.Thread(target=_watch_loop, args=(WATCH["interval"],), daemon=True).start()
    return {"running": True, "interval": WATCH["interval"]}


def watch_stop() -> Dict[str, Any]:
    WATCH["running"] = False
    return {"running": False}


def daily_report() -> Dict[str, Any]:
    """出一份日报：指标 + 优化模型的建议 + 缺口队列，落盘到 .forge_memory/reports/。"""
    m = watch_metrics(50)
    opt = optimize(12)
    gaps = [x for x in memory.load("optimizer") if x.get("kind") == "gap"][-10:]
    alerts = WATCH["alerts"][-10:]
    lines = ["# 优化模型日报 · %s" % time.strftime("%Y-%m-%d %H:%M"), "",
             "## 一、运行指标（最近 50 次调用）", "",
             "| 指标 | 值 |", "|---|---|",
             "| 请求数 | %d |" % m["n"],
             "| 错误率 | %.0f%% |" % (m["err_rate"] * 100),
             "| 引用失败率 | %.0f%% |" % (m["cite_fail_rate"] * 100),
             "| 平均耗时 | %d ms |" % m["avg_ms"],
             "| 累计 token | %d |" % m["sum_tokens"],
             "| 累计花费 | ¥%.4f |" % m["sum_cost"], ""]
    if alerts:
        lines += ["## 二、告警", ""]
        lines += ["- [%s] %s" % (a["rule"], a["why"]) for a in alerts]
        lines.append("")
    if gaps:
        lines += ["## 三、知识库缺口（待补）", ""]
        seen = set()
        for g in gaps:
            v = g.get("value", "")[:80]
            if v in seen:
                continue
            seen.add(v)
            cnt = sum(1 for x in gaps if x.get("value") == g.get("value"))
            hits = kb.search(v, 1)
            cov = ""
            # 阈值 8：实测 555 那条得 17 分（真覆盖），"台灯"只得 3 分（2-gram 噪声）
            if hits and (hits[0].get("_score") or 0) >= 8:
                cov = "　→ 已有条目 %s（可能已覆盖）" % hits[0]["id"]
            lines.append("- %s（出现 %d 次）%s" % (v, cnt, cov))
        lines.append("")
    rep = opt.get("report") or {}
    lines += ["## 四、优化建议（模型给出）", "", rep.get("summary") or ""]
    for x in (rep.get("suggestions") or []):
        lines += ["", "### [%s] %s" % (x["priority"], x["target"]),
                  "- 因为：%s" % x["why"], "- 怎么改：%s" % x["how"], "- 怎么验：%s" % x["verify"]]
    md = "\n".join(lines) + "\n"
    d = memory.ROOT / "reports"
    d.mkdir(parents=True, exist_ok=True)
    fp = d / ("%s.md" % time.strftime("%Y-%m-%d"))
    fp.write_text(md, encoding="utf-8")
    return {"md": md, "path": str(fp), "metrics": m,
            "usage": opt.get("usage"), "model": opt.get("model"),
            "elapsed_ms": opt.get("elapsed_ms")}


def _reset_calls() -> None:
    CALLS.clear()


def _add_call(**kw) -> None:
    CALLS.append(kw)
    # ★ 同步推到实时轨迹：这一步做完，前端下个轮询就能看到
    c = cur_session()
    if c["sid"]:
        detail = kw.get("detail") or kw.get("input_preview") or kw.get("name") or ""
        if isinstance(detail, (dict, list)):
            detail = json.dumps(detail, ensure_ascii=False)[:200]
        trace_add(c["sid"], str(kw.get("kind") or "tool"),
                  str(kw.get("name") or kw.get("tool") or "步骤"),
                  str(detail), ok=not bool(kw.get("error")))


def _total_usage() -> Dict[str, Any]:
    """把本次请求里所有 LLM 调用加总 —— 修复'只显示最后一次'的问题。"""
    llm = [c for c in CALLS if c.get("kind") == "llm"]
    if not llm:
        return dict(LAST_USAGE)
    return {
        "prompt_tokens": sum(c.get("prompt_tokens") or 0 for c in llm),
        "completion_tokens": sum(c.get("completion_tokens") or 0 for c in llm),
        "total_tokens": sum((c.get("prompt_tokens") or 0) + (c.get("completion_tokens") or 0)
                            for c in llm),
        "cost_cny": round(sum(c.get("cost_cny") or 0 for c in llm), 6),
        "model": llm[-1].get("model"),
        "n_calls": len(llm),
        # ★ BYOK：单价未知时不许报一个假的钱数，前端据此显示"按你的账单"
        "price_unknown": bool(LAST_USAGE.get("price_unknown")),
    }


# ★ 多厂商配置：都走 OpenAI 兼容协议；key 从环境变量读（不落盘、不进仓库）
#   价格只作估算，以各官网为准；free=True 表示有免费额度/长期免费档
PROVIDERS = [
    {"id": "deepseek", "name": "DeepSeek", "base": "https://api.deepseek.com",
     "env": "DEEPSEEK_API_KEY",
     "models": [{"id": "deepseek-flash", "label": "V4.1-Flash", "price_cny": {"in": 1, "out": 2}},
                {"id": "deepseek-v4-pro", "label": "V4-Pro", "price_cny": {"in": 3, "out": 6}}]},
    {"id": "zhipu", "name": "智谱", "base": "https://open.bigmodel.cn/api/paas/v4",
     "env": "ZHIPU_API_KEY",
     "models": [{"id": "glm-4-flash", "label": "GLM-4-Flash（长期免费）",
                 "price_cny": {"in": 0, "out": 0}, "free": True},
                {"id": "glm-4.6", "label": "GLM-4.6", "price_cny": {"in": 4, "out": 12}}]},
    {"id": "siliconflow", "name": "硅基流动", "base": "https://api.siliconflow.cn/v1",
     "env": "SILICONFLOW_API_KEY",
     "models": [{"id": "Qwen/Qwen3-8B", "label": "Qwen3-8B（9B 以下免费）",
                 "price_cny": {"in": 0, "out": 0}, "free": True},
                {"id": "Qwen/Qwen3-235B-A22B-Instruct-2507", "label": "Qwen3-235B",
                 "price_cny": {"in": 2, "out": 8}}]},
    {"id": "dashscope", "name": "阿里百炼", "base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
     "env": "DASHSCOPE_API_KEY",
     "models": [{"id": "qwen-flash", "label": "Qwen-Flash（有免费额度）",
                 "price_cny": {"in": 0.2, "out": 0.8}, "free": True}]},
    {"id": "hunyuan", "name": "腾讯混元", "base": "https://api.hunyuan.cloud.tencent.com/v1",
     "env": "HUNYUAN_API_KEY",
     "models": [{"id": "hunyuan-lite", "label": "混元 Lite（有免费包）",
                 "price_cny": {"in": 0, "out": 0}, "free": True}]},
]


def all_models() -> List[Dict]:
    """把所有厂商的模型摊平，标出是否已配 key、是否免费。"""
    out = []
    for pv in PROVIDERS:
        has = bool(_env(pv["env"]))
        for m in pv["models"]:
            out.append({"id": m["id"], "label": "%s · %s" % (pv["name"], m["label"]),
                        "provider": pv["id"], "provider_name": pv["name"],
                        "free": bool(m.get("free")), "has_key": has,
                        "price_cny": m.get("price_cny")})
    return out


def _provider_of(model_id: str) -> Optional[Dict]:
    for pv in PROVIDERS:
        for m in pv["models"]:
            if m["id"] == model_id:
                return pv
    return None


def _price_of(model_id: str) -> Dict[str, float]:
    for pv in PROVIDERS:
        for m in pv["models"]:
            if m["id"] == model_id:
                return m.get("price_cny") or {"in": 1, "out": 2}
    # ★ BYOK 的模型我们不知道价 —— 不能瞎填 1/2 元（会报出一个假的钱数）
    return {"in": 0.0, "out": 0.0, "unknown": 1}


# ══ BYOK：用户自带的 key 用线程局部变量传，不加参数、不落盘 ══
_CONN = threading.local()


def set_conn(conn: Optional[Dict[str, Any]]) -> None:
    """每次请求开始时设一次。**只活在这个线程里，请求结束就没了。**"""
    _CONN.conn = conn or None


def cur_conn() -> Optional[Dict[str, Any]]:
    return getattr(_CONN, "conn", None)


# ── 会话上下文：模型要看到**聊天记录**，不是临时拼的记忆串 ──────────
_SESS = threading.local()


def set_session(sid: str, wid: str, role: str = "") -> None:
    """每次模型调用前设置：从哪个会话、哪个 workspace、以哪个角色看。"""
    _SESS.sid = sid or ""
    _SESS.wid = wid or ""
    _SESS.role = role or ""
    if wid:
        memory.set_workspace(wid)      # 四本记忆跟着 workspace 切


def cur_session() -> Dict[str, str]:
    return {"sid": getattr(_SESS, "sid", ""),
            "wid": getattr(_SESS, "wid", ""),
            "role": getattr(_SESS, "role", "")}


def session_messages() -> List[Dict[str, str]]:
    """当前角色在**当前会话**里该看到的聊天记录（surface 投影）。"""
    c = cur_session()
    if not c["sid"]:
        return []
    try:
        return session_store.rebuild_context(c["sid"], c["role"], wid=c["wid"])
    except Exception:                                       # noqa: BLE001
        return []


def keytest(provider: str, key: str, base: str = "", model: str = "") -> Dict[str, Any]:
    """验一下这个 key 能不能用。**只发一个最小的请求**（1 token），不烧钱。

    返回里**绝不回显 key** —— 只给前 6 位 + 后 4 位，方便用户确认自己粘对没。
    """
    key = (key or "").strip()
    if not key:
        return {"ok": False, "error": "key 是空的"}
    if len(key) < 12:
        return {"ok": False, "error": "key 太短，像是没复制全"}
    pv = next((p for p in PROVIDERS if p["id"] == provider), None)
    if not base:
        base = (pv or {}).get("base", "")
    if not model:
        model = ((pv or {}).get("models") or [{}])[0].get("id", "")
    if not base or not model:
        return {"ok": False, "error": "缺 base 或 model（自定义厂商必须两个都填）"}
    body = json.dumps({"model": model, "max_tokens": 1,
                       "messages": [{"role": "user", "content": "hi"}]}).encode("utf-8")
    req = urllib.request.Request(
        base.rstrip("/") + "/chat/completions", data=body,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            d = json.loads(r.read().decode("utf-8"))
        got = d.get("model") or model
        return {"ok": True, "provider": provider, "model": got,
                "masked": key[:6] + "…" + key[-4:],
                "ms": int((time.time() - t0) * 1000),
                "note": "能用。这个 key 只存在你的浏览器里，服务端不保存。"}
    except urllib.error.HTTPError as e:
        raw = e.read()[:300].decode("utf-8", "replace")
        hint = {401: "key 无效或已过期", 403: "没开通额度 / 权限不足",
                404: "base 或 model 写错了", 429: "限流或欠费"}.get(e.code, "")
        return {"ok": False, "status": e.code, "error": "HTTP %s %s" % (e.code, hint),
                "detail": raw[:200]}
    except Exception as e:                                # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:150])}


# ★ 2026-12-07 实测：有 key ≠ key 能用。当时四家里只有 deepseek 与智谱通过，
#   硅基流动 401（token invalid）、阿里 403（未开通额度）、混元 401（key 类型不对）。
#   所以这里按"已验证通过"的优先级挑**另一家**，别拿坏 key 当独立审查。
VERIFIED_OTHER = ["zhipu", "siliconflow", "dashscope", "hunyuan"]


def pick_role_models() -> Dict[str, str]:
    """四个角色各用什么模型。原则：检查模型**不用**指导模型那家（独立审查）。"""
    ready = [m for m in all_models() if m["has_key"]]
    if not ready:
        return {}
    guide = next((m["id"] for m in ready if m["provider"] == "deepseek"), ready[0]["id"])
    other = None
    for pid in VERIFIED_OTHER:
        cand = next((m for m in ready if m["provider"] == pid and m.get("free")), None) \
            or next((m for m in ready if m["provider"] == pid), None)
        if cand:
            other = cand
            break
    checker = other["id"] if other else guide
    optim = other["id"] if other else guide
    return {"guide": guide, "executor": guide, "checker": checker, "optimizer": optim}


def _llm(system: str, user: str, timeout: int = 90, model: str = "",
         thinking: bool = False, max_tokens: int = 4096,
         conn: Optional[Dict[str, Any]] = None) -> tuple:
    """调模型。返回 (text, model, error)。没有 key 就直接返回错误，不假装。

    ★ conn（BYOK，2026-12-09）：用户自带 key 时走这里。
      {"base": "https://...", "key": "sk-...", "provider": "deepseek|custom"}
      优先级：conn > 服务端环境变量。
      **key 只在这一个函数里用，不落盘、不回传、不进日志。**
    """
    conn = conn or cur_conn()
    if conn and conn.get("key"):
        pv = {"id": conn.get("provider") or "custom",
              "name": conn.get("provider") or "自定义",
              "base": conn.get("base") or "https://api.deepseek.com"}
        key = str(conn["key"]).strip()
        model = conn.get("model") or model
        _byok = True
    else:
        pv = _provider_of(model) if model else PROVIDERS[0]
        key = _env((pv or {}).get("env", "DEEPSEEK_API_KEY")).strip()
        _byok = False
    if not key:
        return "", "", "NO_KEY(%s)" % ((pv or {}).get("env")
                                       or (pv or {}).get("name") or "?")
    base = (pv or {}).get("base", "https://api.deepseek.com")
    # ★ 有会话时：发**带历史的聊天记录**，不再是每次只剩 system + user 两条。
    #   workflow 在收到用户消息时已写 user/message，所以这里做去重，避免同一句发两遍。
    msgs = session_messages()
    if msgs:
        if not (msgs[-1].get("role") == "user" and msgs[-1].get("content") == user):
            msgs = msgs + [{"role": "user", "content": user}]
    else:
        msgs = [{"role": "system", "content": system},
                {"role": "user", "content": user}]
    payload = {
        "model": model or "deepseek-flash",
        "messages": msgs,
        "max_tokens": max_tokens,
        # ★ 官方文档：thinking 默认开启(effort=high)；交付物要的是答案不是 CoT，
        #   所以文档生成显式关闭；thinking 模式下 temperature 无效，故只在非思考时设。
    }
    # thinking 字段只有 DeepSeek 认；别家传了会 400（BYOK 时尤其要注意）
    if (pv or {}).get("id") == "deepseek":
        payload["thinking"] = {"type": "enabled" if thinking else "disabled"}
    if not thinking:
        payload["temperature"] = 0.2
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        base.rstrip("/") + "/chat/completions", data=body,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        u = d.get("usage") or {}
        mid = d.get("model", "deepseek-flash")
        price = _price_of(mid)
        pin, pout = float(price.get("in", 0.0)), float(price.get("out", 0.0))
        # ★ BYOK 的模型不知道单价 —— 记 0 并标 unknown，不编一个数骗人
        cost = ((u.get("prompt_tokens") or 0) * pin + (u.get("completion_tokens") or 0) * pout) / 1e6
        if price.get("unknown"):
            LAST_USAGE["price_unknown"] = 1
        msg = d["choices"][0].get("message") or {}
        content = (msg.get("content") or "").strip()
        fr = d["choices"][0].get("finish_reason")
        _rt = ((u.get("completion_tokens_details") or {}).get("reasoning_tokens")) or 0
        # ★ 空内容必须当错误处理：否则会静默产出空文档（刚才真踩了）
        if not content:
            alt = (msg.get("reasoning_content") or "").strip()
            if alt:
                content = alt
            else:
                LAST_USAGE.update({"prompt_tokens": u.get("prompt_tokens"),
                                   "completion_tokens": u.get("completion_tokens"),
                                   "total_tokens": u.get("total_tokens"), "model": mid})
                return "", mid, "EMPTY_CONTENT(finish=%s, completion=%s, reasoning=%s)" % (
                    fr, u.get("completion_tokens"), _rt)
        # ★★ 截断同样是错误：finish=length 表示话没说完。
        #   以前只判"空内容"，于是被腰斩的 JSON 静默流到下游 → 解析失败 → 悄悄退回固定模板。
        #   这是"验证器 bug 伪装成被测缺陷"的又一例，必须当场拦。
        if fr == "length":
            LAST_USAGE.update({"prompt_tokens": u.get("prompt_tokens"),
                               "completion_tokens": u.get("completion_tokens"),
                               "total_tokens": u.get("total_tokens"),
                               "cost_cny": round(cost, 6), "model": mid})
            return "", mid, "TRUNCATED(finish=length, completion=%s, reasoning=%s, content_chars=%d)" % (
                u.get("completion_tokens"), _rt, len(content))
        LAST_USAGE.update({"prompt_tokens": u.get("prompt_tokens"),
                           "completion_tokens": u.get("completion_tokens"),
                           "total_tokens": u.get("total_tokens"),
                           "cost_cny": round(cost, 6), "price": {"in": pin, "out": pout},
                           "model": mid})
        _add_call(kind="llm", name=("模型·思考" if thinking else "模型·作答"),
                  model=mid, thinking=bool(thinking),
                  ms=int((time.time() - t0) * 1000),
                  prompt_tokens=u.get("prompt_tokens"),
                  completion_tokens=u.get("completion_tokens"),
                  cost_cny=round(cost, 6),
                  reasoning=(msg.get("reasoning_content") or "")[:6000],
                  system_preview=system[:400],
                  input_preview=user[:1200],
                  output_preview=content[:1200])
        return content, mid, ""
    except urllib.error.HTTPError as e:
        return "", "", "HTTP %s: %s" % (e.code, e.read()[:200].decode("utf-8", "replace"))
    except Exception as e:                                    # noqa: BLE001
        return "", "", "%s: %s" % (type(e).__name__, str(e)[:160])


# ══ 四模型统一铁律（用户 2026-12-08 定的，注入所有 system prompt）══
HOUSE_RULES = """【铁律，四个模型都必须遵守】
1. 任何数字必须由计算器算出（调用给出的计算器），禁止心算、禁止"大概"。
2. 任何结论必须给可验证出处：标准号（IPC-2221/2141…）、专业书（书名+章节）、
   或器件 datasheet（型号+参数名）。给不出出处就写"无依据，待确认"。
3. 公式必须核对量纲与适用区间；用错区间的公式等于编数字。
4. 不确定就标"不确定"，禁止编造器件、参数、页码。
5. 现实项目出错会放大成本 —— 宁可多问一句，也不要猜。
"""

# ★ 2026-12-08 用户要求：**让其它三个模型都知道自己的产出会被检查模型审**。
#   否则它们会"先交上去再说"，把返工成本推给下游。
SELF_CHECK = """【你的产出会被「检查模型」逐条审查 —— 目标是**一次通过**】
检查模型会核对四件事，任一条不过就打回重做：
 ① 数字：有没有真的走计算器？（挂着 [CALC:name] 名头却没执行，比心算更严重）
 ② 出处：每条技术断言有没有 [K-xxx] / [EXT:...]？编造出处会被交叉复核抓出来。
 ③ 公式：量纲对不对？适用区间对不对？（用错区间的公式 = 编数字）
 ④ 可执行性：有没有把没定的事丢给下游？指导文件里出现"待你确认"= 不合格。

**交之前自己先过一遍这四条。** 拿不准的宁可标"不确定"或先问，也不要蒙一个数交上去 ——
检查模型会退回，退回一次的成本比多问一句高得多。
"""

# ★ 工具自举：模型发现缺工具 → 报给优化模型 → 优化模型出实现 → 人批准后入库。
TOOL_GAP_RULE = """【发现缺工具怎么办 —— 不要硬算，也不要放弃】
如果你要算的东西没有对应的计算器，**不要心算、不要编一个计算器名**，按这个格式写：
    〔缺工具：名字｜公式｜需要哪些参数｜为什么需要〕
后端会把这条报给「优化模型」，由它生成实现、验证黄金值后放进工具箱。
这样下一个需求就有这支计算器了 —— 你在这里报一次，后面所有项目都受益。
"""


CLARIFY_SYSTEM = """你是硬件设计的「指导模型」，现在处在 S1 需求沟通阶段。
""" + HOUSE_RULES + """

你手上只有三样东西：知识库（原理图设计知识）、经验库（K-LESSON 踩过的坑）、计算器。
用户会给一句产品需求。你要找出：**必须先确认、否则设计一定会做错的参数**。
如果"你记得"里有用户已经答过的，不要再问。

硬规则：
1. 只问真正影响设计的：供电架构、电流量级、层数与是否需要控阻抗、接口电平、热/散热、结构尺寸、认证与成本边界。
2. **不要问需求里已经写明的**。如果需求写"锂电池供电"，就别再问"电从哪来"。
3. **数量不限**（只限轮数，每轮可以问很多）—— 现实项目出错会放大成本，
   所以要把"会导致返工/炸板"的点一次问透；但每问都必须能说出"不确认会导致什么具体的错"，
   不要凑数。
4. 每个问题给 2~4 个候选答案，最后一个通常是"还没定"。
5. 每问必须带 ref（依据）：标准号 / 专业书章节 / datasheet 参数名；给不出就写"经验，无标准依据"。
6. 只输出 JSON（这是接口要求，不是文风要求），不要解释文字：
{"questions":[{"key":"英文短键","q":"问题","why":"为什么要问","impact":"不确认会怎样",
  "ref":"依据（标准/书/datasheet）","opts":["选项1","选项2"]}]}
"""


def _rescue_questions(text: str) -> List[Dict]:
    """模型没吐 JSON 而是 Markdown 散文时，从正文里抽出问句救回动态追问。

    ★ 不编内容：只取文本里真实出现的问句，选项从同一行/下一行的候选抽；
      抽不够 2 条就返回空，让调用方老实走兜底并标 fallback。
    """
    qs: List[Dict] = []
    seen = set()
    lines = (text or "").splitlines()
    for i, raw in enumerate(lines):
        line = re.sub(r"^[\s\-*#>\d.、)+（(]+", "", raw).strip()
        line = re.sub(r"\*\*|`", "", line).strip()
        if not line or line in seen:
            continue
        if not re.search(r"[？?]|吗|什么|多少|哪|怎么|如何|是否|有没有", line):
            continue
        if len(line) < 6 or len(line) > 120:
            continue
        seen.add(line)
        opts: List[str] = []
        # 同一行的选项：A / B / C 或 ①②③ 或 逗号分隔的短片段
        for part in re.split(r"[/／|｜]", line):
            p = part.strip()
            if 1 < len(p) <= 24 and p not in (line,):
                opts.append(p)
        if len(opts) < 2:
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            for part in re.split(r"[/／|｜,，、]", nxt):
                p = re.sub(r"^[\s\-*#>\d.、)+（(]+", "", part).strip()
                if 1 < len(p) <= 24:
                    opts.append(p)
        if len(opts) < 2:
            opts = ["按推荐定", "还没定"]
        # ★ 字段名必须是 k —— 前端 askHtml 用 s.k 做 radio name，
        #   写成 key 会让所有题的 name=undefined ⇒ 整组变单选（实测 bug）
        qs.append({"k": "q%d" % len(qs), "key": "q%d" % len(qs), "q": line[:80],
                   "why": "从模型原文抽出（未输出 JSON）",
                   "impact": "不确认会影响选型与计算",
                   "ref": "模型原文，无标准化引用",
                   "opts": opts[:4]})
        if len(qs) >= 20:
            break
    return qs


def _close_json(s: str) -> str:
    """把被截断的 JSON 补成合法：闭合字符串、丢掉末尾半截字段、补齐括号。"""
    stack: List[str] = []
    instr, esc = False, False
    for ch in s:
        if esc:
            esc = False
            continue
        if ch == "\\":
            esc = True
            continue
        if ch == '"':
            instr = not instr
            continue
        if instr:
            continue
        if ch in "{[":
            stack.append(ch)
        elif ch in "}]" and stack:
            stack.pop()
    out = s
    if esc:                        # 末尾孤立的反斜杠
        out = out[:-1]
    if instr:                      # 字符串没闭合
        out += '"'
    out = out.rstrip()
    if out.endswith(","):          # {"a":1,  → {"a":1
        out = out[:-1].rstrip()
    if out.endswith(":"):          # {"a":   → {"a":null
        out += "null"
    for ch in reversed(stack):
        out += "}" if ch == "{" else "]"
    return out


def _parse_json_loose(text: str) -> Optional[Dict]:
    """模型有时会包 ```json ... ```，或被 max_tokens 截断，这里容错提取。"""
    t = (text or "").strip()
    if "```" in t:
        t = re.sub(r"^.*?```(?:json)?", "", t, flags=re.S)
        t = t.split("```")[0]
    i = t.find("{")
    if i < 0:
        return None
    body = t[i:]
    # ① 原样（含末尾多余 } 的情况）
    j = body.rfind("}")
    if j > 0:
        try:
            return json.loads(body[:j + 1])
        except Exception:                                 # noqa: BLE001
            pass
    # ② 截断修复：逐步砍掉末尾不完整元素，再补括号
    cur = body
    for _ in range(80):
        cand = _close_json(cur)
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except Exception:                                 # noqa: BLE001
            pass
        cut = max(cur.rfind(","), cur.rfind(":"))
        if cut <= 0:
            break
        cur = cur[:cut]
    return None


def clarify(message: str, model: str = "") -> Dict:
    """**动态追问**：问题由模型读需求后生成，不是固定清单。

    失败时（无 key / 截断 / JSON 不合法 / 数量不合理）才回退到内置清单，
    并且在返回里明确标 fallback=True + 说清**为什么**回退 —— 不让"模板"冒充"理解"。
    """
    _reset_calls()
    t0 = time.time()
    mem = memory.context("guide", message, limit=5)
    _u = "需求：%s" % message + (("\n\n" + mem) if mem else "")
    MAXQ = 20                                   # 数量不设死上限（用户 2026-12-08 要求），只防跑飞

    def _ok(qs) -> bool:
        return (isinstance(qs, list) and 2 <= len(qs) <= MAXQ
                and all(isinstance(q, dict) and isinstance(q.get("q"), str) and q.get("q")
                        for q in qs)
                and all(isinstance(q.get("opts"), list) and len(q["opts"]) >= 2 for q in qs))

    # 第 1 次：开思考，预算给足（思考 tokens 也算在 max_tokens 里，给少了正文会被腰斩）
    md, used, err = _llm(CLARIFY_SYSTEM, _u, timeout=300, model=model,
                         thinking=True, max_tokens=8192)
    why = err
    if not err:
        d = _parse_json_loose(md)
        qs = (d or {}).get("questions") or []
        if _ok(qs):
            return _emit_clarify(qs, used, t0, message, dynamic=True)
        why = "JSON 不合法或数量不合理(解析出 %d 条)" % len(qs)

    # 第 2 次：关思考重试 —— 截断/空内容多半是思考吃掉预算，关掉最有效
    md2, used2, err2 = _llm(
        CLARIFY_SYSTEM + "\n★ 只输出一个 JSON 对象，不要任何解释文字，不要 markdown 代码块。",
        "需求：%s" % message, timeout=300, model=model, thinking=False, max_tokens=8192)
    if not err2:
        d2 = _parse_json_loose(md2)
        qs2 = (d2 or {}).get("questions") or []
        if _ok(qs2):
            return _emit_clarify(qs2, used2 or used, t0, message, dynamic=True)
        why += " ｜ 重试后：解析出 %d 条" % len(qs2)
    else:
        why += " ｜ 重试失败：%s" % err2

    # ★ 结构化救援（2026-12-10 实测踩到）：模型两次都输出 Markdown 散文而非 JSON，
    #   于是掉进内置兜底清单 —— 用户看到的"追问"不是模型理解的，是模板。
    #   这里先把散文里的问句抽出来当问题，只有连问句都抽不到才真兜底。
    rescue = _rescue_questions(md2 or md or "")
    if _ok(rescue):
        try:
            memory.append("guide", "requirement", message[:60], message)
        except Exception:                                   # noqa: BLE001
            pass
        _u = _total_usage()
        _record("clarify", int((time.time() - t0) * 1000), True,
                _u.get("total_tokens") or 0, _u.get("cost_cny") or 0.0,
                model=used2 or used, headline="从模型散文里救出 %d 问" % len(rescue))
        return {"kind": "ask", "questions": rescue, "dynamic": True,
                "fallback": False, "rescued": True, "llm_error": why,
                "model": used2 or used, "usage": _u, "calls": list(CALLS),
                "elapsed_ms": int((time.time() - t0) * 1000)}

    return {"kind": "ask", "questions": _slot_fallback(message), "dynamic": False,
            "fallback": True, "llm_error": why, "model": used,
            "usage": _total_usage(), "calls": list(CALLS),
            "elapsed_ms": int((time.time() - t0) * 1000)}


def _emit_clarify(qs: List[Dict], used: str, t0: float, message: str,
                  dynamic: bool = True) -> Dict:
    out = []
    for i, q in enumerate(qs[:20]):
        out.append({
            "k": str(q.get("key") or ("q%d" % i)),
            "name": str(q.get("q") or "")[:40],
            "q": str(q.get("q") or ""),
            "why": str(q.get("why") or ""),
            "impact": str(q.get("impact") or ""),
            "ref": str(q.get("ref") or "")[:120],
            "opts": [str(o) for o in q.get("opts")][:6],
            "gate": "",
        })
    try:
        memory.append("guide", "requirement", message[:60], message,
                      tags=[q["k"] for q in out][:6])
        memory.append("guide", "questions", "本次追问 %d 条" % len(out),
                      "；".join(q["q"][:30] for q in out)[:400])
    except Exception:                                     # noqa: BLE001
        pass
    _u = _total_usage()
    _record("clarify", int((time.time() - t0) * 1000), True,
            _u.get("total_tokens") or 0, _u.get("cost_cny") or 0.0, model=used)
    return {"kind": "ask", "questions": out, "dynamic": True, "fallback": False,
            "model": used, "usage": _u, "calls": list(CALLS),
            "elapsed_ms": int((time.time() - t0) * 1000)}


DISCUSS_SYSTEM = """你是硬件设计的「指导模型」，正与用户就一个需求做多轮澄清。
""" + HOUSE_RULES + SELF_CHECK + """

你会拿到：原始需求 + 已经问过并得到回答的问答对（可能为空）。

你的任务：判断**是否还有必须先确认、否则会做错的点**。
· 若还有：**数量不限**（不设 3 条上限），但**不许重复已问过的**，格式同下
· 若没有了：输出 {"ready": true, "reason": "为什么可以开始"}
· 若用户答得含糊：可以就同一点追问，但要说清"上次答的是X，还需要Y"
只输出 JSON：{"ready": false, "questions":[{"key","q","why","impact","opts":[...]}]}
"""


def discuss(message: str, qa: List[Dict], round_no: int = 2, model: str = "") -> Dict:
    """多轮讨论：够了才出文档。最多 4 轮，之后强制成稿并标'仍有未定'。"""
    _reset_calls()
    t0 = time.time()
    lines = ["需求：%s" % message, "", "已问过并已回答："]
    if qa:
        for it in qa:
            lines.append("- Q：%s\n  A：%s" % (it.get("q", ""), it.get("a", "(未答)")))
    else:
        lines.append("（无）")
    lines += ["", "现在是第 %d 轮。若没有必须再确认的点，就返回 ready=true。" % round_no]
    mem = memory.context("guide", message, limit=5)
    if mem:
        lines += ["", mem]
    md, used, err = _llm(DISCUSS_SYSTEM, "\n".join(lines),
                         timeout=240, model=model, thinking=True)
    if err:
        return {"ok": False, "ready": True, "questions": [], "llm_error": err,
                "calls": list(CALLS), "usage": _total_usage(),
                "elapsed_ms": int((time.time() - t0) * 1000)}

    d = _parse_json_loose(md) or {}
    if d.get("ready") is True:
        return {"ok": True, "ready": True, "questions": [],
                "reason": str(d.get("reason") or "")[:300],
                "calls": list(CALLS), "usage": _total_usage(),
                "elapsed_ms": int((time.time() - t0) * 1000)}

    qs = d.get("questions") or []
    out = []
    for i, q in enumerate(qs[:20]):
        if not isinstance(q, dict) or not q.get("q"):
            continue
        out.append({"k": str(q.get("key") or ("r%d_%d" % (round_no, i))),
                    "name": str(q.get("q"))[:40], "q": str(q.get("q")),
                    "why": str(q.get("why") or ""), "impact": str(q.get("impact") or ""),
                    "ref": str(q.get("ref") or "")[:120],
                    "opts": [str(o) for o in (q.get("opts") or [])][:6] or ["是", "否", "还没定"],
                    "gate": ""})
    _u = _total_usage()
    _record("discuss", int((time.time() - t0) * 1000), True,
            _u.get("total_tokens") or 0, _u.get("cost_cny") or 0.0, model=used)
    return {"ok": True, "ready": not out, "questions": out,
            "round": round_no, "calls": list(CALLS), "usage": _u,
            "elapsed_ms": int((time.time() - t0) * 1000)}


AUDIT_SYSTEM = """你是「检查模型」，独立审查另一位模型（指导模型）写的硬件设计指导文件。
""" + HOUSE_RULES + SELF_CHECK + """
你的立场是**挑毛病**，不是帮忙润色。

审这几类：
1. 技术错误（会让人做错的结论）
2. 无依据的断言（尤其数字没有 [K-]/[CALC:]/[EXT:] 来源）
3. 遗漏（这个需求明显该提却没提的：保护、去耦、热、ESD、工艺极限…）
4. 自相矛盾（前后说法打架）
5. 不可执行（说了等于没说，如"注意信号完整性"却不给判据）
6. **数字是否来自计算器**：手算/估算的数字一律算问题
7. **出处是否真实**：引用的标准号/书名/页码是否存在（编造出处比没出处更严重）
8. **公式适用区间**：用错区间（如用微带公式算带状线）也算错误

只输出 JSON：
{"verdict":"pass|rework","summary":"一句话结论",
 "issues":[{"severity":"high|mid|low","where":"定位到原文片段","what":"错在哪","fix":"怎么改"}]}
不要重复原文，不要客套。"""


VERIFY_SYSTEM = """你是独立复核员。别人给了你一份硬件设计文档的片段，和几条"审查意见"。
你的任务：逐条判断这些意见**是否成立**（是否真的能在文档/事实中找到依据）。

严格标准：
- 如果意见提到的器件/概念**在文档里根本不存在**，判 ok=false（这是审查员自己编的）
- 如果意见是"建议补充 X"这类风格问题，判 ok=true（成立但不严重）
- 拿不准就判 ok=false，宁可漏掉一条，也不要放过一条编造

只输出 JSON：{"verdicts":[{"idx":1,"ok":true,"why":"一句依据"}]}
"""


def _cross_verify(md: str, issues: List[Dict], model: str) -> Dict[str, Any]:
    """让另一个模型逐条复核 high 级意见，过滤幻觉。返回 {idx: {ok, why}}。"""
    highs = [(i, x) for i, x in enumerate(issues) if x.get("severity") == "high"]
    if not highs:
        return {}
    lines = ["文档片段（截断）：", md[:6000], "", "审查意见："]
    for n, (i, x) in enumerate(highs, 1):
        lines.append("%d. %s" % (n, x.get("what", "")[:200]))
    out, used, err = _llm(VERIFY_SYSTEM, "\n".join(lines), timeout=180,
                          model=model, thinking=False, max_tokens=1500)
    if err:
        return {}
    d = _parse_json_loose(out) or {}
    res = {}
    for k, v in enumerate(d.get("verdicts") or [], 1):
        if 1 <= k <= len(highs):
            res[highs[k - 1][0]] = {"ok": bool(v.get("ok")), "why": str(v.get("why") or "")[:120]}
    return res


def audit(md: str, message: str, model: str = "", cross: bool = True,
          cross_model: str = "", task_id: str = "") -> Dict:
    """检查模型开工：给指导模型的产出出审查报告。"""
    if not (md or "").strip():
        # ★ 空文档审出"0 意见"会被读成"通过"，这是最危险的假阳性，必须当场拦
        return {"ok": False, "error": "EMPTY_DOC：没有可审的内容（指导模型产出为空）",
                "model": model, "calls": [], "usage": {},
                "elapsed_ms": 0}
    if not model:
        model = pick_role_models().get("checker", "")
    _reset_calls()
    t0 = time.time()
    user = ("用户需求：%s\n\n待审文件（markdown）：\n%s" % (message, md[:9000]))
    # ★ 用 checker **自己那本记忆** + 全板痕迹校准（不是共用一份上下文）
    _ctx = context_for("checker", task_id, message)
    if _ctx:
        user += "\n\n" + _ctx
    out, used, err = _llm(AUDIT_SYSTEM, user, timeout=300, model=model,
                          thinking=True, max_tokens=8192)
    if err and ("EMPTY_CONTENT" in (err or "") or "TRUNCATED" in (err or "")):
        out, used, err = _llm(AUDIT_SYSTEM, user, timeout=240, model=model,
                              thinking=False, max_tokens=8192)
    if err:
        return {"ok": False, "error": err, "model": model, "calls": list(CALLS),
                "usage": _total_usage(), "elapsed_ms": int((time.time() - t0) * 1000)}
    d = _parse_json_loose(out) or {}
    issues = d.get("issues") or []
    rep = {
        "verdict": d.get("verdict") or ("rework" if issues else "pass"),
        "summary": str(d.get("summary") or "")[:300],
        "issues": [{"severity": str(i.get("severity") or "mid"),
                    "where": str(i.get("where") or "")[:160],
                    "what": str(i.get("what") or "")[:300],
                    "fix": str(i.get("fix") or "")[:300]} for i in issues[:12]],
    }
    # ★ 检查模型可以直接找另一个模型核对（质检通道，不需用户批准）
    cross_info: Dict[str, Any] = {}
    if cross and rep["issues"]:
        cm = cross_model or ("deepseek-flash" if "glm" in (used or "") else "glm-4-flash")
        vr = _cross_verify(md, rep["issues"], cm)
        if vr:
            demoted = 0
            for idx, v in vr.items():
                it = rep["issues"][idx]
                it["verified"] = v["ok"]
                it["verify_note"] = v["why"]
                if not v["ok"]:
                    it["severity"] = "low"
                    it["what"] = "（复核不成立，已降级）" + it["what"]
                    demoted += 1
            cross_info = {"model": cm, "checked": len(vr), "demoted": demoted}
            rep["cross"] = cross_info

    try:
        memory.append("checker", "audit", "审查指导模型产出",
                      "verdict=%s issues=%d %s" % (rep["verdict"], len(rep["issues"]),
                                                   rep["summary"][:120]),
                      tags=[i["severity"] for i in rep["issues"]][:6])
    except Exception:                                     # noqa: BLE001
        pass
    _u = _total_usage()
    _record("audit", int((time.time() - t0) * 1000), True,
            _u.get("total_tokens") or 0, _u.get("cost_cny") or 0.0, model=used,
            first_pass=(rep["verdict"] == "pass"), task_id=task_id, role="checker",
            headline="%s · 意见 %d 条（high %d）"
                     % (rep["verdict"], len(rep["issues"]),
                        sum(1 for i in rep["issues"] if i["severity"] == "high")))
    # ★ 交接：留下 verdict（优化模型靠它知道哪里常红）
    if task_id:
        try:
            pheromone.leave(task_id, "checker", "verdict",
                            {"verdict": rep["verdict"], "summary": rep["summary"],
                             "issues": rep["issues"][:8],
                             "cross": rep.get("cross") or {}},
                            summary="审查：%s，意见 %d 条" % (rep["verdict"],
                                                       len(rep["issues"])),
                            confidence=0.85 if rep["verdict"] == "pass" else 0.95)
        except Exception:                                 # noqa: BLE001
            pass
    return {"ok": True, "model": used, "report": rep, "md": out,
            "calls": list(CALLS), "usage": _u, "task_id": task_id,
            "elapsed_ms": int((time.time() - t0) * 1000)}


OPT_SYSTEM = """你是「优化模型」，负责让这个 agent 本身越来越好。
""" + HOUSE_RULES + SELF_CHECK + """
你会拿到最近的运行数据：调用耗时/成本、引用率、知识库缺口、检查模型的判定、追问轮次。
你的任务是给出**对 agent 自身**的优化建议（不是对用户电路的）。

【这个系统里没有的东西，不许建议去改它】
· 没有人类审查员、没有测试团队、没有产品经理 —— 不许出现"培训人员""组织评审""安排专人"
· 没有服务器运维团队 —— 不许建议"扩容""上监控平台"
· 只有：4 个 LLM（指导/执行/检查/优化）、一个知识库 JSON、""" + str(len(calc.ALL)) + """ 支计算器、引用闸门、
  复用闸门、四本记忆（jsonl）、一个 HTTP 服务和网页前端。**建议只能落在这几样上。**

【每条建议必须过三道自检，过不了就别写】
1. **有抓手**：说清改哪个文件的哪一段 / 加哪条知识 / 改哪个阈值。
   ✗ "提高准确性" "优化 prompt" ✓ "在 CLARIFY_SYSTEM 末尾加：每问必须带 ref 字段"
2. **有数据**：why 里必须引用输入数据中的**具体数字或原文片段**（如"最近 6 次里 4 次 cite_ok=false"）。
   输入里没有对应数据就写"数据不足，暂不建议"，**不许编造现象**。
3. **可验证**：verify 必须是**能跑出来的判据**（如"重跑同一需求，cite.ratio ≥ 0.85"），
   不是"观察是否改善"。

另外：如果输入数据里混着**跟当前需求无关的历史记录**，要在 summary 里点明"本次数据含历史项目残留"，
不要把旧项目的缺口算到新需求头上。

只输出 JSON：
{"summary":"一句话（必须提到最关键的那个数字）","suggestions":[{"priority":"P0","target":"...","why":"...","how":"...","verify":"..."}]}"""


def optimize(window: int = 12, model: str = "", task_id: str = "") -> Dict:
    """优化模型开工：看运行数据，给 agent 自身的优化建议。"""
    if not model:
        model = pick_role_models().get("optimizer", "")
    _reset_calls()
    t0 = time.time()
    stats = memory.stats()
    checker_recent = memory.recent("checker", 5)
    gaps = [m for m in memory.load("optimizer") if m.get("kind") == "gap"][-8:]
    guide_recent = memory.recent("guide", 6)
    data = {
        "记忆条数": stats,
        "最近检查结论": [{"key": m.get("key"), "value": m.get("value")[:160]} for m in checker_recent],
        "知识库缺口": [{"key": m.get("key"), "value": m.get("value")[:80]} for m in gaps],
        "最近指导记录": [{"kind": m.get("kind"), "key": m.get("key"),
                          "value": m.get("value")[:100]} for m in guide_recent],
    }
    user = ("最近的运行数据（JSON）：\n%s\n\n请给出优化建议。" %
            json.dumps(data, ensure_ascii=False, indent=1))
    # ★ 用 optimizer **自己那本记忆** + 全板痕迹校准
    _ctx = context_for("optimizer", task_id)
    if _ctx:
        user += "\n\n" + _ctx
    out, used, err = _llm(OPT_SYSTEM, user, timeout=300, model=model,
                          thinking=True, max_tokens=8192)
    if err and ("EMPTY_CONTENT" in (err or "") or "TRUNCATED" in (err or "")):
        out, used, err = _llm(OPT_SYSTEM, user, timeout=240, model=model,
                              thinking=False, max_tokens=8192)
    if err:
        return {"ok": False, "error": err, "model": model, "calls": list(CALLS),
                "usage": _total_usage(), "elapsed_ms": int((time.time() - t0) * 1000)}
    d = _parse_json_loose(out) or {}
    sug = d.get("suggestions") or []
    rep = {"summary": str(d.get("summary") or "")[:300],
           "suggestions": [{"priority": str(x.get("priority") or "P1"),
                            "target": str(x.get("target") or "")[:160],
                            "why": str(x.get("why") or "")[:300],
                            "how": str(x.get("how") or "")[:300],
                            "verify": str(x.get("verify") or "")[:200]} for x in sug[:10]]}
    try:
        memory.append("optimizer", "advice", "优化建议",
                      "%d 条：%s" % (len(rep["suggestions"]), rep["summary"][:150]),
                      tags=[x["priority"] for x in rep["suggestions"]][:6])
    except Exception:                                     # noqa: BLE001
        pass
    _u = _total_usage()
    _record("optimize", int((time.time() - t0) * 1000), True,
            _u.get("total_tokens") or 0, _u.get("cost_cny") or 0.0, model=used,
            task_id=task_id, role="optimizer",
            headline="建议 %d 条" % len(rep["suggestions"]))
    # ★ 交接：留下 lesson（下次同类问题可以直接查）
    if task_id and rep["suggestions"]:
        try:
            pheromone.leave(task_id, "optimizer", "lesson",
                            {"suggestions": rep["suggestions"][:6],
                             "summary": rep["summary"]},
                            summary="优化建议 %d 条：%s" % (len(rep["suggestions"]),
                                                     rep["summary"][:60]),
                            confidence=0.7)
        except Exception:                                 # noqa: BLE001
            pass
    return {"ok": True, "model": used, "report": rep, "md": out,
            "calls": list(CALLS), "usage": _u, "task_id": task_id,
            "elapsed_ms": int((time.time() - t0) * 1000)}


def cycle(message: str, slots: Dict[str, str], model: str = "",
          round_no: int = 1, do_tool: bool = True, task_id: str = "") -> Dict:
    """★ 一次编排跑完四模型：指导出稿 → 检查审 → 优化给建议 → 有缺口就造工具。

    用户原话：「只要有一个模型动了，那么其它三个模型就会自动工作，完成他们的职责。」
    所以这里不是"四个按钮"，是**一条链**。

    ★ 模型之间**不直接说话**，靠信息素板交接（forge/pheromone.py）：
      每个角色开工前 `check_contract`（该读的齐了吗），干完 `check_delivery`（该留的留了吗）。
      这样"交接什么"是**写死在契约里的**，不是靠 prompt 里喊"请把结果传给下一个"。
    """
    t0 = time.time()
    tid = task_id or pheromone.new_task(message)
    out: Dict[str, Any] = {"steps": [], "task_id": tid}

    # ① 指导模型 —— 它不依赖上游，只需产出 spec + decision
    d = ask(message, slots, model=model, round_no=round_no, task_id=tid)
    out["guide"] = d
    out["steps"].append({"role": "guide", "ok": d.get("kind") == "doc",
                         "ms": d.get("elapsed_ms"),
                         "note": "出稿 %d 字" % len(d.get("md") or "") if d.get("kind") == "doc"
                                 else "转追问 %d 条" % len(d.get("questions") or []),
                         "delivery": pheromone.check_delivery(tid, "guide")})
    if d.get("kind") != "doc":
        # 还没拍板完 —— 后面三步没东西可审，直接返回（这正是"问清楚再出稿"）
        out["ok"] = False
        out["stopped_at"] = "guide（还有未拍板项）"
        out["pheromone"] = pheromone.stats(tid)
        out["elapsed_ms"] = int((time.time() - t0) * 1000)
        return out

    md = d.get("md") or ""
    # 执行模型暂时不工作：把"文档"当作它的产物登记进板子，
    # 否则检查模型会因缺 artifact 被闸门拦住（现在只有 3 个角色在岗）。
    try:
        pheromone.leave(tid, "executor", "artifact",
                        {"kind": "doc", "chars": len(md), "note": "执行模型未接入，以指导文件代替产物"},
                        summary="产物：指导文件 %d 字" % len(md), confidence=0.6)
    except Exception:                                     # noqa: BLE001
        pass

    # ② 检查模型 —— 开工前查契约（要 spec + artifact）
    gate = pheromone.check_contract(tid, "checker")
    out["gate_checker"] = gate
    if not gate["ok"]:
        out["ok"] = False
        out["stopped_at"] = "checker 开工闸门：%s" % gate["note"]
        out["pheromone"] = pheromone.stats(tid)
        out["elapsed_ms"] = int((time.time() - t0) * 1000)
        return out
    a = audit(md, message, task_id=tid)
    out["checker"] = a
    rep = a.get("report") or {}
    out["steps"].append({"role": "checker", "ok": bool(a.get("ok")),
                         "ms": a.get("elapsed_ms"),
                         "note": "verdict=%s 意见%d条" % (rep.get("verdict"),
                                                    len(rep.get("issues") or [])),
                         "delivery": pheromone.check_delivery(tid, "checker")})

    # ③ 优化模型 —— 开工前查契约（要 verdict）
    gate2 = pheromone.check_contract(tid, "optimizer")
    out["gate_optimizer"] = gate2
    if not gate2["ok"]:
        out["ok"] = True
        out["stopped_at"] = "optimizer 开工闸门：%s" % gate2["note"]
        out["pheromone"] = pheromone.stats(tid)
        out["elapsed_ms"] = int((time.time() - t0) * 1000)
        return out
    o = optimize(12, model="", task_id=tid)
    out["optimizer"] = o
    orep = o.get("report") or {}
    out["steps"].append({"role": "optimizer", "ok": bool(o.get("ok")),
                         "ms": o.get("elapsed_ms"),
                         "note": "建议 %d 条" % len(orep.get("suggestions") or []),
                         "delivery": pheromone.check_delivery(tid, "optimizer")})

    # ④ 工具自举：有缺口就让优化模型造一支（只造不装，装要人点）
    if do_tool:
        try:
            gaps = toolsmith.pending()
            if gaps:
                g = gaps[0]
                _dmodel = model or pick_role_models().get("optimizer", "")
                _cmodel = "glm-4-flash" if "deepseek" in (_dmodel or "") else "deepseek-flash"
                dr = toolsmith.draft(
                    g,
                    lambda s, u: _llm(s, u, timeout=240, model=_dmodel, max_tokens=2048),
                    cross_call=lambda s, u: _llm(s, u, timeout=180, model=_cmodel,
                                                 max_tokens=256))
                out["toolsmith"] = {"gap": g, "draft": dr,
                                    "note": "验证通过，等你点「装进工具箱」" if dr.get("ok")
                                            else "生成的实现没通过验证，已丢弃"}
                out["steps"].append({"role": "toolsmith", "ok": bool(dr.get("ok")),
                                     "note": "造 %s：%s" % (g.get("name"),
                                                          "通过" if dr.get("ok") else "未通过")})
        except Exception as e:                            # noqa: BLE001
            out["toolsmith"] = {"error": "%s: %s" % (type(e).__name__, str(e)[:120])}

    out["ok"] = True
    out["elapsed_ms"] = int((time.time() - t0) * 1000)
    out["first_pass"] = (rep.get("verdict") == "pass")
    out["pheromone"] = pheromone.stats(tid)
    return out


# ═══════════════════════════════════════════════════════════════
# 检查/优化模型：全程旁听 + 全内容审查 + 四套记忆校准
#   用户要求（2026-12-10）：
#   「检查模型和优化模型必须时刻读其它模型的行动和思考」
#   「检查模型必须检查所有即将呈现给用户的内容，包括追问内容」
#   「保留其它模型每次被打回的内容，放到可以被检查的日志里」
#   「四个模型按照记忆和使用的上下文校准当前的工作，四套各自的记忆和上下文」
# ═══════════════════════════════════════════════════════════════

def context_for(role: str, task_id: str = "", query: str = "") -> str:
    """模型开工前的**自我校准**：自己的那本记忆 + 信息素上下文 + 打回历史。

    ★ 四本记忆存在 memory.ROLES，这里按角色只取自己的那一本 —— 记忆也要讲权限。
    """
    parts = []
    mem = memory.context(role, query, limit=6)
    if mem:
        parts.append(mem)
    if task_id:
        ph = pheromone.digest(task_id, role)
        if ph:
            parts.append(ph)
        if role in ("checker", "optimizer"):
            hist = pheromone.rework_history(task_id)
            if hist:
                lines = ["【独立打回日志 · 共 %d 条（每次被退回的原文+意见）】" % len(hist)]
                for h in hist[-6:]:
                    lines.append("- 第%s次 %s→%s（%s）：原文「%s」｜意见「%s」" % (
                        h.get("round", "?"), h.get("from", "?"),
                        h.get("target", "?"), h.get("content_kind", ""),
                        str(h.get("original") or "")[:100],
                        str(h.get("issues") or "")[:120]))
                parts.append("\n".join(lines))
    return "\n\n".join(parts)


def leave_trace(task_id: str, role: str, action: str, thinking: str = "",
                context_used: str = "") -> Dict[str, Any]:
    """每个模型动作后留一条"行动+思考"痕迹 —— 检查/优化旁听的原料。"""
    if not task_id:
        return {}
    try:
        return pheromone.leave(
            task_id, role, "trace",
            {"action": str(action)[:300], "thinking": str(thinking)[:600],
             "context_used": str(context_used)[:200]},
            summary="%s：%s" % (role, str(action)[:80]), confidence=0.9)
    except Exception:                                       # noqa: BLE001
        return {}


QUESTION_AUDIT_SYSTEM = """你是「检查模型」，负责在**用户看到之前**审查指导模型准备的追问。
""" + HOUSE_RULES + """
审查四类问题：
1. 必要吗：不问就会做错吗？还是为了问而问？
2. 重复吗：和之前已经问过的重复吗？（给你看历史）
3. 越界吗：把该人做的价值判断包装成技术问题了吗？或者反过来，AI 替人拍了板？
4. 有依据吗：为什么问这个，会影响什么，说清楚了吗？

只输出 JSON：
{"verdict":"pass|rework","summary":"一句话结论",
 "issues":[{"idx":1,"what":"第几条问有什么问题","fix":"怎么改"}]}
没有意见就输出 {"verdict":"pass","summary":"...","issues":[]}。"""


def audit_questions(task_id: str, message: str, questions: List[Dict],
                    model: str = "", round_no: int = 1) -> Dict[str, Any]:
    """检查模型**真的读**追问内容并审查 —— 不是数量/重复的规则凑数。"""
    _c = cur_session()
    if _c["sid"]:
        set_session(_c["sid"], _c["wid"], "checker")
    if not model:
        model = pick_role_models().get("checker", "")
    _reset_calls()
    t0 = time.time()
    qs = list(questions or [])
    if not qs:
        return {"ok": False, "error": "EMPTY_QUESTIONS：没有可审的追问",
                "report": {"verdict": "rework", "issues": []}}
    lines = ["用户需求：%s" % message[:600], "", "准备发给用户的追问："]
    for i, q in enumerate(qs[:20], 1):
        lines.append("%d. %s｜为什么问：%s｜影响：%s｜选项：%s" % (
            i, q.get("q", ""), q.get("why", ""), q.get("impact", ""),
            "、".join(str(o) for o in (q.get("opts") or []))[:120]))
    ctx = context_for("checker", task_id, message)
    if ctx:
        lines += ["", ctx]
    out, used, err = _llm(QUESTION_AUDIT_SYSTEM, "\n".join(lines),
                          timeout=240, model=model, thinking=True, max_tokens=4096)
    if err and ("TRUNCATED" in err or "EMPTY_CONTENT" in err):
        out, used, err = _llm(QUESTION_AUDIT_SYSTEM, "\n".join(lines),
                              timeout=180, model=model, thinking=False, max_tokens=4096)
    if err:
        return {"ok": False, "error": err, "model": model,
                "calls": list(CALLS), "usage": _total_usage(),
                "elapsed_ms": int((time.time() - t0) * 1000)}
    d = _parse_json_loose(out) or {}
    issues = [{"idx": int(i.get("idx") or 0),
               "what": str(i.get("what") or "")[:300],
               "fix": str(i.get("fix") or "")[:300]}
              for i in (d.get("issues") or [])[:12] if isinstance(i, dict)]
    rep = {"verdict": str(d.get("verdict") or ("rework" if issues else "pass")),
           "summary": str(d.get("summary") or "")[:300], "issues": issues}
    if rep["verdict"] == "rework":
        # ★ 双份留痕：原文 + 意见，能被检查模型回看（不是只留一句"打回了"）
        try:
            pheromone.log_rework(task_id, "checker", "guide",
                                 json.dumps(qs, ensure_ascii=False), issues,
                                 round_no=round_no, content_kind="questions")
        except Exception:                                   # noqa: BLE001
            pass
    try:
        pheromone.leave(task_id, "checker", "question_audit",
                        {"verdict": rep["verdict"], "issues": issues,
                         "n_questions": len(qs), "round": round_no},
                        summary="追问审查：%s，意见 %d 条" % (rep["verdict"], len(issues)),
                        confidence=0.9)
        memory.append("checker", "audit", "审查追问",
                      "%s：%d 条意见 %s" % (rep["verdict"], len(issues), rep["summary"][:100]),
                      tags=["questions"], task_id=task_id)
    except Exception:                                       # noqa: BLE001
        pass
    _u = _total_usage()
    _record("audit_questions", int((time.time() - t0) * 1000), True,
            _u.get("total_tokens") or 0, _u.get("cost_cny") or 0.0,
            model=used, task_id=task_id, role="checker",
            headline="追问审查 %s · 意见 %d 条" % (rep["verdict"], len(issues)))
    return {"ok": True, "report": rep, "model": used, "usage": _u,
            "calls": list(CALLS), "task_id": task_id,
            "elapsed_ms": int((time.time() - t0) * 1000)}


OBSERVE_SYSTEM = """你是「%s模型」，正在**旁听**这个 agent 里其它模型的工作。
你会拿到：全板行动+思考痕迹、打回历史、你自己的记忆。

你的任务不是安慰，是找出：
1. 前后矛盾：哪个模型的动作和它自己之前的结论打架
2. 没依据：哪个结论没有出处/没有计算
3. 没解决：哪个被打回过的问题又原样出现了
4. 风险：即将给用户看的内容里有什么会误导人
5. （优化模型专属）可以固化成工具/知识/判据的改进点

只输出 JSON：
{"summary":"一句话，必须点到具体的模型/痕迹","findings":[{"who":"哪个模型","what":"发现什么","severity":"high|mid|low"}]}
没有发现就输出 {"summary":"本轮无异常","findings":[]}。"""


def observe(task_id: str, role: str, model: str = "", trigger: str = "") -> Dict[str, Any]:
    """检查/优化模型**时刻旁听**：每个关键节点都读全板痕迹 + 自己的记忆。"""
    _c = cur_session()
    if _c["sid"]:
        set_session(_c["sid"], _c["wid"], role)
    if role not in ("checker", "optimizer"):
        return {"ok": False, "error": "只有 checker/optimizer 能旁听"}
    if not (task_id or ""):
        return {"ok": False, "error": "没有任务板，无法旁听"}
    if not model:
        model = pick_role_models().get(role, "")
    _reset_calls()
    t0 = time.time()
    ctx = context_for(role, task_id)
    user = "触发点：%s\n\n%s\n\n请给出旁听报告。" % (trigger or "例行旁听", ctx)
    out, used, err = _llm(OBSERVE_SYSTEM % role, user, timeout=240,
                          model=model, thinking=True, max_tokens=4096)
    if err:
        return {"ok": False, "error": err, "role": role, "model": model,
                "usage": _total_usage(), "elapsed_ms": int((time.time() - t0) * 1000)}
    d = _parse_json_loose(out) or {}
    rep = {"summary": str(d.get("summary") or "")[:300],
           "findings": [{"who": str(f.get("who") or "")[:60],
                         "what": str(f.get("what") or "")[:240],
                         "severity": str(f.get("severity") or "mid")}
                        for f in (d.get("findings") or [])[:8] if isinstance(f, dict)]}
    try:
        pheromone.leave(task_id, role, "observation", rep,
                        summary="%s 旁听：%s" % (role, rep["summary"][:80]),
                        confidence=0.8)
        # ★ 旁听也要进会话日志（log-only），否则聊天记录里看不到它干过活
        _c = cur_session()
        if _c["sid"]:
            session_store.append_event(
                _c["sid"], "model/step",
                {"action": "observe:" + (trigger or ""),
                 "thinking": rep["summary"][:300], "findings": rep["findings"]},
                role=role, wid=_c["wid"])
        memory.append(role, "observation", "旁听报告",
                      "%s｜%s" % (trigger[:40], rep["summary"][:200]),
                      tags=[f["severity"] for f in rep["findings"]][:4],
                      task_id=task_id)
    except Exception:                                       # noqa: BLE001
        pass
    _u = _total_usage()
    _record("observe", int((time.time() - t0) * 1000), True,
            _u.get("total_tokens") or 0, _u.get("cost_cny") or 0.0,
            model=used, task_id=task_id, role=role,
            headline="旁听（%s）：%s，发现 %d 条" % (
                trigger[:20], rep["summary"][:60], len(rep["findings"])))
    return {"ok": True, "report": rep, "role": role, "model": used,
            "usage": _u, "task_id": task_id,
            "elapsed_ms": int((time.time() - t0) * 1000)}


PUBLISH_CHECK_SYSTEM = """你是「检查模型」。下面这段内容**马上要显示给用户**。
审查三件事：会不会误导？有没有没依据的断言？有没有把该给的建议省掉？
只输出 JSON：{"verdict":"pass|rework","summary":"...","issues":[{"what":"...","fix":"..."}]}"""


def publish_check(task_id: str, content_kind: str, content: str,
                  model: str = "") -> Dict[str, Any]:
    """所有"即将呈现给用户"的非文档内容（优化卡/闲聊等）也要过检查闸门。"""
    _c = cur_session()
    if _c["sid"]:
        set_session(_c["sid"], _c["wid"], "checker")
    if not model:
        model = pick_role_models().get("checker", "")
    _reset_calls()
    t0 = time.time()
    lines = ["内容类型：%s" % content_kind, "",
             "即将显示给用户的内容：", str(content)[:4000]]
    ctx = context_for("checker", task_id)
    if ctx:
        lines += ["", ctx]
    out, used, err = _llm(PUBLISH_CHECK_SYSTEM, "\n".join(lines),
                          timeout=180, model=model, thinking=False, max_tokens=2048)
    if err:
        # ★ 检查模型自身不可用 → 不许冒充通过
        return {"ok": False, "verdict": "rework", "error": err,
                "summary": "检查模型不可用，内容未放行", "issues": []}
    d = _parse_json_loose(out) or {}
    issues = [{"what": str(i.get("what") or "")[:240],
               "fix": str(i.get("fix") or "")[:240]}
              for i in (d.get("issues") or [])[:6] if isinstance(i, dict)]
    verdict = str(d.get("verdict") or ("rework" if issues else "pass"))
    if verdict == "rework":
        try:
            pheromone.log_rework(task_id, "checker", "system",
                                 str(content)[:1200], issues,
                                 round_no=1, content_kind=content_kind)
        except Exception:                                   # noqa: BLE001
            pass
    return {"ok": True, "verdict": verdict,
            "summary": str(d.get("summary") or "")[:200], "issues": issues,
            "model": used, "usage": _total_usage(),
            "elapsed_ms": int((time.time() - t0) * 1000)}


# ═══════════════════════════════════════════════════════════════
# 四模型 → 会话日志：每次模型输出都写 assistant/message（surface）
#   + model/step（log-only，旁听用）。这样聊天记录可被重建。
# ═══════════════════════════════════════════════════════════════
def _content_of(kind: str, r: Dict) -> str:
    if kind == "clarify":
        qs = r.get("questions") or []
        return "\n".join("%d. %s" % (i, q.get("q", ""))
                         for i, q in enumerate(qs, 1))
    if kind == "ask":
        if r.get("kind") == "ask":
            return "追问：" + "；".join((q.get("q") or "")[:80]
                                      for q in (r.get("questions") or [])[:8])
        return str(r.get("md") or "")[:4000]
    if kind == "audit":
        p = r.get("report") or {}
        return "审查 %s：%s" % (p.get("verdict", "?"), p.get("summary", ""))
    if kind == "optimize":
        p = r.get("report") or {}
        sug = p.get("suggestions") or []
        # ★ 0 条建议不进 surface：聊天记录里出现"优化建议 0 条："是噪声，
        #   用户会以为优化模型在刷存在感。旁听报告仍写 model/step，可审计。
        if not sug:
            return ""
        return "优化建议 %d 条：%s" % (len(sug), p.get("summary", ""))
    return str(r)[:500]


def _record_model(role: str, kind: str, r: Dict) -> None:
    c = cur_session()
    if not c["sid"]:
        return
    txt = _content_of(kind, r)
    if txt:
        session_store.append_event(c["sid"], "assistant/message",
                                   {"content": txt[:4000]}, role=role,
                                   surface=True, wid=c["wid"])
    summary = ""
    if isinstance(r, dict):
        summary = str(r.get("reason") or r.get("summary") or "")[:160]
    session_store.append_event(
        c["sid"], "model/step",
        {"action": kind, "thinking": summary,
         "context_used": "session:%s" % c["sid"]},
        role=role, wid=c["wid"])


def _wrap(role: str, kind: str, fn: Callable) -> Callable:
    """包住模型调用：设置当前角色视图 → 调用 → 写会话日志。"""
    def w(*a, **kw):
        c = cur_session()
        set_session(c["sid"], c["wid"], role)
        r = fn(*a, **kw) or {}
        try:
            _record_model(role, kind, r)
        except Exception:                                   # noqa: BLE001
            pass
        return r
    return w


def _resolve_workspace(task_id: str, workspace: str = "") -> Dict[str, str]:
    """显式工作空间 > 任务自带 workspace > 项目根（default workspace）。"""
    if workspace:
        ws = session_store.ensure_workspace(workspace)
        return {"wid": ws["id"], "path": workspace}
    if task_id:
        meta = pheromone.meta(task_id) or {}
        p = str(meta.get("workspace") or "")
        if p and Path(p).is_dir():
            ws = session_store.ensure_workspace(p, meta.get("title", ""))
            return {"wid": ws["id"], "path": p}
    p = str(ROOT)
    ws = session_store.ensure_workspace(p, "Forge 默认工作空间")
    return {"wid": ws["id"], "path": p}


# ═══════════════════════════════════════════════════════════════
# 四模型自动工作流 —— 一次前端请求 = 四模型各按职责走一圈
#   ★ 与 cycle() 的区别：cycle 是固定顺序流水线（前端没在用）；
#     run_round 是状态机，决定谁开工、谁挂起、谁主动提请求，
#     并且"检查通过才发布"是硬闸门（forge/workflow.py）。
# ═══════════════════════════════════════════════════════════════
_WF = workflow.WorkflowEngine(
    clarify=_wrap("guide", "clarify", lambda *a, **kw: clarify(*a, **kw)),
    ask=_wrap("guide", "ask", lambda *a, **kw: ask(*a, **kw)),
    audit=_wrap("checker", "audit", lambda md, message, task_id="", **kw:
                audit(md, message, task_id=task_id, **kw)),
    optimize=_wrap("optimizer", "optimize", lambda task_id="", model="", **kw:
                   optimize(model=model, task_id=task_id)),
    # ★ 追问实审 / 全程旁听 / 四套记忆校准 / 发布前检查
    check_questions=lambda task_id, message, questions, model="", round_no=1:
        audit_questions(task_id, message, questions, model=model, round_no=round_no),
    observe=lambda task_id, role, model="", trigger="":
        observe(task_id, role, model=model, trigger=trigger),
    context_for=lambda role, task_id="", query="":
        context_for(role, task_id, query),
    publish_check=lambda task_id, content_kind, content, model="":
        publish_check(task_id, content_kind, content, model=model),
    shadow_surface=lambda sid, seqs, reason: session_store.shadow_surface(
        sid, seqs, reason),
    ph=pheromone,
    record=_record,
)


def run_round(task_id: str, message: str, slots: Optional[Dict] = None,
              model: str = "", round_no: int = 1,
              mode: str = "requirement", workspace: str = "") -> Dict[str, Any]:
    """前端每次对话都走这里 —— 返回的不是"某个模型的回答"，
    而是四个模型这一轮各自做了什么/在等什么，加上给你的内容和待办卡片。

    ★ 2026-12-10：先把这句用户原话写进**按 workspace 隔离的会话日志**，
      之后每个模型看到的都是带历史的 messages[]，不是临时拼的记忆串。
    """
    info = _resolve_workspace(task_id, workspace)
    sess = session_store.new_session(info["path"], session_id=task_id or "")
    sid, wid = sess["session"], sess["workspace"]
    # ★ 用户第二轮实际动作是"确认这些参数并出稿"，不是又发了一遍原需求。
    #   把 slots 拼进 user/message，聊天记录才忠于用户操作（DSH：日志是唯一真相源）。
    _user_text = str(message or "")
    if slots:
        _confirmed = "；".join("%s=%s" % (k, v) for k, v in slots.items()
                              if not str(k).startswith("_"))[:600]
        if _confirmed:
            _user_text = ("%s\n【我确认的参数】%s\n请据此出终稿。"
                          % (_user_text, _confirmed))
    session_store.append_event(
        sid, "user/message",
        {"content": _user_text, "source": "user", "slots": slots or {},
         "round": round_no},
        surface=True, wid=wid)
    set_session(sid, wid, "guide")
    trace_start(sid, "guide")
    trace_add(sid, "input", "收到用户消息", message[:120])
    try:
        r = _WF.run(sid, message, slots=slots, model=model,
                    round_no=round_no, mode=mode)
        _final_state = (r or {}).get("state") or "done"
    except Exception:
        _final_state = "error"
        raise
    finally:
        trace_done(sid, _final_state)
    try:
        r["session"] = {"id": sid, "workspace": wid,
                        "context": session_store.context_size(sid, wid=wid)}
    except Exception:                                       # noqa: BLE001
        pass
    return r


def _slot_fallback(message: str) -> List[Dict]:
    """兜底：内置 5 槽位（只在模型不可用时用，且会被标 fallback）。"""
    return [dict(s, impact="") for s in missing_slots(message, {})] or [dict(s, impact="") for s in SLOTS]


# ── 联网：DeepSeek 服务端搜索（方案 C）──────────────────────────
# 官方：POST https://api.deepseek.com/v1/tools/search
#   body {query, count, ori_question, need_content}
#   返回 results[{title,url,snippet,summary,rerank_score}]
# 权威源优先（datasheet / 应用笔记 / 开源硬件），电商与论坛靠后
AUTH_DOMAINS = ("ti.com", "analog.com", "microchip.com", "st.com", "nxp.com",
                "infineon.com", "renesas.com", "espressif.com", "oshwhub.com",
                "lceda.cn", "eepw.com.cn", "elecfans.com", "waveshare.com",
                "github.com", "allaboutcircuits.com")


def _rank_web(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按'是否权威源 + 检索分'重排；电商/聚合页降权。"""
    def key(it):
        host = (it.get("url") or "").lower()
        auth = 1 if any(d in host for d in AUTH_DOMAINS) else 0
        junk = 1 if any(d in host for d in ("amazon.", "jd.com", "taobao", "tmall",
                                           "tokopedia", "alibaba", "1688.com",
                                           "zhihu.com/question")) else 0
        return (-auth, junk, -(it.get("score") or 0))
    return sorted(items, key=key)


def web_search(query: str, count: int = 5, timeout: int = 30) -> Dict[str, Any]:
    key = _env("DEEPSEEK_API_KEY").strip()
    if not key:
        return {"ok": False, "error": "NO_KEY(DEEPSEEK_API_KEY)", "results": []}
    body = json.dumps({"query": query[:120], "count": max(1, min(count, 10)),
                       "ori_question": query[:120], "need_content": False}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.deepseek.com/v1/tools/search", data=body,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        items = []
        for it in (d.get("results") or []):
            sc = float(it.get("rerank_score") or 0)
            url = str(it.get("url") or "")[:300].strip()
            # ★ 搜索接口会返回带省略号的"假链接"（.../bbs/...tid=123），点不开也核不了
            if not url.startswith(("http://", "https://")) or "..." in url:
                continue
            items.append({"title": str(it.get("title") or "")[:120],
                          "url": url,
                          "snippet": str(it.get("snippet") or "")[:200],
                          "summary": str(it.get("summary") or "")[:900],
                          "score": sc})
        items = _rank_web(items)[:count]
        _add_call(kind="tool", name="联网检索", tool="deepseek_web_search",
                  ms=int((time.time() - t0) * 1000),
                  detail={"query": query[:60], "命中": len(items),
                          "来源": [i["url"] for i in items[:5]]})
        return {"ok": True, "results": items, "ms": int((time.time() - t0) * 1000)}
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": "HTTP %s %s" % (e.code, e.read()[:150].decode("utf-8", "replace")),
                "results": []}
    except Exception as e:                                # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:120]), "results": []}


# 模型常用的参数别名 → 签名参数名（前缀/包含匹配搞不定的那些）
CALC_ALIAS = {
    "eta": ("efficiency",), "eff": ("efficiency",), "η": ("efficiency",),
    "h_peak": ("peak_sun_h",), "h_sun": ("peak_sun_h",), "sun_h": ("peak_sun_h",),
    "power": ("panel_w", "power_w"), "p": ("panel_w",),
    "v": ("v_batt", "v_volt", "v_supply"), "volt": ("v_volt", "v_supply"),
    "n": ("times_per_day", "n_per_day"), "times": ("times_per_day",),
    "dod": ("dod",), "soc": ("dod",),
    "dT": ("delta_t_c",), "dt": ("delta_t_c",), "temp": ("delta_t_c",),
}


def _calc_sanity(name: str, kw: Dict[str, Any], r: Dict[str, Any]) -> List[str]:
    """**量级哨兵**：算得出数不代表算得对。

    ★ 2026-12-10 实测踩到：模型把 `iout_ma` 传成 0.3（把安培当毫安），
      `ldo_junction_temp` 照样返回 40.03℃，文档据此判"方案成立"——
      真实 Tj 是 70.6℃，最坏工况 109.4℃ **超标**。结论整个反了。
      计算器只检查 >0，拦不住这种单位错误。
    """
    w: List[str] = []
    th = kw.get("theta_ja_c_per_w")
    for k, v in kw.items():
        if k.endswith("_ma") and isinstance(v, (int, float)) and 0 < v < 1:
            if th and th > 5:
                w.append("%s=%.3g 太小（像是把 A 当 mA 传了）" % (k, v))
    if th and th > 5 and isinstance(r.get("value"), (int, float)):
        ta = kw.get("ta_c")
        if isinstance(ta, (int, float)) and (r["value"] - ta) < 1:
            w.append("温升不足 1℃，但热阻 %.0f ℃/W —— 功耗几乎为零，检查电流单位" % th)
    if name.endswith("_z0") and isinstance(r.get("value"), (int, float)):
        if not (20 <= r["value"] <= 200):
            w.append("特征阻抗 %.1fΩ 不在 20~200Ω 常见区间" % r["value"])
    return w


def calc_fill(md: str) -> tuple:
    """★ 让计算器**真的执行**，而不是把公式抄给模型让它心算。

    模型写 `[CALC:trace_width_ipc2221(I=1.0, dT=10)]`，
    后端按签名真跑一遍，把这个标签替换成 `0.51 mm [CALC:trace_width_ipc2221]`。

    返回 (新文本, 成功明细, 失败明细)。
    """
    rows, bad, mismatches, warnings = [], [], [], []
    def _coerce(param, raw):
        # ★ 别名换算会把值变成 float —— 这里必须两种都吃
        if isinstance(raw, (int, float)):
            f = float(raw)
            return int(f) if "int" in str(param.annotation) else f
        v = str(raw).strip().strip('"\'')
        ann = str(param.annotation)
        if "bool" in ann:
            return v.lower() in ("1", "true", "yes", "y", "是", "内部")
        m = re.match(r"^[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", v.replace(" ", ""))
        if m:
            f = float(m.group(0))
            return int(f) if "int" in ann else f
        return float(v)

    # 电流名字混用的自动换算（统一量纲后仍要接住旧习惯）
    UNIT_ALIAS = {"_a": ("_ma", 1000.0, "A→mA"), "_ma": ("_a", 0.001, "mA→A")}

    def _try_unit_alias(params, k: str, v):
        kl = k.strip().lower()
        for suf, (other, factor, label) in UNIT_ALIAS.items():
            if not kl.endswith(suf):
                continue
            cand = kl[:-len(suf)] + other
            for p in params:
                if p.name.lower() == cand:
                    try:
                        fv = float(str(v).strip())
                    except Exception:                     # noqa: BLE001
                        return None
                    warnings.append({"calc": "", "why": "参数 %s=%s 已按 %s 自动换算成 %s=%s"
                                     % (k, v, label, p.name, fv * factor)})
                    return p.name, fv * factor
        return None

    def _resolve(params, k: str):
        """把模型写的参数名对到签名参数上：精确 → 前缀 → 包含 → 别名表。"""
        kl = k.strip().lower()
        for p in params:
            if p.name == k.strip():
                return p.name
        for p in params:
            if p.name.lower().startswith(kl) or kl.startswith(p.name.lower()):
                return p.name
        for p in params:
            if kl in p.name.lower() or p.name.lower() in kl:
                return p.name
        for alias in CALC_ALIAS.get(kl, ()):
            if alias in [p.name for p in params]:
                return alias
        return None

    def _split_args(argstr: str) -> List[str]:
        """拆参数。既认 `a=1, b=2`，也认模型爱写的 `a=1 b=2`（空格分隔）。"""
        s = (argstr or "").strip().strip("()").strip()
        if not s:
            return []
        parts = [p.strip() for p in re.split(r"[,;]", s) if p.strip()]
        if len(parts) == 1 and parts.count("=") or (len(parts) == 1 and s.count("=") > 1):
            parts = [p.strip() for p in re.split(r"\s+(?=[A-Za-z_\u4e00-\u9fa5][\w\u4e00-\u9fa5]*\s*=)", s)
                     if p.strip()]
        return parts

    def repl(m):
        name, argstr = m.group(1), (m.group(2) or "")
        if not argstr.strip():
            # 裸标签 [CALC:name] = 已经回填过的成品（或模型没给参数）。
            # 这里**不动它**：执行一次会因缺参报错，反而把好文档弄脏。
            # 到底"有没有真执行"由 cite.check(executed=...) 判，不归这里管。
            return m.group(0)
        fn = calc.ALL.get(name)
        if not fn:
            bad.append({"calc": name, "why": "没有这支计算器", "args": argstr[:120]})
            # ★ 不许把"没执行的调用"留在正文里冒充引用 —— 换成显眼标记
            return "〔计算器缺失:%s〕" % name
        sig = inspect.signature(fn)
        params = list(sig.parameters.values())
        kw: Dict[str, Any] = {}
        pending = []                                  # 名字对不上的，先攒着
        for pair in _split_args(argstr):
            if "=" not in pair:
                continue
            k, v = pair.split("=", 1)
            k = k.strip()
            if not k:
                continue
            target = _resolve(params, k)
            if target is None:
                alias = _try_unit_alias(params, k, v)
                if alias:
                    target, v = alias
            if target is None:
                pending.append((k, v))
                continue
            try:
                kw[target] = _coerce(sig.parameters[target], v)
            except Exception:                        # noqa: BLE001
                bad.append({"calc": name, "why": "参数值不是数：%s=%s" % (k, v)})
                return m.group(0)
        # ★ 位置回填：模型不会背签名（它写 P=1, h_peak=4, eta=0.4），
        #   但顺序通常是对的。名字对不上的，按签名剩余参数顺序补进去。
        #   闸门：**只回填 ASCII 参数名**。中文名（"瞎写=1.0"）多半是模型真搞错了，
        #   静默塞进第一个参数比报错危险得多 —— 会算出一个"看着对、其实张冠李戴"的数。
        if pending:
            ok_pending = [(k, v) for k, v in pending if k.isascii()]
            free = [p.name for p in params if p.name not in kw]
            if ok_pending and len(ok_pending) <= len(free):
                for (k, v), pname in zip(ok_pending, free):
                    try:
                        kw[pname] = _coerce(sig.parameters[pname], v)
                    except Exception:                # noqa: BLE001
                        bad.append({"calc": name, "why": "参数值不是数：%s=%s" % (k, v)})
                        return "〔计算器参数不对:%s〕" % name
            else:
                bad.append({"calc": name, "why": "参数名对不上：%s"
                                                  % ",".join(k for k, _ in pending)[:60]})
                return "〔计算器参数不对:%s〕" % name
        try:
            r = fn(**kw)
        except Exception as e:                       # noqa: BLE001
            bad.append({"calc": name, "why": "%s: %s" % (type(e).__name__, str(e)[:80])})
            return "〔计算器报错:%s〕" % name
        val, unit = r.get("value"), r.get("unit") or ""
        warn = _calc_sanity(name, kw, r)
        if warn:
            warnings.extend([{"calc": name, "why": x} for x in warn])
        rows.append({"calc": name, "inputs": kw, "value": val, "unit": unit,
                     "formula": r.get("formula"), "warn": warn})
        txt = ("%s %s" % (val, unit)).strip()
        return "%s\x00[CALC:%s]" % (txt, name)     # \x00 标记"这段是数值"

    # ★ 回填时**别把模型自己写的数字留下**：模型常写 `**0.51 W** [CALC:power_w(...)]`，
    #   直接替换会变成 `**0.51 W** 0.51 W [CALC:power_w]` —— 数字重复，看着像坏了。
    # ★★ 更要紧的是：如果模型写的数和计算器算的**不一致**，那是**真错**。
    #   以前的做法是"追加"，于是文档里同时出现两个数，读者不知道信哪个。
    #   现在：以计算器为准覆盖，并把差异记进 mismatches（这是最值钱的一类缺陷）。
    src = md or ""
    parts: List[str] = []
    last = 0
    # 数字 + 单位 + 尾部（可能跟 ** 或空格）分开捕获，**原位替换**才不破坏加粗
    NUM_TAIL = re.compile(r"([-+]?\d+(?:\.\d+)?\s*[A-Za-zµμΩ℃%°]*)(\s*\*{0,2}\s*)$")
    for m in CALC_CALL_RE.finditer(src):
        before = src[last:m.start()]
        seg = repl(m)
        val_txt, _, tag = seg.partition("\x00")
        if tag:                                        # 真算出了数
            mt = NUM_TAIL.search(before)
            if mt:
                model_num = mt.group(1).strip()
                if model_num.replace(" ", "") != val_txt.replace(" ", ""):
                    mismatches.append({
                        "calc": m.group(1), "模型写的": model_num,
                        "计算器算的": val_txt, "args": m.group(2)[:100]})
                # 原位换掉那个数，保留前后的 ** 和空格
                before = before[:mt.start()] + val_txt + mt.group(2)
                seg = tag
            else:
                seg = ("%s %s" % (val_txt, tag)) if val_txt else tag
        parts.append(before)
        parts.append(seg)
        last = m.end()
    parts.append(src[last:])
    out = "".join(parts)
    return out, rows, bad, mismatches, warnings


TAGFIX_SYSTEM = """你只做一件事：给缺来源的技术断言**配标签**。
只输出 JSON，不要解释、不要重写文档：
{"fixes":[{"line":"该行原文开头 20 字","tag":"[EXT:出处]"}]}

标签只有四种，选最贴切的一种：
· [K-xxx]        —— 命中了知识库条目（用下面给出的 id）
· [CALC:name]    —— 该行是算式，应由计算器算（用下面给出的计算器名，**必须带参数**）
· [EXT:标准号/书名/datasheet/网址] —— 有真实外部依据
· [EXT:经验，无标准依据]            —— **确实没有出处就老实这么写**

规则：
1. **不许编造**标准号、书名、页码。编了会被另一个模型复核出来。
2. 判断类结论（"我建议选 X"）标 [我定]，不需要文献。
3. line 必须是原文里真实存在的一小段，否则匹配不上、这条就白费了。
"""


def apply_tags(md: str, fixes: List[Dict]) -> tuple:
    """把模型给的标签**原位追加**到对应行尾。

    ★ 为什么不让它重写全文：重写会顺手改掉数字和结论（实测过），
      而"只追加标签"是可验证的 —— 改完逐行比对，除标签外一字未动。
    """
    lines = (md or "").splitlines()
    applied, missed = 0, []
    for f in fixes or []:
        key = (f.get("line") or "").strip()[:20]
        tag = (f.get("tag") or "").strip()
        if not key or not tag.startswith("[") or len(tag) > 90:
            continue
        for i, l in enumerate(lines):
            if key in l and not cite.TAG_RE.search(l):
                lines[i] = l.rstrip() + " " + tag
                applied += 1
                break
        else:
            missed.append(key)
    return "\n".join(lines), applied, missed


def _calc_catalog() -> List[str]:
    """把计算器清单写进 prompt。

    ★ 2026-12-08 踩坑：原来是"用 1.0 把所有参数试跑一遍拿公式"，
      新增的 led_series_resistor_ohm 要求 v_supply > v_f，
      于是 (1.0,1.0,1.0) 直接抛 ValueError → **整个 prompt 构造 500**。
      教训：**给函数做自检探针，不能用同一组哑值打天下**。
      现在按顺序试几组探针，全失败也照样把函数名列出来（降级但不崩）。
    """
    calcs = []
    for name, fn in sorted(calc.ALL.items()):
        npos = fn.__code__.co_argcount - len(fn.__defaults__ or ())
        nall = fn.__code__.co_argcount
        r = None
        for probe in ((1.0,) * nall,
                      (5.0, 2.0, 10.0) + (1.0,) * (nall - 3),
                      (10.0, 1.0, 100.0) + (4.3, 0.035, 0.5, 1.0) * 2):
            try:
                r = fn(*probe[:nall])
                break
            except Exception:                             # noqa: BLE001
                continue
        if r:
            # ★ 必须给**参数签名**：只给公式，模型会猜"iout 是安培还是毫安"
            #   （实测把 300mA 传成 0.3，结温算成 40℃ 而不是 70.6℃）
            _sig = ", ".join(p.name for p in inspect.signature(fn).parameters.values())
            calcs.append("- %s(%s)：%s（前提：%s）"
                         % (name, _sig, r["formula"], "；".join(r["assumptions"][:2])))
        else:
            doc = (fn.__doc__ or "").strip().splitlines()[0] if fn.__doc__ else name
            calcs.append("- %s：%s（必填参数 %d 个；前提见函数说明）" % (name, doc, npos))
    return calcs


def _system_prompt() -> str:
    """★ 2026-12-07 调整（用户要求）：
       只预先提供三样工具；**结构与文风不限制**，按用户习惯来。
       唯一保留的硬约束是"可追溯" —— 因为没有来源的数字就是幻觉，那不是风格问题。
    """
    calcs = _calc_catalog()
    return (
        "你是硬件设计指导专家，正在给用户做原理图设计指导。\n\n"
        + HOUSE_RULES + "\n" + SELF_CHECK + "\n" + TOOL_GAP_RULE + "\n"
        "**预置三样工具**（优先用它们）：\n"
        "· 知识库条目（id / 出处 / 适用条件）\n"
        "· 经验库（K-LESSON-*，实际踩过的坑）\n"
        "· 计算器（公式 + 前提，数字必须由它算出）\n\n"
        "**但不限于这三样**：\n"
        "· 可以用你的通用知识、行业惯例、外部资料、别人的设计灵感；\n"
        "· 可以提出'这里应该有个工具/脚本'，并说明它该算什么（优化模型会去造）；\n"
        "· 用户的奇思妙想优先于你的套路 —— 先接住，再评估可行性与代价。\n\n"
        "**唯一的硬约束**：任何数字或技术断言必须能追溯：\n"
        "· 内部来源 → [K-xxx] / [CALC:name]\n"
        "· 外部/通用知识 → [EXT:来源名或链路]，并在句末说明'未在本机校验'\n"
        "除此之外**不限制**：结构、篇幅、语气、要不要表格、要不要分节 —— 你自己判断，"
        "以「用户偏好」和这次需求的复杂度为准。简单需求就短，复杂需求才分节。\n"
        "缺关键参数时先问（或标为待确认），**绝不编数字**。\n\n"
        "★★ 计算器**必须真调用**，不许心算。写法：把参数写进方括号，后端会真的执行并把结果填回去：\n"
        "    线宽取 [CALC:trace_width_ipc2221(current_a=1.0, delta_t_c=10)]\n"
        "  后端会把它替换成 `0.51 mm [CALC:trace_width_ipc2221]`。\n"
        "  ✗ 禁止写成 `150mA × 25s = 1.04 mAh` 这种自己算的等式 —— 那叫心算，会算错且无法追溯。\n"
        "  ✗✗ **最严重**：不许只写 `[CALC:charge_mAh]` 这样的裸标签 —— 没有参数就没有执行，\n"
        "     后端会把它判为「挂了名头但没算」，比心算还糟（看着合规）。\n"
        "  ✓ 要写就写 `单次电荷量 [CALC:charge_mAh(current_ma=150, seconds=30)]`，数字由计算器给。\n"
        "  参数名不必背签名，但**顺序要对**：写不准时后端按位置回填。\n\n"
        "★★ 干活中途必须让用户拍板时，**不要替他假设答案**，写：\n"
        "    〔问用户：散热方案选哪个｜加铜皮｜换封装｜降额运行〕\n"
        "  后端会把它变成一张卡片弹给用户，用户答完你再继续。\n\n"
        "可用计算器（名字 + 公式 + 前提）：\n" + "\n".join(calcs)
    )


def _ask_headline(md: str, c, calc_rows: List[Dict]) -> str:
    """一句话概括这次出稿 —— **失败原因必须写出来**，不许只报"引用 100%"。

    ★ 2026-12-10 实测踩到：文档里写了 `[CALC:thermal_via]`（这支计算器不存在），
      闸门正确判 ok=False，但日志只显示"引用 100%"，用户完全看不出为什么没过。
    """
    base = "出稿 %d 字 · 引用 %d%% · 计算器 %d 次" % (
        len(md), round((c.ratio or 0) * 100), len(calc_rows))
    why = []
    if getattr(c, "unknown", None):
        why.append("引用了不存在的来源 %d 处（%s）"
                   % (len(c.unknown), "、".join(c.unknown[:2])))
    if getattr(c, "unexecuted", None):
        why.append("%d 处挂了计算器名头但没执行" % len(c.unexecuted))
    if (c.ratio or 0) < 0.85:
        why.append("引用率未达标")
    return base + (" · ⚠ " + "；".join(why) if why else " · ✔")


def _leave_guide_traces(task_id: str, message: str, slots: Dict[str, str],
                        md: str) -> Dict[str, Any]:
    """指导模型干完，按契约留下 spec + decision。

    ★ 这里只写"下游需要的"，不写"我查了几条知识库" —— 那是日志，不是信息素。
    """
    if not task_id:
        return {}
    try:
        # spec：已拍板的参数（这才是执行模型能直接用的东西）
        specs = {k: v for k, v in (slots or {}).items() if not k.startswith("_")}
        # decision：文档里 [我定] 的那些行 —— 谁定的、凭什么
        decisions = [l.strip().lstrip("-*#> ").strip()[:200]
                     for l in (md or "").splitlines() if "[我定]" in l][:8]
        # open_risks：文档里明说给不出的
        risks = [l.strip()[:160] for l in (md or "").splitlines()
                 if "未覆盖" in l or "无依据" in l][:5]
        spec_it = pheromone.leave(
            task_id, "guide", "spec",
            {"specs": specs, "open_risks": risks,
             "doc_chars": len(md or ""), "requirement": message[:200]},
            summary="规格：%s" % ("、".join("%s=%s" % (k, v) for k, v in list(specs.items())[:4])
                                or "（无已定参数）"),
            confidence=0.95 if not risks else 0.7)
        if decisions:
            pheromone.leave(task_id, "guide", "decision",
                            {"decisions": decisions},
                            summary="AI 自己拍的板 %d 条" % len(decisions),
                            deps=[spec_it["id"]], confidence=0.8)
        return {"spec": spec_it["id"], "n_decisions": len(decisions)}
    except Exception as e:                                # noqa: BLE001
        return {"error": "%s: %s" % (type(e).__name__, str(e)[:120])}


def _user_prompt(req: str, slots: Dict[str, str], entries: List[Dict],
                 web: Optional[Dict[str, Any]] = None, task_id: str = "") -> str:
    lines = ["用户需求：%s" % req, "", "已确认参数："]
    _auth = bool(slots.get("_authorize"))
    if slots:
        for k, v in slots.items():
            if k.startswith("_"):
                continue
            lines.append("- %s = %s" % (k, v))
    else:
        lines.append("（无）")
    if _auth:
        lines += ["", "★★ 用户已授权：**未定的事由你决定**。",
                  "   · 不许再问、不许写「待你确认」，直接给出你的选择；",
                  "   · 每个你替用户定的项，后面标 **[我定]** 并给一句依据（为什么这么定、代价是什么）；",
                  "   · 如果你定的方案有风险，写清楚「若实际情况是 X，则要改成 Y」。"]
    else:
        lines += ["", "★ 参数已拍板 —— **正文里不许再出现「待确认/待定/需要你提供」**。",
                  "   确实无法从已给条件推出的，写进文末「## 未覆盖范围」，说明为什么给不出，"
                  "而不是把决定权丢回给用户。"]
    lines += ["", "可引用的知识条目（只能引用这些 id）："]
    for e in entries:
        ev = e.get("evidence") or {}
        lines.append("- [%s] %s｜%s｜适用：%s｜依据：%s %s（可信度 %s）"
                     % (e["id"], e["title"], e["claim"], e["when"],
                        ev.get("source"), ev.get("locator"), ev.get("confidence")))
    if web and web.get("results"):
        lines += ["", "外部资料（联网检索，可引用为 [EXT:url]，注意标注'未在本机校验'）："]
        for i, it in enumerate(web["results"][:5], 1):
            lines.append("%d. %s —— %s\n   摘要：%s" %
                         (i, it["title"], it["url"], it["summary"] or it["snippet"]))
    mem = memory.context("guide", req, limit=6)
    if mem:
        lines += ["", mem]
    if task_id:
        ph = pheromone.digest(task_id, "guide")
        if ph:
            lines += ["", ph]
    lines += ["", "请按你自己的判断组织输出（结构、篇幅随需求与用户偏好）。"]
    return "\n".join(lines)


# ───────────────────────────── 业务流程 ─────────────────────────────

# 文档里出现这些词 = 还有事没拍板。指导文件是**给执行模型干活用的**，
# 带着"待你确认"交出去，等于把决策推回给人（违反分工原则）。
PENDING_RE = re.compile(r"(待确认|待定|待你|请你?拍板|请你?确认|需要你确认|你说了算"
                        r"|待回填|尚未确定|未确定|还没定|未定|TBD|需要你提供|待实测"
                        r"|请你提供|由你决定|看你要|必须你确认|必须你定|由你拍板|等你确认)")


# ★ 第二类"没定"：不是缺信息，而是**摆了几个方案让人选**。
#   这类不算 AI 失职（取舍本来就该人定），但文档因此不是终稿，必须问。
CHOICE_RE = re.compile(r"(任选其一|三选一|二选一|几选一|可选方向|请选择|你来选|"
                       r"方案\s*[A-Ca-c]\s*[/／、]|两种方案|三种方案|取舍由你)")


def pending_items(md: str) -> List[str]:
    """扫出文档里"还没拍板"的地方。问句不算（那是正当的追问）。

    ★ 长度阈值取 5，不取 8 —— 中文 7 个字（"电池容量待确认"）信息量已经足够，
      阈值定 8 会把它整条滤掉。这是"按英文长度直觉设阈值"的典型错误。
    ★ 否定式不算：模型写「不是"待确认"，是设计决策」时不该被**缺信息**规则抓，
      但如果它后面摆了方案让人选，那就是 CHOICE 类 —— 仍然要问。
    ★ 代码块整块跳过：附录 JSON 里的 `"open_questions"` 是给机器的，
      不扫（否则同一条会报两遍，一遍在正文一遍在 JSON 字符串里）。
    """
    NEG = ("不是", "并非", "而非", "不等于", "不算", "无需", "不用", "不需要")
    NEG_AFTER = ("不是设计缺口", "不是缺口", "不算缺口", "这是选型动作", "不是待确认",
                 "不是待定", "无需你", "不需要你", "不用你")
    out: List[str] = []
    in_fence = False
    for l in (md or "").splitlines():
        if l.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        s = l.strip().lstrip("-*#> ").strip()
        s = re.sub(r"\*\*|`|^\|+|\|+$", "", s).strip()
        if len(s) < 5:
            continue
        if s.endswith(("？", "?")):
            continue
        if any(n in s for n in NEG_AFTER):      # 整句在否认"有缺口"
            continue
        if CHOICE_RE.search(s):                # 摆了方案让人选 —— 无论措辞如何都算没定
            out.append(s[:180])
            continue
        m = PENDING_RE.search(s)
        if not m:
            continue
        # 命中词前面 6 个字里有否定词 ⇒ 模型是在**否认**"待确认"，不是在留尾巴
        if any(n in s[max(0, m.start() - 6):m.start()] for n in NEG):
            continue
        out.append(s[:180])
    return out


def _pend_to_questions(pend: List[str]) -> List[Dict]:
    """把"待拍板"的句子变成可点选的追问，让用户一次点完。"""
    qs = []
    for i, line in enumerate(pend[:12]):
        # 取第一句做标题：优先按句号/分号切（冒号常是"结论："这种引导词，切了就剩俩字）
        parts = re.split(r"[。；;]", line)
        head = parts[0].strip() if len(parts[0].strip()) >= 10 else line.strip()
        head = re.sub(r"^(结论|注意|提醒|小结|补充|建议)[:：]\s*", "", head)
        head = head[:60]
        is_choice = bool(CHOICE_RE.search(line))
        qs.append({
            "k": "pend%d" % i,
            "name": head[:40],
            "q": ("这是个取舍，得你定：%s" if is_choice else "这一项还没定：%s —— 怎么定？")
                 % head,
            "why": ("取舍是人的事（成本/散热/工期怎么排），AI 不该替你选；"
                    if is_choice else
                    "不定下来，执行模型会自己猜；猜错了要在实物上返工。"),
            "impact": "影响选型与后续所有计算",
            "ref": "出自本次草稿（待拍板项）",
            "opts": ["按你的建议定，并标 [我定] + 给依据",
                     "我来指定具体值（在补充框里写）",
                     "这项不需要，删掉"],
            "gate": "",
        })
    return qs


def ask(message: str, slots: Dict[str, str], model: str = "",
        thinking: bool = False, round_no: int = 1, task_id: str = "") -> Dict:
    _reset_calls()
    t_all = time.time()
    stages: List[Dict] = []
    # ★ 界面走的是 /api/ask（不是 /api/cycle），这里不建板子的话左栏任务列表永远是空的。
    #   一次对话 = 一个任务板；带了 task_id 就续用（追问/返修都是同一个任务）。
    task_id = task_id or pheromone.new_task(message)
    # 用户授权 AI 自己定（"你定吧/按你建议"）—— 此时不许再问，全部标 [我定]
    _authorized = bool(slots.get("_authorize"))

    t = time.time()
    entries = kb.search(message, 6)
    _add_call(kind="tool", name="检索知识库", tool="kb.search",
              ms=int((time.time() - t) * 1000),
              detail={"命中": len(entries),
                      "条目": [e["id"] for e in entries],
                      "标题": [e["title"][:24] for e in entries]})
    stages.append(_stage("检索知识库", t, n=len(entries)))

    # 知识库覆盖弱时自动联网补资料。
    # 判据不是"最高分"，而是**覆盖广度**：≥3 分的条目少于 3 条 = 撑不住这个需求。
    # （实测：继电器需求 top=9 分，但只有 2 条够分 —— 只看最高分会误判成"已覆盖"）
    web: Optional[Dict[str, Any]] = None
    _strong = [e for e in entries if (e.get("_score") or 0) >= 3]
    _top = (entries[0].get("_score") or 0) if entries else 0
    if _top < 8 or len(_strong) < 3:
        t = time.time()
        # 两条查询：① 需求原话（找同类板）② 命中的知识条目标题（找原理级资料）
        # 单靠需求原话只会搜到商品页；加上技术词才搜得到应用笔记
        _qs = ["%s 参考电路 原理图" % message[:60]]
        if entries:
            _qs.append("%s 应用笔记 设计要点" % entries[0]["title"][:50])
        _merged, _seen = [], set()
        for _q in _qs:
            _r = web_search(_q, 5)
            for it in (_r.get("results") or []):
                if it["url"] in _seen:
                    continue
                _seen.add(it["url"]); _merged.append(it)
        web = {"ok": bool(_merged), "results": _rank_web(_merged)[:6],
               "error": "" if _merged else "no results"}
        stages.append(_stage("联网检索" if web.get("ok") else "联网检索（失败，跳过）",
                             t, n=len(web.get("results") or []),
                             err=(web.get("error") or "")[:60]))
        if not web.get("ok"):
            web = None

    t = time.time()
    d = reuse.plan(message)
    _add_call(kind="tool", name="查复用", tool="reuse.plan",
              ms=int((time.time() - t) * 1000),
              detail={"结论": d.verdict,
                      "候选": [(c["id"], c["name"]) for c in d.candidates[:3]]})
    stages.append(_stage("查复用（不重复造轮子）", t, verdict=d.verdict))

    t = time.time()
    # ★ 2026-12-07 修复：这里以前用**固定 5 槽位**判断"还缺什么"，
    #   而追问是模型动态生成的（key 是 coil_spec/input_level…），
    #   永远匹配不上 => 用户答完照样被固定清单打回来。这就是"确认后又跳回模板"的根因。
    #   现在的规则：只要用户带来任何已确认项，就直接出文档；
    #   一项都没有时，交给 clarify() 动态问（不再用固定清单）。
    if not slots:
        c = clarify(message, model)
        c["stages"] = stages + (c.get("stages") or [])
        c["kb_hits"] = [{"id": e["id"], "title": e["title"]} for e in entries]
        c["reuse"] = d.as_dict()
        c["elapsed_ms"] = int((time.time() - t_all) * 1000)
        return c
    stages.append(_stage("确认项已齐（跳过追问）", t, n=len(slots)))

    t = time.time()
    md, used, err = _llm(_system_prompt(),
                         _user_prompt(message, slots, entries, web, task_id),
                         timeout=300, model=model, thinking=thinking, max_tokens=8192)
    if err and ("TRUNCATED" in (err or "") or "EMPTY_CONTENT" in (err or "")):
        # 思考把预算吃光 ⇒ 关掉思考再来一次，别让"被腰斩的文档"或"降级模板"冒充成果
        md, used2, err2 = _llm(_system_prompt(),
                               _user_prompt(message, slots, entries, web, task_id),
                               timeout=300, model=model, thinking=False, max_tokens=8192)
        err = err2 or ""
        used = used2 or used
        stages.append(_stage("截断/空内容 → 关思考重试", t, ok=not err, error=err))
    stages.append(_stage("模型组织" if not err else "模型不可用，降级为规则拼装",
                         t, model=used or "-", error=err or ""))

    if err:
        md = _fallback_md(message, slots, entries)
        return {"kind": "doc", "md": md, "model": "", "llm_error": err,
                "cite": {"ok": None}, "stages": stages,
                "elapsed_ms": int((time.time() - t_all) * 1000), "thinking": False}

    # ★★ 计算器真执行：把 [CALC:name(参数=值)] 跑成真数字，再回填进文档。
    #   这是"数字必须由计算器算出"从口号变成可验证事实的唯一办法。
    t = time.time()
    md, calc_rows, calc_bad, calc_mism, calc_warn = calc_fill(md)
    stages.append(_stage("计算器执行" if calc_rows else "计算器（本次未调用）", t,
                         n=len(calc_rows), failed=len(calc_bad),
                         detail=[{"calc": r["calc"], "value": "%s %s" % (r["value"], r["unit"])}
                                 for r in calc_rows[:8]]))

    t = time.time()
    _executed = {r["calc"] for r in calc_rows}
    c = cite.check(md, min_ratio=0.85, executed=_executed)
    if not c.ok or not c.detail().get("calc_ok", True):
        # ★ 2026-12-08 改：不再让模型"重写全文补标签"（它会顺手改数字和结论）。
        #   现在只让它做**分类**：哪一行配哪个标签，后端原位追加，正文一字不动。
        _un = "\n".join("- " + x.strip()[:110] for x in c.unsourced_lines[:15]) or "（无）"
        _kb_ids = "、".join(e["id"] for e in entries[:8]) or "（本次无命中）"
        _calc_ids = "、".join(sorted(calc.ALL)[:20])
        fix = ("这份文档有 %d 处技术断言没有来源，另有 %d 行是心算算式，"
               "%d 处挂了计算器名头但没执行。\n\n"
               "**只给下面这些行配标签**（不要重写文档）：\n%s\n\n"
               "可用知识库 id：%s\n可用计算器：%s\n\n"
               "心算算式（改写成带参数的调用）：\n%s\n"
               % (len(c.unsourced_lines), len(c.mental_math), len(c.unexecuted), _un,
                  _kb_ids, _calc_ids,
                  "\n".join("- " + x.strip()[:110] for x in c.mental_math[:8]) or "（无）"))
        _fix_out, _fmodel, _ferr = _llm(TAGFIX_SYSTEM, fix, timeout=240, max_tokens=2048)
        if not _ferr:
            _fd = _parse_json_loose(_fix_out) or {}
            md2, _n_applied, _missed = apply_tags(md, _fd.get("fixes") or [])
            # 心算行：模型说要用某计算器，就在行尾补 [CALC:name]（参数由它给）
            md2, rows2, bad2, mism2, warn2 = calc_fill(md2)
            calc_rows += rows2
            calc_bad += bad2
            calc_mism += mism2
            calc_warn += warn2
            c2 = cite.check(md2, min_ratio=0.85, executed={r["calc"] for r in calc_rows})
            stages.append(_stage("补标签（只追加，不改正文）", t,
                                 applied=_n_applied, missed=len(_missed),
                                 ratio_before=round(c.ratio, 2),
                                 ratio_after=round(c2.ratio, 2)))
            if c2.ratio >= c.ratio:
                md, c = md2, c2
    # ★ 模型想用但没有的计算器 = 工具缺口，按分工交给优化模型去造（不是卡住交付）
    if calc_bad:
        try:
            seen = []
            for b in calc_bad:
                if b["calc"] not in seen:
                    seen.append(b["calc"])
            memory.append("optimizer", "gap", "缺计算器：%s" % "、".join(seen[:4]),
                          json.dumps(calc_bad[:4], ensure_ascii=False)[:300],
                          tags=["calc-gap"] + seen[:4])
        except Exception:                                 # noqa: BLE001
            pass
    # ★ 工具自举：模型主动申报的缺口（〔缺工具：名字｜公式｜参数｜为什么〕）
    try:
        _n_gap = toolsmith.record_gaps(md)
        if _n_gap:
            stages.append(_stage("记录工具缺口（报给优化模型）", time.time(), n=_n_gap))
    except Exception:                                     # noqa: BLE001
        _n_gap = 0
    stages.append(_stage("引用校验", t, ok=c.ok, ratio=c.ratio, tags=len(c.tags)))
    if not c.ok:
        # 证据不足通常不是模型的错，而是**知识库没覆盖这个领域**。
        # 按用户定的分工：这类"缺东西"交给优化模型去补，不要卡住交付。
        try:
            memory.append("optimizer", "gap", "知识库未覆盖", message[:80],
                          tags=["kb-gap"] + list(slots)[:4])
        except Exception:                                 # noqa: BLE001
            pass

    try:
        memory.append("guide", "decision", "已确认参数", json.dumps(slots, ensure_ascii=False),
                      tags=list(slots)[:6])
        memory.append("guide", "result", "产出文档", md[:300], tags=["doc"])
        memory.append("checker", "result", "引用校验", "ok=%s ratio=%s" % (c.ok, round(c.ratio, 2)),
                      tags=["cite"])
    except Exception:                                     # noqa: BLE001
        pass
    # ★ 双读者：同一份文件，给人看的是正文；给执行模型看的是这个结构化附录
    _pend_final = pending_items(md)          # 追加附录前先扫，附录里的提问不算"没拍板"
    try:
        appendix = {
            "goal": message,
            "specs": slots,
            "must_check": ["ERC=0", "组件重叠=0", "每条网标号数=引脚数",
                           "原生 DRC=0", "控阻抗线：解析与场求解差<5%"],
            "kb_refs": [e["id"] for e in entries],
            "open_questions": [q.get("q") for q in
                               (missing_slots(message, slots) if not slots else [])],
            "pending_decisions": _pend_final,
            "next_actions": ["按 specs 选型", "画原理图并过 ERC",
                             "布局后跑原生 DRC", "叠层与阻抗双算", "导出制造包"],
        }
        md = md.rstrip() + "\n\n## 附录：给执行模型的结构化摘要\n\n```json\n" \
             + json.dumps(appendix, ensure_ascii=False, indent=1) + "\n```\n"
    except Exception:                                     # noqa: BLE001
        pass

    # ★ 出稿闸门：文档里若还有"待拍板"，不许当成品交付。
    #   指导文件是给执行模型干活用的；带着"待你确认"交出去 = 把决策推回给人。
    #   转成第二轮追问（草稿一起带回去，不浪费），答完再定稿。最多 2 轮，避免死循环。
    #   ★ 必须在**追加附录之前**扫 —— 附录里的 open_questions 是正当的提问，不该被算成"没拍板"。
    pend = _pend_final
    if pend and not _authorized and round_no <= 2:
        stages.append(_stage("出稿闸门：发现 %d 项未拍板 → 转追问" % len(pend), time.time()))
        _u = _total_usage()
        _record("ask", int((time.time() - t_all) * 1000), True,
                _u.get("total_tokens") or 0, _u.get("cost_cny") or 0.0, model=used,
                task_id=task_id, role="guide",
                headline="转追问 %d 条（草稿 %d 字）" % (len(pend), len(md)))
        return {"kind": "ask", "questions": _pend_to_questions(pend),
                "dynamic": True, "fallback": False,
                "reason": "还有 %d 项没拍板 —— 先定完再出终稿，别让执行模型自己猜。" % len(pend),
                "draft": md, "model": used, "usage": _u, "task_id": task_id,
                "cite": c.detail(), "stages": stages, "calls": list(CALLS),
                "round": round_no,
                "elapsed_ms": int((time.time() - t_all) * 1000)}

    _u = _total_usage()
    _record("ask", int((time.time() - t_all) * 1000), True,
            _u.get("total_tokens") or 0, _u.get("cost_cny") or 0.0,
            cite_ok=c.ok, model=used, task_id=task_id, role="guide",
            headline=_ask_headline(md, c, calc_rows))
    # ★ 模型主动要用户拍板 → 变成待答卡片（前端会弹出来）
    _n_ask = _leave_user_asks(task_id, "guide", md)
    if _n_ask:
        stages.append(_stage("等你回答（%d 个问题）" % _n_ask, time.time(), n=_n_ask))
    # ★ 交接：按契约留下 spec + decision（下游只读这些，不读我的思考过程）
    _left = _leave_guide_traces(task_id, message, slots, md)
    if _left and "spec" in _left:
        stages.append(_stage("留信息素（spec/decision）", time.time(),
                             spec=_left.get("spec"),
                             decisions=_left.get("n_decisions", 0)))
    return {"kind": "doc", "md": md, "model": used, "usage": _u,
            "cite": c.detail(), "kb_gap": not c.ok, "stages": stages, "calls": list(CALLS),
            "calc": {"executed": calc_rows, "failed": calc_bad,
                     "mismatch": calc_mism, "sanity": calc_warn},
            "pending": pend, "is_draft": bool(pend), "task_id": task_id,
            "pheromone": _left,
            "web": [{"title": w["title"], "url": w["url"]} for w in ((web or {}).get("results") or [])][:5],
            "elapsed_ms": int((time.time() - t_all) * 1000), "thinking": True}


def _fallback_md(req: str, slots: Dict[str, str], entries: List[Dict]) -> str:
    """没有 key 时的降级：仍然用知识库条目拼，不编内容。"""
    out = ["# 原理图设计指导文件（降级模式：未接模型）", "", "> 需求：%s" % req, ""]
    out += ["## 一、需求与规格", ""]
    for k in ("layers", "current", "supply", "size", "hs"):
        out.append("- %s：%s" % (k, slots.get(k, "未确认")))
    out += ["", "## 二、分模块原理图要点", ""]
    for e in entries:
        out.append("- %s [%s]" % (e["claim"], e["id"]))
    out += ["", "## 三、PCB Layout 注意事项", "",
            "### 3.1 阻抗控制 / 3.2 信号干扰 / 3.3 回流路径", "",
            "（降级模式不做展开；请配置 DEEPSEEK_API_KEY 以获得完整文档）", "",
            "## 四、检查表", "", "- [ ] ERC 0；- [ ] 重叠 0；- [ ] 每条网标号数一致", "",
            "## 五、待确认与不包含", "", "- 见第一节未确认项"]
    return "\n".join(out)


# ───────────────────────────── HTTP ─────────────────────────────

class Handler(BaseHTTPRequestHandler):
    server_version = "ForgeServe/0.3"

    def log_message(self, fmt, *args):        # 安静一点
        pass

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _file(self, path: Path):
        if not path.is_file():
            self._json({"error": "not found", "path": str(path)}, 404)
            return
        data = path.read_bytes()
        ctype = "text/html; charset=utf-8" if path.suffix == ".html" else "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"):
            self._file(WEB / "index.html")
        elif p == "/api/health":
            self._json({"ok": True, "kb": len(kb.load()), "calc": len(calc.ALL),
                        "llm_key": bool(_env("DEEPSEEK_API_KEY")),
                        "slots": len(SLOTS)})
        elif p == "/api/models":
            self._json({"models": all_models(), "roles": pick_role_models(),
                        "llm_key": any(m["has_key"] for m in all_models())})
        elif p == "/api/slots":
            self._json({"slots": SLOTS})
        elif p == "/api/watch":
            self._json({"running": WATCH["running"], "interval": WATCH["interval"],
                        "ticks": WATCH["ticks"], "metrics": watch_metrics(50),
                        "alerts": WATCH["alerts"][-10:]})
        elif p == "/api/memory":
            role = "guide"
            if "role=" in self.path:
                role = self.path.split("role=", 1)[1].split("&")[0]
            self._json({"stats": memory.stats(), "role": role,
                        "recent": memory.recent(role, 6), "pref": memory.user_all()})
        elif p == "/api/kb":
            q = urllib.request.unquote(self.path.split("q=", 1)[1]) if "q=" in self.path else ""
            self._json({"query": q, "hits": kb.search(q, 5)})
        elif p == "/api/tools/gaps":
            # 工具自举：还没造出来的计算器
            self._json({"gaps": toolsmith.pending(),
                        "calc_total": len(calc.ALL),
                        "auto": sorted(getattr(calc, "EXTRA_NAMES", set()) or set())})
        elif p == "/api/roles":
            # 对话框里的角色选择器用这个
            self._json(roles_payload())
        elif p == "/api/pheromone":
            # 信息素板：任务列表 / 某任务的板子 / 契约状态
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            tid = ""
            for kv in q.split("&"):
                if kv.startswith("task="):
                    tid = urllib.request.unquote(kv.split("=", 1)[1])
            if tid:
                self._json({"task_id": tid, "board": pheromone.board(tid, include_pending=True),
                            "stats": pheromone.stats(tid),
                            "digest": {r: pheromone.digest(tid, r) for r in pheromone.ROLES}})
            else:
                self._json({"tasks": pheromone.task_index(30),
                            "latest": pheromone.stats(tids[0]) if (tids := pheromone.tasks()) else None})
        elif p == "/api/providers":
            # BYOK：给"我的 API Key"面板用
            out = []
            for pv in PROVIDERS:
                out.append({
                    "id": pv["id"], "name": pv["name"], "base": pv["base"],
                    "has_server_key": bool(_env(pv["env"])),
                    "env": pv["env"],
                    "models": [{"id": m["id"], "label": m["label"],
                                "free": bool(m.get("free")),
                                "price": m.get("price_cny")} for m in pv["models"]],
                })
            self._json({
                "providers": out,
                "custom": {"id": "custom", "name": "自定义（任何 OpenAI 兼容接口）",
                           "need_base": True,
                           "example_base": "https://api.openai.com/v1",
                           "note": "只要对方兼容 /chat/completions 就能用；"
                                   "base 填到 /v1 为止，不要带 /chat/completions"},
                "byok_note": "Key 只存在你的浏览器（localStorage），"
                             "随请求发给本地服务，服务端**不落盘**；"
                             "关掉页面/清缓存就没了。",
            })
        elif p == "/api/clientlog":
            self._json({"log": client_log_tail(60)})
        elif p == "/api/perms":
            self._json(get_perms())
        elif p == "/api/trace":
            # ★ 实时思考流：前端每 800ms 拉一次，看模型"此刻在干什么"
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            tid = ""
            for kv in q.split("&"):
                if kv.startswith("task="):
                    tid = urllib.request.unquote(kv.split("=", 1)[1])
            self._json(trace_of(tid))
        elif p == "/api/workspaces":
            # 按项目目录隔离的工作空间 + 各自的会话列表（对齐 DSH 的 workspace.json）
            self._json({"workspaces": session_store.list_workspaces()})
        elif p == "/api/session/history":
            # ★ 聊天记录的真相源在服务端，不在浏览器本地
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            params = {}
            for kv in q.split("&"):
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    params[k] = urllib.request.unquote(v)
            sid = params.get("task") or params.get("session") or ""
            role = params.get("role") or "guide"
            wid = (params.get("workspace") or session_store.workspace_of_session(sid)
                   or (session_store.workspace_id(str(ROOT)) if sid else ""))
            self._json({
                "session": sid, "workspace": wid, "role": role,
                "messages": session_store.rebuild_context(sid, role, wid=wid) if sid else [],
                "surface": session_store.project_surface(sid, role, wid=wid) if sid else [],
                "context": session_store.context_size(
                    sid, role, wid, window=session_store.get_window(wid)) if sid else {},
                "window": session_store.get_window(wid) if wid else "300k",
                "windows": list(session_store.WINDOWS),
                "events": len(session_store.load_events(sid, wid=wid)) if sid else 0,
            })
        elif p == "/api/log":
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            tid = ""
            for kv in q.split("&"):
                if kv.startswith("task="):
                    tid = urllib.request.unquote(kv.split("=", 1)[1])
            if not tid:
                ts = pheromone.tasks()
                tid = ts[0] if ts else ""
            self._json(log_for(tid) if tid else {"roles": [], "pending": []})
        elif p == "/api/registry":
            self._json(registry_payload())
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        route = self.path.split("?")[0]
        if route not in ("/api/ask", "/api/round", "/api/clarify", "/api/pref", "/api/discuss",
                         "/api/audit", "/api/optimize",
                         "/api/tools/draft", "/api/tools/install", "/api/cycle",
                         "/api/pheromone/approve", "/api/pheromone/consult",
                   "/api/pheromone/answer",
                         "/api/pheromone/answer",
                         "/api/pheromone/reply", "/api/pheromone/revoke",
                         "/api/clientlog",
                         "/api/clientlog",
                   "/api/tasks/new", "/api/tasks/workspace", "/api/tasks/del",
                         "/api/tasks/open", "/api/pickfolder", "/api/perms", "/api/pickfolder",
                         "/api/registry/upsert",
                         "/api/registry/toggle", "/api/registry/probe", "/api/keytest",
                         "/api/watch/start", "/api/watch/stop", "/api/watch/report",
                         "/api/session/compact", "/api/session/answer",
                         "/api/session/window"):
            self._json({"error": "not found"}, 404)
            return
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:                                     # noqa: BLE001
            self._json({"error": "bad json"}, 400)
            return
        # ★ BYOK：把用户自带的 key 放进线程局部，整条链（ask→audit→optimize）都能用
        try:
            set_conn(body.get("conn") or None)
        except Exception:                                 # noqa: BLE001
            pass
        msg = (body.get("message") or "").strip()
        # optimize 不需要用户消息（它看的是运行数据）；其余接口必须有
        _NO_MSG = ("/api/optimize", "/api/pref", "/api/tools/draft", "/api/tools/install",
                   "/api/pheromone/approve", "/api/pheromone/consult",
                   "/api/pheromone/answer",
                   "/api/pheromone/reply", "/api/pheromone/revoke",
                   "/api/clientlog",
                   "/api/tasks/new", "/api/tasks/workspace", "/api/tasks/del",
                   "/api/tasks/open", "/api/pickfolder", "/api/perms",
                   "/api/registry/upsert", "/api/registry/toggle", "/api/registry/probe",
                   "/api/keytest",
                   "/api/watch/start", "/api/watch/stop", "/api/watch/report",
                   "/api/session/compact", "/api/session/answer",
                   "/api/session/window")
        if not msg and route not in _NO_MSG:
            self._json({"error": "empty message"}, 400)
            return
        try:
            mdl = body.get("model") or ""
            if route == "/api/pref":
                k = (body.get("key") or "").strip()
                v = (body.get("value") or "").strip()
                if not k:
                    self._json({"error": "key required"}, 400)
                else:
                    memory.user_set(k, v)
                    self._json({"ok": True, "pref": memory.user_all()})
                return
            if route == "/api/watch/start":
                self._json(watch_start(int(body.get("interval") or 300)))
                return
            if route == "/api/watch/stop":
                self._json(watch_stop())
                return
            if route == "/api/watch/report":
                self._json(daily_report())
                return
            if route == "/api/session/window":
                sid = body.get("task") or ""
                wid = (body.get("workspace") or session_store.workspace_of_session(sid)
                       or session_store.workspace_id(str(ROOT)))
                if body.get("window"):
                    self._json(session_store.set_window(wid, body["window"]))
                else:
                    self._json({"ok": True, "workspace": wid,
                                "window": session_store.get_window(wid),
                                "windows": list(session_store.WINDOWS)})
                return
            if route == "/api/session/answer":
                # ★ 用户点追问「确认」这一刻就留痕，不等下一轮请求。
                #   否则会话日志里只有"下一轮的请求"，看不到"用户回答了哪几问"。
                sid = body.get("task") or ""
                if not sid:
                    self._json({"ok": False, "error": "task required"}, 400)
                    return
                qa = body.get("qa") or []
                lines = ["【我确认的参数】"]
                for i, x in enumerate(qa, 1):
                    lines.append("%d. %s → %s" % (i, str(x.get("q") or "")[:100],
                                                 str(x.get("a") or "还没定")[:120]))
                _c = cur_session()
                _wid = body.get("workspace") or _c["wid"] or \
                    session_store.workspace_of_session(sid)
                set_session(sid, _wid, "user")
                session_store.append_event(
                    sid, "user/message",
                    {"content": "\n".join(lines), "source": "ask_answer",
                     "qa": qa[:20]},
                    surface=True, wid=_wid)
                self._json({"ok": True, "task": sid, "n": len(qa)})
                return
            if route == "/api/session/compact":
                sid = body.get("task") or body.get("session") or ""
                wid = body.get("workspace") or session_store.workspace_of_session(sid)
                summary = body.get("summary") or ""
                if not sid or not summary:
                    self._json({"ok": False, "error": "task 和 summary 必填"}, 400)
                else:
                    self._json(session_store.write_compaction(
                        sid, summary, model=body.get("model") or "", wid=wid,
                        window=body.get("window") or session_store.get_window(wid)))
                return
            if route == "/api/audit":
                self._json(audit(body.get("md") or "", body.get("message") or "",
                                 body.get("model") or "",
                                 cross=bool(body.get("cross", True)),
                                 cross_model=body.get("cross_model") or "",
                                 task_id=body.get("task") or ""))
                return
            if route == "/api/optimize":
                self._json(optimize(int(body.get("window") or 12), body.get("model") or "",
                                    task_id=body.get("task") or ""))
                return
            if route == "/api/clientlog":
                client_log_append(body.get("level") or "error",
                                  body.get("msg") or "",
                                  body.get("stack") or "",
                                  body.get("url") or "")
                self._json({"ok": True})
                return
            if route == "/api/pickfolder":
                self._json(pick_folder(body.get("prompt") or "选择工作空间"))
                return
            if route == "/api/clientlog":
                client_log_append(body.get("level") or "error",
                                  body.get("msg") or "",
                                  body.get("stack") or "",
                                  body.get("url") or "")
                self._json({"ok": True})
                return
            if route == "/api/pickfolder":
                self._json(pick_folder(body.get("prompt") or "选择工作空间"))
                return
            if route == "/api/tasks/new":
                # 新建任务：标题 + 工作空间（文件夹）→ **真的建出文件夹**
                _title = body.get("title") or body.get("requirement") or ""
                _root = body.get("workspace") or ""
                tid = pheromone.new_task(body.get("requirement") or "", _root, _title)
                ws = pheromone.ensure_workspace(tid, _title, _root)
                if ws.get("ok"):
                    pheromone.set_workspace(tid, ws["path"])
                self._json({"ok": True, "task_id": tid,
                            "meta": pheromone.meta(tid),
                            "workspace": ws})
                return
            if route == "/api/tasks/del":
                self._json(pheromone.del_task(body.get("task") or ""))
                return
            if route == "/api/tasks/open":
                _p = pheromone.meta(body.get("task") or "").get("workspace") or ""
                self._json(open_folder(_p))
                return
            if route == "/api/perms":
                self._json(set_perms(body.get("local_fs"), body.get("shell")))
                return
            if route == "/api/tasks/workspace":
                self._json(pheromone.set_workspace(body.get("task") or "",
                                                   body.get("workspace") or ""))
                return
            if route == "/api/keytest":
                self._json(keytest(body.get("provider") or "",
                                   body.get("key") or "",
                                   body.get("base") or "",
                                   body.get("model") or ""))
                return
            if route == "/api/pheromone/approve":
                self._json(pheromone.approve(body.get("task") or "",
                                             body.get("id") or "",
                                             ok=bool(body.get("ok", True))))
                return
            if route == "/api/pheromone/consult":
                try:
                    self._json(pheromone.consult(
                        body.get("task") or "", body.get("from") or "checker",
                        body.get("to") or "guide", body.get("question") or "",
                        body.get("why") or ""))
                except Exception as e:                    # noqa: BLE001
                    self._json({"ok": False, "error": str(e)[:150]}, 400)
                return
            if route == "/api/pheromone/answer":
                self._json(pheromone.answer(body.get("task") or "",
                                            body.get("id") or "",
                                            body.get("text") or ""))
                return
            if route == "/api/pheromone/reply":
                self._json(pheromone.reply(body.get("task") or "",
                                           body.get("from") or "guide",
                                           body.get("to_pid") or "",
                                           body.get("answer") or ""))
                return
            if route == "/api/pheromone/revoke":
                self._json(pheromone.revoke(body.get("task") or "",
                                            body.get("id") or "",
                                            body.get("why") or ""))
                return
            if route == "/api/registry/upsert":
                self._json(registry.upsert(body.get("tool") or {}))
                return
            if route == "/api/registry/toggle":
                self._json(registry.toggle(body.get("id") or "",
                                           bool(body.get("enabled", True))))
                return
            if route == "/api/registry/probe":
                t = next((x for x in registry.all_tools()
                          if x["id"] == (body.get("id") or "")), None)
                self._json(registry.probe(t) if t else {"ok": False, "error": "没有这个工具"})
                return
            if route == "/api/cycle":
                # ★ 一次跑完四模型（指导→检查→优化→造工具）—— 旧的固定流水线，保留兼容
                self._json(cycle(msg, body.get("slots") or {}, mdl,
                                 round_no=int(body.get("round") or 1),
                                 do_tool=bool(body.get("tool", True))))
                return
            if route == "/api/round":
                # ★ 四模型工作流入口：一次请求 = 四个模型各按职责走一圈。
                #   闲聊也走一圈 —— 四模型都收到，但按职责只有指导模型回话。
                _tid = body.get("task") or pheromone.new_task(msg)
                if not body.get("skip_route"):
                    _ri = route_intent(msg, has_task=bool(body.get("task")),
                                       awaiting=bool(body.get("awaiting")), model=mdl)
                    if _ri["intent"] in ("chat", "meta", "unclear"):
                        # ★ 闲聊回复也是"即将呈现给用户的内容" —— 同样过检查模型
                        _pc = publish_check(_tid, "chat_reply", _ri["reply"])
                        if _pc.get("ok") is False and _pc.get("error"):
                            _safe = _ri["reply"]          # 检查器不可用：放行但标 degraded
                            _pc["degraded"] = True
                        else:
                            _safe = (_ri["reply"] if _pc.get("verdict") == "pass"
                                     else "我先把这句过一遍检查再回你 —— 稍等。")
                        self._json(_WF.chat(_tid, _safe, intent=_ri["intent"],
                                            model=_ri.get("model") or "",
                                            usage=_ri.get("usage"), publish=_pc))
                        return
                self._json(run_round(
                    _tid, msg, slots=body.get("slots") or {}, model=mdl,
                    round_no=int(body.get("round") or 1),
                    mode=body.get("mode") or "requirement",
                    workspace=body.get("workspace") or ""))
                return
            if route == "/api/tools/draft":
                # 优化模型造一支计算器（只造不装）
                gap = body.get("gap") or {}
                if not gap.get("name"):
                    self._json({"ok": False, "error": "gap.name required"}, 400)
                    return
                self._json(toolsmith.draft(
                    gap,
                    lambda s, u: _llm(s, u, timeout=240,
                                      model=body.get("model") or "", max_tokens=2048),
                    cross_call=lambda s, u: _llm(
                        s, u, timeout=180,
                        model=body.get("cross_model") or
                        ("glm-4-flash" if "deepseek" in (body.get("model") or "deepseek")
                         else "deepseek-flash"),
                        max_tokens=256)))
                return
            if route == "/api/tools/install":
                # ★ 只有人能触发这一步 —— 模型不能自己改自己的尺子
                self._json(toolsmith.install(body.get("name") or "", body.get("code") or ""))
                return
            if route == "/api/discuss":
                self._json(discuss(msg, body.get("qa") or [],
                                   int(body.get("round") or 2), mdl))
                return
            if route == "/api/clarify":
                self._json(clarify(msg, mdl))
            elif (body.get("role") or "guide") != "guide":
                # ★ 对话框里选了别的角色 —— 按角色分流（每个角色输入契约不同）
                self._json(chat_with_role(body.get("role") or "guide", msg,
                                          body.get("slots") or {}, mdl,
                                          body.get("task") or ""))
            else:
                # ★★ 先让模型判断"这句话要不要干活" —— 不用正则
                if not body.get("skip_route"):
                    _r = route_intent(msg, has_task=bool(body.get("task")),
                               awaiting=bool(body.get("awaiting")), model=mdl)
                    if _r["intent"] in ("chat", "meta", "unclear"):
                        self._json({"kind": "reply", "intent": _r["intent"],
                                    "reply": _r["reply"], "model": _r.get("model", ""),
                                    "usage": _r.get("usage") or {},
                                    "route": {"intent": _r["intent"],
                                              "why": _r.get("why", "")},
                                    "elapsed_ms": 0})
                        return
                self._json(ask(msg, body.get("slots") or {}, mdl,
                               thinking=bool(body.get("thinking")),
                               round_no=int(body.get("round") or 1),
                               task_id=body.get("task") or ""))
        except Exception as e:                                # noqa: BLE001
            self._json({"error": "%s: %s" % (type(e).__name__, str(e)[:200])}, 500)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="forge.serve")
    ap.add_argument("--port", type=int, default=8777)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args(argv)
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print("  Forge 服务已启动： http://%s:%d" % (a.host, a.port))
    print("  知识库 %d 条 · 计算器 %d 支 · 模型 key %s"
          % (len(kb.load()), len(calc.ALL), "有" if _env("DEEPSEEK_API_KEY") else "无（将降级）"))
    print("  记忆：%s" % memory.stats())
    watch_start(300)
    _n = load_activity()
    print("  工作日志：读回 %d 条历史活动" % _n)
    print("  监控：已启动（每 300s 巡检一次；POST /api/watch/report 出日报）")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n  已停止")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
