# -*- coding: utf-8 -*-
"""forge.workflow —— 四模型自动工作流（每次对话 = 四个模型走一圈）

用户原话（2026-12-10）：
  「任何对话每个模型都必须根据自己的职责自动工作……任何时刻用户对话的是
   装着四个模型的 agent，内部工作由后端来设计，前端的每一次给用户的答案
   都是 4 个模型的工作流走一圈的结果，这才是 agent 智能体。」

═══════════════════════════════════════════════════════════════
这套状态机要解决的三件事
═══════════════════════════════════════════════════════════════
1. **四模型都收到每一条用户消息**，但按职责决定"动"还是"挂起"：
     guide      —— 分析、追问、出稿（真正调用 LLM）
     executor   —— 收到，挂起等 spec（当前未接 EDA，绝不假装干活）
     checker    —— 收到，预审 guide 的提问；终审 guide 的稿子（硬闸门）
     optimizer  —— 收到，持续监控；**有信号才动**，主动向用户提优化请求

2. **发布闸门**：guide 的稿子未经 checker 判 pass，
   不许发给用户，也不许交给 executor。

3. **模型之间不直接说话**，只留信息素（forge/pheromone.py）：
     guide     → questions / draft / spec / decision
     checker   → precheck / verdict / consult（打回要用户批准）
     optimizer → lesson / tool_gap / ask_user（优化请求）
     executor  → artifact（仅检查通过后登记）

★ 依赖注入：本模块**不 import serve**，四个模型的实际调用由 serve 注入。
  这样状态机能脱离 LLM 单测（铁律 1：产物要有可证伪判据）。
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable, Dict, List, Optional

from . import pheromone

ROLES = ("guide", "executor", "checker", "optimizer")

# ★ 阶段契约写死在代码里，不靠 prompt 里喊"请把结果传给下一个"。
#   key = "角色.阶段"；value = 开工前板上必须有的信息素种类。
STAGE_CONTRACTS: Dict[str, List[str]] = {
    "checker.precheck": ["questions"],
    "checker.review": ["spec", "draft"],
    "executor.run": ["spec", "artifact"],
}

STATE_LABEL = {
    "received": "已收到需求",
    "guide_asking": "指导模型正在追问",
    "await_user": "等你回答",
    "guide_drafting": "指导模型正在出稿",
    "checker_review": "检查模型审查中",
    "checker_precheck": "检查模型预审提问中",
    "published": "检查通过，已发布",
    "await_approval": "等你批准跨模型沟通",
    "rework": "检查打回，指导模型重生成",
    "executor_waiting": "执行模型待命（EDA 未接入）",
    "standby": "挂起待命",
    "watching": "监控中",
    "done": "已完成",
    "waiting": "已挂起",
    "blocked": "被闸门拦住",
}

_NORM_RE = re.compile(r"[\s，。？！、；：,.?!;:\"'`“”‘’()（）\[\]【】]+")


def _norm(s: str) -> str:
    """问题去重用的归一化：只留有效字符。"""
    return _NORM_RE.sub("", str(s or ""))[:80]


def _role(state: str, headline: str, detail: str = "", ms: int = 0,
          usage: Optional[Dict] = None, waiting_for: str = "", **extra) -> Dict[str, Any]:
    """一个角色在这一轮里的**人话声明 + 证据层**。"""
    u = usage or {}
    r: Dict[str, Any] = {
        "state": state,
        "state_label": STATE_LABEL.get(state, state),
        "headline": headline,
        "detail": detail,
        "waiting_for": waiting_for,
        "ms": ms,
        "tokens": u.get("total_tokens") or 0,
        "cost": u.get("cost_cny"),
        "model": u.get("model") or "",
    }
    r.update(extra)
    return r


class WorkflowEngine:
    """四模型工作流状态机。

    构造时注入四个角色函数与信息素模块；`run()` 跑一轮，
    返回一个包含**四模型各自声明**、用户可见内容和待办卡片的字典。
    """

    def __init__(self, *, clarify: Optional[Callable] = None,
                 ask: Optional[Callable] = None,
                 audit: Optional[Callable] = None,
                 optimize: Optional[Callable] = None,
                 check_questions: Optional[Callable] = None,
                 observe: Optional[Callable] = None,
                 context_for: Optional[Callable] = None,
                 publish_check: Optional[Callable] = None,
                 shadow_surface: Optional[Callable] = None,
                 ph: Any = None, record: Optional[Callable] = None,
                 max_question_retry: int = 1, max_rework: int = 2,
                 now: Optional[Callable] = None):
        self._clarify = clarify
        self._ask = ask
        self._audit = audit
        self._optimize = optimize
        # ★ 2026-12-10 新增四个回调：追问实审 / 全程旁听 / 四套记忆校准 / 发布前检查
        self._check_questions = check_questions
        self._observe = observe
        self._context_for = context_for
        self._publish_check = publish_check
        self._shadow_surface = shadow_surface
        self.ph = ph or pheromone
        self._record = record
        self.max_question_retry = max_question_retry
        self.max_rework = max_rework
        self.now = now or time.time

    # ── 闸门 ────────────────────────────────────────────────
    def gate(self, task_id: str, stage: str) -> Dict[str, Any]:
        needs = STAGE_CONTRACTS.get(stage)
        if needs is None:
            return {"ok": False, "error": "未知阶段：%s" % stage, "missing": []}
        have = {it["kind"] for it in self.ph.board(task_id)}
        missing = [k for k in needs if k not in have]
        return {"ok": not missing, "stage": stage, "needs": needs,
                "missing": missing,
                "note": "" if not missing else
                        "缺 %s —— 上游还没交接完，本阶段不许开工" % "、".join(missing)}

    # ── 检查模型审提问（规则兜底 + 检查模型 LLM 实审） ───────────
    def precheck_questions(self, task_id: str, questions: List[Dict],
                           message: str = "", model: str = "",
                           round_no: int = 1) -> Dict[str, Any]:
        """用户要求（2026-12-10）：「检查模型必须检查所有即将呈现给用户的内容，
        包括追问内容」。

        两道闸门：
          ① 规则先挡明显垃圾（数量/空/重复/无选项）—— 可证伪、省一次调用
          ② 检查模型**真的读追问全文**再审一遍（必要性/重复/价值判断/依据）
        ★ LLM 不可用时只留规则结果，但明确标 degraded —— 不假装"审过"。
        """
        rule_issues: List[str] = []
        qs = questions or []
        if not (2 <= len(qs) <= 20):
            rule_issues.append("问题数量 %d 不在 2~20 之间" % len(qs))
        seen = set()
        for it in self.ph.board(task_id):
            if it["kind"] == "questions":
                for q in (it.get("payload") or {}).get("questions") or []:
                    seen.add(_norm(q.get("q") if isinstance(q, dict) else q))
            elif it["kind"] == "user_input":
                seen.add(_norm((it.get("payload") or {}).get("question")))
        seen.discard("")
        for i, q in enumerate(qs, 1):
            text = str((q or {}).get("q") or "").strip()
            if len(text) < 4:
                rule_issues.append("第 %d 问太短/为空" % i)
            if text and _norm(text) in seen:
                rule_issues.append("第 %d 问重复了已经问过的：%s" % (i, text[:30]))
            if not (q or {}).get("opts"):
                rule_issues.append("第 %d 问没给选项，用户没法点" % i)

        issues = list(rule_issues)
        audit: Dict[str, Any] = {}
        llm_rep: Dict[str, Any] = {}
        if self._check_questions:
            audit = (self._check_questions(
                task_id, message, qs, model=model, round_no=round_no) or {})
            if audit.get("ok"):
                llm_rep = audit.get("report") or {}
                for i in (llm_rep.get("issues") or []):
                    what = str(i.get("what") or "").strip()
                    if what:
                        issues.append("第%s问：%s" % (i.get("idx", "?"), what[:120]))
            else:
                issues.append("检查模型实审不可用（%s）—— 本轮只做了规则预审"
                              % str(audit.get("error") or "未知")[:60])
        llm_bad = bool(llm_rep) and llm_rep.get("verdict") == "rework"
        return {"ok": not rule_issues and not llm_bad,
                "issues": issues, "checked": len(qs),
                "rule_bad": bool(rule_issues), "llm_bad": llm_bad,
                "llm_ok": bool(audit.get("ok")), "llm": llm_rep}

    # ── 四套记忆：人话层说明"这个角色读了什么才动手" ─────────────
    def _context_note(self, role: str, task_id: str, message: str = "") -> str:
        if not self._context_for:
            return "本角色记忆上下文（未接入）"
        try:
            ctx = self._context_for(role, task_id, message) or ""
            return ("已按自己的记忆与信息素校准（%d 字上下文）" % len(ctx)) if ctx \
                else "本角色记忆为空，无历史可校准"
        except Exception:                                   # noqa: BLE001
            return "上下文读取失败（已如实标出）"

    # ── 检查/优化模型：全程旁听（每个关键节点都读全板痕迹） ──────
    def _observe_both(self, task_id: str, roles: Dict, stages: List,
                      trigger: str, model: str = "") -> Dict[str, Any]:
        if not self._observe:
            return {}
        out: Dict[str, Any] = {}
        for role in ("checker", "optimizer"):
            r = (self._observe(task_id=task_id, role=role,
                               model=model, trigger=trigger) or {})
            out[role] = r
            rep = r.get("report") or {}
            slot = roles.get(role)
            if slot is None:
                continue
            found = rep.get("findings") or []
            slot["observed"] = {"trigger": trigger,
                                "summary": rep.get("summary", ""),
                                "findings": found}
            if found:
                slot["headline"] += " · 旁听发现 %d 条" % len(found)
            u = r.get("usage") or {}
            slot["tokens"] = (slot.get("tokens") or 0) + (u.get("total_tokens") or 0)
            if u.get("cost_cny") is not None:
                slot["cost"] = (slot.get("cost") or 0) + (u.get("cost_cny") or 0)
            stages.append({"stage": "%s 旁听（%s）" % (role, trigger),
                           "ok": bool(r.get("ok")), "ms": r.get("elapsed_ms") or 0,
                           "summary": str(rep.get("summary") or "")[:120]})
        return out

    # ── 优化模型监控信号（确定性；有信号才调用 LLM） ────────────
    def signals(self, guide: Optional[Dict], audit: Optional[Dict],
                round_no: int = 1) -> List[Dict[str, str]]:
        """用户原话：「优化模型挂起等待是否有其它模型报告自己发现的可以优化的功能、
        需要新建的工具并且监控整个软件的运行和其它模型的工作」。

        这里先把信号**用规则筛出来**，再决定要不要花一次 LLM —— 否则每轮都调
        优化模型，成本爆炸而且建议会变成车轱辘话。
        """
        out: List[Dict[str, str]] = []
        g = guide or {}
        c = g.get("cite") or {}
        if c.get("ok") is False:
            out.append({"kind": "cite", "why": "引用闸门未过（%s）" %
                        ("来源不足" if not c.get("unknown") else "引用了不存在的来源")})
        calc = g.get("calc") or {}
        if calc.get("failed"):
            out.append({"kind": "tool_gap", "why": "计算器调用失败 %d 次" %
                        len(calc["failed"])})
        if calc.get("sanity"):
            out.append({"kind": "sanity", "why": "量级哨兵告警 %d 处（单位可能错了）" %
                        len(calc["sanity"])})
        if calc.get("mismatch"):
            out.append({"kind": "calc_mismatch", "why": "模型写的数与计算器不符 %d 处" %
                        len(calc["mismatch"])})
        if g.get("kb_gap"):
            out.append({"kind": "kb_gap", "why": "知识库没覆盖这次需求"})
        if g.get("llm_error"):
            out.append({"kind": "llm", "why": "模型调用失败，走了降级"})
        rep = (audit or {}).get("report") or {}
        if rep.get("verdict") == "rework":
            out.append({"kind": "rework", "why": "检查模型打回：%s" %
                        str(rep.get("summary") or "")[:80]})
        if round_no >= 3:
            out.append({"kind": "rounds", "why": "已经追问 %d 轮还没出稿" % round_no})
        return out

    # ── 一轮工作流 ──────────────────────────────────────────
    def run(self, task_id: str, message: str, slots: Optional[Dict] = None,
            model: str = "", round_no: int = 1, mode: str = "requirement") -> Dict[str, Any]:
        """跑一轮。四模型都收到消息，按职责各自动作或挂起。"""
        t0 = self.now()
        slots = dict(slots or {})
        cards: List[Dict[str, Any]] = []
        stages: List[Dict[str, Any]] = []
        roles: Dict[str, Dict[str, Any]] = {
            "guide": _role("received", "收到需求，开始分析"),
            "executor": _role(
                "waiting", "收到需求，按职责挂起",
                "执行模型只认结构化规格，不读聊天；等 guide 留下 spec 才开工",
                waiting_for="spec"),
            "checker": _role(
                "waiting", "收到需求，挂起待审",
                "等 guide 的提问（预审）和稿子（终审），审完才准发布",
                waiting_for="questions / draft"),
            "optimizer": _role(
                "watching", "收到需求，开始监控",
                "盯工具缺口、引用失败、量级告警、打回和追问轮次；有信号就主动提优化"),
        }
        # ★ 四个模型各自读**自己那本记忆**校准当前工作（人话层可见）
        for _r in ROLES:
            roles[_r]["context_used"] = self._context_note(_r, task_id, message)

        def finish(state: str, reply: Dict[str, Any], **extra) -> Dict[str, Any]:
            total = int((self.now() - t0) * 1000)
            # 中途角色声明可能被覆盖（如 guide 被打回），这里兜底补回记忆校准说明
            for _r in ROLES:
                if _r in roles and "context_used" not in roles[_r]:
                    roles[_r]["context_used"] = self._context_note(_r, task_id, message)
            out: Dict[str, Any] = {
                "kind": "workflow", "workflow": True, "task_id": task_id,
                "round": round_no, "mode": mode, "state": state,
                "state_label": STATE_LABEL.get(state, state),
                "roles": roles, "reply": reply, "cards": cards,
                "stages": stages, "elapsed_ms": total,
                "pheromone": self.ph.stats(task_id),
            }
            out.update(extra)
            if self._record:
                try:
                    self._record("workflow", total, True,
                                 sum(r.get("tokens") or 0 for r in roles.values()),
                                 sum(r.get("cost") or 0 for r in roles.values()),
                                 task_id=task_id, role="guide",
                                 headline="%s · %s" % (STATE_LABEL.get(state, state),
                                                       reply.get("kind", "")))
                except Exception:                          # noqa: BLE001
                    pass
            return out

        # ═══════════ 执行阶段：只有执行/检查/优化三个模型 ═══════════
        if mode == "exec":
            roles["guide"] = _role("standby", "规格已交付，本阶段退居二线",
                                   "只有被 checker 申请沟通时才会重新开工")
            gate = self.gate(task_id, "executor.run")
            roles["executor"] = _role(
                "blocked" if not gate["ok"] else "waiting",
                "已收到 spec，但 EDA 工具链还没接入",
                "这是当前真实短板 —— 不假装画了板。闸门：%s。记忆校准：%s" %
                (gate["note"], self._context_note("executor", task_id, message)),
                waiting_for="EDA 接口", gate=gate)
            roles["checker"] = _role("waiting", "等执行模型产出再审",
                                     "没有产物时不许审出『0 意见 = 通过』",
                                     waiting_for="artifact")
            roles["optimizer"] = _role("watching", "继续监控执行阶段",
                                       "收集执行缺口，攒够证据再向用户提请求")
            stages.append({"stage": "执行阶段闸门", "ok": gate["ok"],
                           "ms": 0, "note": gate["note"]})
            return finish("executor_waiting",
                          {"kind": "exec_wait",
                           "summary": "规格已交给执行模型。但 EDA 工具链尚未接入 —— "
                                      "这里不会假装已经画出板子。"})

        # ═══════════ 需求沟通阶段 ═══════════
        guide_res: Optional[Dict] = None
        audit_res: Optional[Dict] = None
        force_draft = False

        # ★ 用户批准了检查模型的沟通请求 → 指导模型这一轮必须重生成。
        #   不消费就无限重生成；消费掉但痕迹保留，仍可审计。
        if not slots:
            for c in self.ph.unconsumed(task_id, "consult", "guide"):
                if c.get("from") != "checker":
                    continue
                note = str((c.get("payload") or {}).get("question") or "")[:500]
                message = ((message or "").strip() + "\n\n检查模型的沟通请求（已获你批准）："
                           + note).strip()
                self.ph.consume(task_id, c["id"], "guide")
                force_draft = True
                stages.append({"stage": "消费已批准的沟通请求 → 重生成", "ok": True,
                               "ms": 0, "id": c["id"]})
                break

        if not slots and not force_draft:
            guide_res = (self._clarify or (lambda m, mo: {}))(message, model) or {}
        else:
            guide_res = (self._ask or (lambda *a, **k: {}))(
                message, slots, model=model, round_no=round_no,
                task_id=task_id) or {}
            if guide_res.get("kind") == "ask":
                # 指导模型出稿闸门发现自己还没拍板完 → 转追问；同样要过 checker 预审
                pass

        kinds = guide_res.get("kind")
        usage = guide_res.get("usage") or {}
        roles["guide"]["ms"] = guide_res.get("elapsed_ms") or 0
        roles["guide"]["tokens"] = usage.get("total_tokens") or 0
        roles["guide"]["cost"] = usage.get("cost_cny")
        roles["guide"]["model"] = usage.get("model") or guide_res.get("model") or ""

        # ── 分支 A：指导模型要追问 ─────────────────────────────
        if kinds == "ask":
            qs = list(guide_res.get("questions") or [])
            roles["guide"] = _role(
                "done", "问了 %d 个问题（%s）" %
                (len(qs), "模型生成" if guide_res.get("dynamic") else "兜底清单"),
                "追问是模型读需求后现场生成的；数量不限，只限轮数",
                ms=guide_res.get("elapsed_ms") or 0, usage=usage)

            gq = self.ph.leave(
                task_id, "guide", "questions",
                {"questions": qs[:20], "round": round_no,
                 "dynamic": bool(guide_res.get("dynamic")),
                 "fallback": bool(guide_res.get("fallback"))},
                summary="指导模型第 %d 轮追问 %d 条" % (round_no, len(qs)),
                confidence=0.9 if guide_res.get("dynamic") else 0.5)
            stages.append({"stage": "留信息素 questions", "ok": True, "ms": 0,
                           "id": gq["id"]})

            gate = self.gate(task_id, "checker.precheck")
            stages.append({"stage": "检查模型预审闸门", "ok": gate["ok"], "ms": 0,
                           "note": gate["note"]})
            if not gate["ok"]:
                roles["checker"] = _role("blocked", "预审闸门没过", gate["note"],
                                         waiting_for="questions")
                return finish("blocked", {"kind": "error",
                                          "summary": gate["note"]})

            pre = self.precheck_questions(task_id, qs, message=message,
                                          model=model, round_no=round_no)
            self.ph.leave(
                task_id, "checker", "precheck",
                {"ok": pre["ok"], "issues": pre["issues"], "checked": pre["checked"],
                 "for": gq["id"]},
                summary=("预审通过 %d 问" % pre["checked"] if pre["ok"]
                         else "预审退回：%s" % "；".join(pre["issues"][:3])),
                deps=[gq["id"]], confidence=0.9)
            roles["checker"] = _role(
                "done" if pre["ok"] else "done",
                "预审 %d 问：%s" % (pre["checked"], "通过" if pre["ok"] else "有意见"),
                "；".join(pre["issues"][:4]) or
                "数量/重复/选项三项都过 —— 允许发给用户；终稿出来还要再审一遍",
                waiting_for="draft")

            # 预审没过 → 让 guide 重问一次（把检查意见当输入，不是偷偷改用户问题）
            if not pre["ok"] and self.max_question_retry >= 1:
                retry_qs = self._reask(message, pre["issues"], model, guide_res)
                if retry_qs:
                    self.ph.revoke(task_id, gq["id"], "检查模型预审未通过")
                    # ★ 同步遮蔽会话里那条被退回的追问（聊天记录不撒谎）
                    if self._shadow_surface:
                        try:
                            self._shadow_surface(
                                task_id, [gq.get("seq")] if gq.get("seq") else [],
                                "检查模型预审未通过")
                        except Exception:                   # noqa: BLE001
                            pass
                    gq2 = self.ph.leave(
                        task_id, "guide", "questions",
                        {"questions": retry_qs[:20], "round": round_no,
                         "dynamic": bool(guide_res.get("dynamic")),
                         "reasked": True},
                        summary="指导模型按检查意见重问 %d 条" % len(retry_qs),
                        confidence=0.85)
                    pre2 = self.precheck_questions(
                        task_id, retry_qs, message=message,
                        model=model, round_no=round_no)
                    self.ph.leave(
                        task_id, "checker", "precheck",
                        {"ok": pre2["ok"], "issues": pre2["issues"], "for": gq2["id"]},
                        summary="二次预审：%s" % ("通过" if pre2["ok"] else "仍有意见"),
                        deps=[gq2["id"]])
                    qs = retry_qs
                    stages.append({"stage": "按检查意见重问", "ok": pre2["ok"], "ms": 0})
                    roles["checker"]["headline"] = "预审退回一次，重问后 %s" % (
                        "通过" if pre2["ok"] else "仍有问题（已如实标出）")
                    roles["guide"]["headline"] = "问了 %d 个问题（按检查意见重问了一轮）" % len(qs)

            # ★ 追问即将发给用户：检查/优化在这一刻也旁听一遍
            self._observe_both(task_id, roles, stages, "指导模型提问", model)
            self._optimizer_round(task_id, roles, cards, stages,
                                  guide_res, None, round_no, model)
            # 透传 guide 返回的全部展示字段（前端的追问卡片/执行过程靠它们），
            # 只覆盖被工作流改变的部分 —— 这样前端不必为工作流重写一套渲染。
            reply = dict(guide_res)
            reply.update({
                "kind": "ask", "questions": qs,
                "summary": "指导模型问了 %d 条，检查模型已预审；答完才出稿" % len(qs),
                "check": pre, "workflow_round": round_no,
            })
            return finish("await_user", reply, usage=usage, stages_raw=stages)

        # ── 分支 B：指导模型出稿（未经检查不许发布） ──────────────
        if kinds == "doc":
            md = guide_res.get("md") or ""
            spec_id = ((guide_res.get("pheromone") or {}).get("spec") or "")
            draft = self.ph.leave(
                task_id, "guide", "draft",
                {"chars": len(md), "spec": spec_id,
                 "note": "待检查模型终审，未通过前不是产物"},
                summary="指导文件草稿 %d 字（待审）" % len(md),
                deps=[spec_id] if spec_id else [], confidence=0.8)
            stages.append({"stage": "留信息素 draft（待审）", "ok": True, "ms": 0,
                           "id": draft["id"]})
            roles["guide"] = _role(
                "done", "出稿 %d 字，已提交检查模型" % len(md),
                "稿子现在还是草稿 —— 没过检查不许发给你，也不许交给执行模型",
                ms=guide_res.get("elapsed_ms") or 0, usage=usage)

            gate = self.gate(task_id, "checker.review")
            stages.append({"stage": "检查模型终审闸门", "ok": gate["ok"], "ms": 0,
                           "note": gate["note"]})
            if not gate["ok"]:
                roles["checker"] = _role("blocked", "终审闸门没过", gate["note"],
                                         waiting_for="spec / draft")
                return finish("blocked", {"kind": "error", "summary": gate["note"]})

            roles["checker"] = _role("working", "正在审查指导文件",
                                     "挑技术错误、无依据断言、遗漏、自相矛盾、不可执行",
                                     waiting_for="")
            audit_res = (self._audit or (lambda *a, **k: {}))(
                md, message, task_id=task_id) or {}
            rep = audit_res.get("report") or {}
            au = audit_res.get("usage") or {}
            verdict = rep.get("verdict") or "rework"

            # ★ 确定性闸门：模型的 pass 不能覆盖机器的红。
            #   实测踩到：cite.ok=False（引用率 0.23）、计算器 0 次但 19 个带单位数字，
            #   checker 仍报 pass ⇒ 文档带编造数字发布。这里把机器判据提到模型判据之上。
            hard: List[str] = []
            cite_res = guide_res.get("cite") or {}
            if cite_res.get("ok") is False:
                hard.append("引用闸门未过（比例 %s）" % cite_res.get("ratio"))
            calc_res = guide_res.get("calc") or {}
            if not (calc_res.get("executed") or []) and re.search(
                    r"\d+(?:\.\d+)?\s*(?:mA|A|V|Ω|ohm|mil|mm|℃|uF|nF)", md or ""):
                hard.append("正文有带单位数字但计算器 0 次（数字可能是编的）")
            if hard:
                verdict = "rework"          # 机器判据优先，不许模型放水
                rep = dict(rep)
                rep["verdict"] = "rework"
                rep["hard_gate"] = hard
                issues = list(rep.get("issues") or [])
                issues.insert(0, {"severity": "high", "where": "确定性判据",
                                  "what": "；".join(hard),
                                  "fix": "补齐来源与计算器调用后重出稿"})
                rep["issues"] = issues
                stages.append({"stage": "确定性闸门否决模型 pass", "ok": False,
                               "ms": 0, "why": hard})

            roles["checker"] = _role(
                "done", "终审 %s：%d 条意见" %
                (verdict, len(rep.get("issues") or [])),
                str(rep.get("summary") or "")[:160],
                ms=audit_res.get("elapsed_ms") or 0, usage=au)

            if verdict == "pass":
                # ★ 通过才登记产物 —— 执行模型这时才拿得到东西
                art = self.ph.leave(
                    task_id, "executor", "artifact",
                    {"kind": "doc", "chars": len(md),
                     "note": "检查通过后才登记；执行模型未接 EDA，暂以指导文件为产物",
                     "doc_draft": draft["id"]},
                    summary="检查通过，产物登记 %d 字" % len(md),
                    deps=[draft["id"]] + ([spec_id] if spec_id else []),
                    confidence=0.7)
                roles["executor"] = _role(
                    "waiting", "收到 spec，但 EDA 还没接入",
                    "产物已登记（%s），下一步要真的画图/布线才算执行" % art["id"],
                    waiting_for="EDA 接口")
                stages.append({"stage": "检查通过 → 发布并登记产物", "ok": True, "ms": 0})
                self._observe_both(task_id, roles, stages, "指导模型出稿", model)
                self._optimizer_round(task_id, roles, cards, stages,
                                      guide_res, audit_res, round_no, model)
                reply = dict(guide_res)
                reply.update({
                    "kind": "doc", "md": md, "verdict": "pass",
                    "summary": "检查模型通过，已发给你和执行模型",
                    "check": rep, "usage": usage,
                })
                return finish("published", reply, usage=usage, stages_raw=stages)

            # ── 打回：先撤销 spec（下游蒸发），再申请跨模型沟通 ──
            if spec_id:
                try:
                    self.ph.revoke(task_id, spec_id, "检查模型终审未通过")
                except Exception:                          # noqa: BLE001
                    pass
            issues = rep.get("issues") or []
            brief = "；".join("%s：%s → %s" % (i.get("severity", "?"),
                                             str(i.get("what") or "")[:60],
                                             str(i.get("fix") or "")[:40])
                              for i in issues[:4]) or str(rep.get("summary") or "")[:200]
            con = self.ph.consult(
                task_id, "checker", "guide",
                "终审不通过，请按意见重生成：%s" % brief,
                why="用户要求：检查发现问题时向指导模型提出沟通请求，说清后打回重生成")
            cards.append({"kind": "consult", "id": con["id"], "from": "checker",
                          "to": "guide", "question": brief,
                          "options": ["批准沟通，让指导模型重生成", "驳回，保持草稿"],
                          "why": "模型之间不直接对话 —— 要你点头才准沟通"})
            roles["guide"] = _role("waiting", "被打回，等沟通请求获批",
                                   "检查模型已把意见写清楚；你批准后才会重生成",
                                   waiting_for="consult 批准")
            stages.append({"stage": "终审不通过 → 申请沟通并打回", "ok": False,
                           "ms": 0, "card": con["id"]})
            # ★ 打回原文+意见双份留痕（信息素 + 独立日志），检查模型随时能回看
            try:
                self.ph.log_rework(task_id, "checker", "guide", md[:1200],
                                   issues, round_no=round_no, content_kind="doc")
            except Exception:                               # noqa: BLE001
                pass
            self._observe_both(task_id, roles, stages, "检查打回", model)
            self._optimizer_round(task_id, roles, cards, stages,
                                  guide_res, audit_res, round_no, model)
            # 草稿不发布：只给意见摘要，正文留在 draft 信息素里
            # （但保留 stages/calls 等展示字段，前端能画出"检查为什么没过"）
            reply = {k: v for k, v in guide_res.items() if k != "md"}
            reply.update({
                "kind": "rework", "summary": "检查模型打回，等您批准沟通请求",
                "check": rep, "brief": brief, "issues": issues,
            })
            return finish("await_approval", reply, usage=usage, stages_raw=stages)

        # ── 分支 C：既没追问也没出稿 —— 不许假装成功 ──────────────
        roles["guide"] = _role("blocked", "指导模型没给出可用结果",
                               "返回里既没有 questions 也没有 md —— 不编、不降级冒充")
        return finish("blocked",
                      {"kind": "error",
                       "summary": "指导模型本轮没有产出（kind=%s）" % kinds})

    # ── 优化模型这一轮要不要动 ────────────────────────────────
    def _optimizer_round(self, task_id: str, roles: Dict, cards: List,
                         stages: List, guide: Optional[Dict],
                         audit: Optional[Dict], round_no: int, model: str) -> None:
        sig = self.signals(guide, audit, round_no)
        if not sig:
            _prev_watch = dict(roles.get("optimizer") or {})
            roles["optimizer"] = _role(
                "watching", "本轮没发现异常，继续监控",
                "检查了引用、计算器、量级、知识库、打回和轮次六路信号，均无告警",
                waiting_for="异常信号")
            # ★ 无信号也要保住刚才的旁听记录（端到端实测踩到两次覆盖）
            for _k in ("observed", "context_used"):
                if _prev_watch.get(_k):
                    roles["optimizer"][_k] = _prev_watch[_k]
            roles["optimizer"]["tokens"] = _prev_watch.get("tokens") or 0
            if _prev_watch.get("cost") is not None:
                roles["optimizer"]["cost"] = _prev_watch["cost"]
            stages.append({"stage": "优化模型监控（无信号，未花 token）", "ok": True,
                           "ms": 0, "signals": 0})
            return

        # 有信号 → 真的调用优化模型；失败也不能假装给过建议
        res = (self._optimize or (lambda *a, **k: {}))(task_id=task_id, model=model) or {}
        rep = res.get("report") or {}
        sug = rep.get("suggestions") or []
        u = res.get("usage") or {}
        _prev_opt = dict(roles.get("optimizer") or {})
        roles["optimizer"] = _role(
            "done" if res.get("ok") else "blocked",
            "发现 %d 个信号，提了 %d 条优化建议" % (len(sig), len(sug)),
            "；".join(x["why"] for x in sig[:3]),
            ms=res.get("elapsed_ms") or 0, usage=u)
        # ★ 主职责声明不许把刚才的旁听记录和 token 冲掉（端到端实测踩到）
        for _k in ("observed", "context_used"):
            if _prev_opt.get(_k):
                roles["optimizer"][_k] = _prev_opt[_k]
        roles["optimizer"]["tokens"] = ((_prev_opt.get("tokens") or 0)
                                         + (u.get("total_tokens") or 0))
        if _prev_opt.get("cost") is not None:
            roles["optimizer"]["cost"] = ((_prev_opt.get("cost") or 0)
                                          + (u.get("cost_cny") or 0))
        stages.append({"stage": "优化模型启动（有信号）", "ok": bool(res.get("ok")),
                       "ms": res.get("elapsed_ms") or 0,
                       "signals": [x["kind"] for x in sig]})

        # 主动向用户提请求，而不是等用户先发现 —— 但要去重，别每轮弹同一张卡
        dup = [x for x in self.ph.pending_of(task_id, "ask_user")
               if x.get("from") == "optimizer" and not x.get("resolved")]
        if sug and not dup:
            top = sug[0]
            question = ("发现 %d 个可优化点，最要紧的是：%s。要不要现在处理？" %
                        (len(sug), str(top.get("target") or top.get("why") or "")[:100]))
            # ★ 优化请求卡也是"即将呈现给用户的内容" —— 先过检查模型再弹
            checked: Dict[str, Any] = {"verdict": "pass"}
            if self._publish_check:
                checked = (self._publish_check(task_id, "optimizer_advice",
                                               question, model=model) or {})
            if checked.get("verdict") == "pass":
                card = self.ph.ask_user(
                    task_id, "optimizer", question,
                    options=["按建议改（我会列改动和验证判据）",
                             "先记下来，这次不管",
                             "让检查模型也评一下"],
                    why="信号：" + "；".join(x["why"] for x in sig[:3]))
                cards.append({"kind": "ask_user", "id": card["id"], "from": "optimizer",
                              "question": str(top.get("target") or top.get("why") or "")[:200],
                              "options": ["按建议改", "先记下来", "让检查模型评一下"],
                              "why": "；".join(x["why"] for x in sig[:2])})
                stages.append({"stage": "主动向用户提优化请求（检查已放行）",
                               "ok": True, "ms": 0, "card": card["id"]})
            else:
                stages.append({"stage": "优化卡被检查模型拦下", "ok": False,
                               "ms": 0, "note": str(checked.get("summary") or "")[:120]})
                if "checker" in roles:
                    roles["checker"]["headline"] += " · 拦下一张优化卡"

    # ── 闲聊：四模型同样收到，但按职责都不动手 ────────────────
    def chat(self, task_id: str, reply: str, intent: str = "chat",
             model: str = "", usage: Optional[Dict] = None,
             publish: Optional[Dict] = None) -> Dict[str, Any]:
        """用户随便说一句时，也要看得出"这是装着四个模型的 agent 在回话"。"""
        roles = {
            "guide": _role("done", "判为%s，直接回话" % intent,
                           "没把闲聊当成设计任务：不建产物、不追问",
                           usage=usage, model=model),
            "executor": _role("standby", "收到，按职责不回复",
                              "等结构化 spec；闲聊里没有可执行的规格",
                              waiting_for="spec"),
            "checker": _role("standby", "收到，按职责不回复",
                             "没有待审的提问或稿子",
                             waiting_for="questions / draft"),
            "optimizer": _role("watching", "收到，继续监控",
                               "本轮无信号，不花 token", waiting_for="异常信号"),
        }
        return {
            "kind": "workflow", "workflow": True, "task_id": task_id,
            "round": 0, "mode": "chat", "state": "chat", "state_label": "闲聊",
            "roles": roles,
            "reply": {"kind": "reply", "reply": reply, "intent": intent},
            "publish_check": publish or {"verdict": "pass", "skipped": True},
            "cards": [], "stages": [], "elapsed_ms": 0,
            "pheromone": self.ph.stats(task_id),
        }

    # ── 预审没过时让指导模型重问（有就调，没有就不硬造） ────────
    def _reask(self, message: str, issues: List[str], model: str,
               guide_res: Dict) -> List[Dict]:
        if not self._clarify:
            return []
        note = ("原始需求：%s\n\n检查模型的预审意见（请重新生成问题，不要重复已问过的）：\n%s"
                % (message[:600], "\n".join("- " + i for i in issues[:8])))
        try:
            r = self._clarify(note, model) or {}
        except Exception:                                  # noqa: BLE001
            return []
        return list(r.get("questions") or [])
