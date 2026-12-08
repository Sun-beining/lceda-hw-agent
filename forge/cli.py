# -*- coding: utf-8 -*-
"""forge.cli —— 唯一入口

    python -m forge check                 # 体检：工具注册表 + 判据 + 审计
    python -m forge probe                 # 探针：客户端/CLI 是否可用
    python -m forge run --case case1_555  # 跑一个案例（当前只跑骨架空转）

设计原则：**退出码要能透传**。CI 和 agent 都不能假装通过。
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List

from . import kb
from .calc import basic as calc
from .core.loop import Budget, Loop, Step
from .judge import reuse as reuse_mod
from .roles import ROLES, matrix as cap_matrix
from .judge.gates import GATES
from .tools import eda as _eda          # noqa: F401  （import 即注册）
from .tools.base import REGISTRY, audit


def cmd_check(args) -> int:
    bad = audit()
    print("=" * 68)
    print("  forge check —— 骨架体检")
    print("=" * 68)
    print("  工具 %d 个：" % len(REGISTRY))
    for name, spec in sorted(REGISTRY.items()):
        flags = []
        if spec.selftest is None:
            flags.append("无自检")
        if not spec.idempotent and spec.rollback is None:
            flags.append("不可回滚")
        if not spec.gate:
            flags.append("无判据")
        print("    %-16s %-42s %s" % (name, spec.desc[:42], ",".join(flags) or "ok"))

    print()
    print("  判据 %d 条：" % len(GATES))
    for g in GATES:
        print("    %-10s [%s/%s] %s" % (g.id, g.stage, g.kind, g.title))

    print()
    print("  知识库 %d 条：%s" % (len(kb.load()), kb.stats()))
    print("  计算器 %d 个：%s" % (len(calc.ALL), ", ".join(sorted(calc.ALL))))

    print()
    problems = sum(len(v) for v in bad.values())
    if problems:
        print("  审计：%d 项待补 —— %s" % (problems, bad))
    else:
        print("  审计：全部通过（每个工具都有自检/可回滚/有判据）")
    print()
    print("  ==> %s" % ("OK" if problems == 0 else "WARN（骨架期允许，上线前必须清零）"))
    return 0 if problems == 0 else 0 if args.lenient else 1


def cmd_probe(args) -> int:
    r = REGISTRY["probe_env"].call()
    print("  probe_env:", r.brief())
    for e in r.evidence:
        print("   ", e)
    if r.ok:
        d = r.data or {}
        print("    endpoint=%s connected=%s bridge=%s" %
              (d.get("endpoint"), d.get("connected"), d.get("bridgeVersion")))
    return 0 if r.ok else 2


def cmd_run(args) -> int:
    """骨架空转：证明"循环 + 判据"能串起来，暂不接真实 EDA 动作。"""
    ctx: Dict[str, Any] = {
        # 假上下文：故意留一个不通过的重叠，看 gate 能不能红
        "overlaps": [] if args.clean else [{"a": "U1", "b": "U2"}],
        "checked_count": 14,
        "net_expect": {"GND": 19, "VBUS": 7},
        "net_actual": {"GND": 19, "VBUS": 7} if args.clean else {"GND": 18, "VBUS": 7},
        "erc": [] if args.clean else [{"rule": "CHECKFLOATPIN", "pin": "U2.7"}],
    }

    def act_probe(c):
        return REGISTRY["probe_env"].call().brief()

    steps = [
        Step("env.probe", act_probe, gates=["G-ENV-00"] if "G-ENV-00" in
             {g.id for g in GATES} else []),
        Step("schematic.review", lambda c: "reviewed", gates=["G-S3-01", "G-S3-02", "G-S3-03"]),
    ]
    loop = Loop(ctx, Budget(max_steps=10, max_seconds=300))
    report = loop.run(steps)

    print("=" * 68)
    print("  forge run --case %s   （骨架空转）" % args.case)
    print("=" * 68)
    for s in report["steps"]:
        mark = "OK " if s.get("ok") else "x  "
        print("  %s %-18s attempt=%s" % (mark, s["step"], s.get("attempt")))
        if not s.get("ok"):
            print("      处方：%s" % s.get("hint"))
    print()
    print("  预算：steps=%s seconds=%s" % (report["budget"]["steps"], report["budget"]["seconds"]))
    print("  ==> %s" % ("PASS" if report["ok"] else "FAIL（判据拦住了）"))
    return 0 if report["ok"] else 1


def cmd_kb(args) -> int:
    hits = kb.search(args.query, args.k)
    if not hits:
        print("  没有命中。换关键词，或往 forge/kb/entries.json 里补条目。")
        return 1
    for e in hits:
        ev = e.get("evidence") or {}
        print("  [%s] %s  (score %s)" % (e["id"], e["title"], e.get("_score")))
        print("       %s" % e["claim"])
        print("       适用：%s" % e["when"])
        print("       依据：%s · %s · 可信度 %s" % (ev.get("source"), ev.get("locator"), ev.get("confidence")))
        if e.get("calc"):
            print("       可算：%s" % e["calc"])
        print()
    return 0


def cmd_calc(args) -> int:
    fn = calc.ALL.get(args.name)
    if not fn:
        print("  没有这个计算器。可用：%s" % ", ".join(sorted(calc.ALL)))
        return 2
    kwargs = {}
    for pair in args.pairs:
        if "=" not in pair:
            print("  参数格式应为 key=value：%s" % pair)
            return 2
        k, v = pair.split("=", 1)
        try:
            kwargs[k] = float(v)
        except ValueError:
            kwargs[k] = (v.lower() == "true") if v.lower() in ("true", "false") else v
    try:
        r = fn(**kwargs)
    except TypeError as e:
        print("  参数不对：%s" % e)
        return 2
    print("  %s = %s %s" % (args.name, r["value"], r["unit"]))
    print("  公式：%s" % r["formula"])
    print("  输入：%s" % r["inputs"])
    for a in r["assumptions"]:
        print("  前提：%s" % a)
    print("  依据：%s" % r["source"])
    return 0


def cmd_reuse(args) -> int:
    d = reuse_mod.plan(args.task)
    d = reuse_mod.confirm(d, args.reason or "")
    print("=" * 68)
    print("  复用检查（开工前）：%s" % args.task)
    print("=" * 68)
    if not d.candidates:
        print("  四路都没命中 —— 这一项确实要新建")
    for c in d.candidates:
        print("  [%s] %-28s effort=%s score=%s" % (c["kind"], c["name"], c["effort"], c.get("_score")))
        print("       入口：%s" % c["entry"])
        if c.get("note"):
            print("       备注：%s" % c["note"])
    print()
    print("  结论：%s%s" % (d.verdict.upper(), ("　理由：" + d.reason) if d.reason else ""))
    ok = reuse_mod.gate_check(d)["passed"]
    print("  ==> %s" % ("可以开工" if ok else "不许开工（选 build 必须写 --reason，≥10 字）"))
    return 0 if ok else 1


def cmd_roles(args) -> int:
    print("=" * 68)
    print("  四个角色：职责 / 可用 / 禁止 / 交付")
    print("=" * 68)
    for r in ROLES.values():
        print(r.card())
    print("─" * 66)
    print("  能力矩阵（✔ 允许 · ✘ 明确禁止 · · 未授权）")
    caps = [("kb.search", "查知识"), ("kb.write", "写经验"), ("calc.*", "算数"),
            ("reuse.plan", "查复用"), ("tools.eda.*", "调EDA"), ("gates.run", "跑判据"),
            ("cite.check", "查引用"), ("watch.start", "监控"),
            ("tool.propose", "提工具"), ("gate.tighten", "收紧判据"), ("gate.relax", "放宽判据")]
    print("  %-10s" % "角色" + "".join("%-9s" % l for _, l in caps))
    for row in cap_matrix():
        print("  %-10s" % row["role"] + "".join("%-9s" % row["caps"][c] for c, _ in caps))
    return 0


def cmd_demo(args) -> int:
    from .roles import runtime
    res = runtime.run(args.task, slots={"layers": "4 层", "current": "< 300mA"},
                      defect=not args.clean, task_id="T-DEMO")
    print("=" * 68)
    print("  四模型协同演示：%s" % args.task)
    print("=" * 68)
    sp = res.spec
    print("  ① 指导：验收 %d 条 · 未知 %d 项 · 复用结论 %s"
          % (len(sp["accept_criteria"]), len(sp["unknowns"]), sp["reuse"]["verdict"]))
    for r in sp["kb_hits"]:
        print("     知识：%s %s" % (r["id"], r["title"]))
    print("  ② 执行：产出 trace %d 步" % len(res.rounds[0]["gates"]) if False else
          "  ② 执行：按 TaskSpec 跑工具并交证据")
    print("  ③ 检查：")
    for i, v in enumerate(res.rounds, 1):
        print("     第 %d 轮：%s（%s）" % (i, v["verdict"], v["report_human"]["headline"]))
        for p in v["prescriptions"]:
            print("       处方：%s" % p)
    print("  ④ 优化：经验 %d 条" % len(res.lessons))
    for l in res.lessons:
        print("       · %s → %s" % (l["symptom"][:40], l["fix"]))
    print()
    print("  状态机：%s" % " → ".join(res.state_path))
    print("  消息总线：%s" % " ".join("%s→%s:%s" % (m["from"], m["to"], m["kind"]) for m in res.bus_trace))
    print("  ==> %s" % res.final)
    return 0 if res.final == "PASS" else 1


def _emit(obj, as_json: bool) -> None:
    """给 agent 用的输出：--json 时 stdout 只有一段可解析 JSON，不带任何装饰。"""
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, indent=1))
    else:
        print(json.dumps(obj, ensure_ascii=False, indent=1))


def cmd_cycle(args) -> int:
    """★ 给 agent 的主入口：一次跑完 指导→检查→优化→造工具。

    退出码是契约（别的 agent 靠它判断，不用解析文字）：
      0 = 一次通过（检查模型判 pass）
      1 = 需要返修 / 还有未拍板项
      2 = 跑挂了
    """
    from . import serve
    slots: dict = {}
    for kv in (args.slot or []):
        if "=" in kv:
            k, v = kv.split("=", 1)
            slots[k.strip()] = v.strip()
    if args.authorize:
        slots["_authorize"] = "1"
    try:
        r = serve.cycle(args.req, slots, model=args.model or "",
                        round_no=args.round, do_tool=not args.no_tool)
    except Exception as e:                                # noqa: BLE001
        print(json.dumps({"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:200])},
                         ensure_ascii=False))
        return 2
    if args.out:
        g = r.get("guide") or {}
        if g.get("md"):
            open(args.out, "w", encoding="utf-8").write(g["md"])
    _emit(r, args.json)
    if not r.get("ok"):
        return 1
    return 0 if r.get("first_pass") else 1


def cmd_tools(args) -> int:
    """工具自举：看缺口 / 让优化模型造 / 装进工具箱。"""
    from . import serve, toolsmith
    if args.action == "gaps":
        _emit({"gaps": toolsmith.pending(), "calc_total": len(serve.calc.ALL)}, args.json)
        return 0
    if args.action == "draft":
        gaps = toolsmith.pending()
        if args.name:
            gaps = [g for g in gaps if g.get("name") == args.name]
        if not gaps:
            _emit({"ok": False, "error": "没有这个缺口：%s" % (args.name or "(队列为空)")}, args.json)
            return 1
        r = toolsmith.draft(gaps[0],
                            lambda s, u: serve._llm(s, u, timeout=240,
                                                    model=args.model or "", max_tokens=2048),
                            cross_call=lambda s, u: serve._llm(
                                s, u, timeout=180,
                                model=args.cross_model or
                                ("glm-4-flash" if "deepseek" in (args.model or "deepseek")
                                 else "deepseek-flash"), max_tokens=256))
        _emit(r, args.json)
        return 0 if r.get("ok") else 1
    if args.action == "install":
        if not (args.name and args.file):
            _emit({"ok": False, "error": "install 需要 --name 和 --file"}, args.json)
            return 1
        code = open(args.file, encoding="utf-8").read()
        r = toolsmith.install(args.name, code)
        _emit(r, args.json)
        return 0 if r.get("ok") else 1
    _emit({"ok": False, "error": "未知 action"}, args.json)
    return 1


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="forge", description="铸板 Forge · 端到端硬件开发 Agent")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("check", help="骨架体检（工具/判据/审计）")
    p1.add_argument("--lenient", action="store_true", help="骨架期：有未补项也返回 0")
    p1.set_defaults(func=cmd_check)

    p2 = sub.add_parser("probe", help="探测 EDA 客户端")
    p2.set_defaults(func=cmd_probe)

    p3 = sub.add_parser("run", help="跑一个案例（骨架空转）")
    p3.add_argument("--case", default="case1_555")
    p3.add_argument("--clean", action="store_true", help="用干净上下文（判据应全绿）")
    p3.set_defaults(func=cmd_run)

    p4 = sub.add_parser("kb", help="检索知识库（带出处）")
    p4.add_argument("query")
    p4.add_argument("-k", type=int, default=3)
    p4.set_defaults(func=cmd_kb)

    p5 = sub.add_parser("calc", help="跑计算器（数字不靠模型编）")
    p5.add_argument("name")
    p5.add_argument("pairs", nargs="*", help="key=value 形式的输入")
    p5.set_defaults(func=cmd_calc)

    p6 = sub.add_parser("reuse", help="开工前查复用（C5 闸门）")
    p6.add_argument("task")
    p6.add_argument("--reason", default="", help="选 build 时必填：为什么不能复用")
    p6.set_defaults(func=cmd_reuse)

    p7 = sub.add_parser("roles", help="打印四个角色的职责与能力矩阵")
    p7.set_defaults(func=cmd_roles)

    p8 = sub.add_parser("demo", help="跑一次四模型协同（确定性策略，未接大模型）")
    p8.add_argument("--task", default="把 case1 的原理图检查一遍并修好")
    p8.add_argument("--clean", action="store_true", help="不注入故障（应一轮通过）")
    p8.set_defaults(func=cmd_demo)

    # ★ 给 agent 用的主入口：一次跑完四个模型
    p9 = sub.add_parser("cycle", help="【给 agent】一次跑完 指导→检查→优化→造工具，输出 JSON")
    p9.add_argument("--req", required=True, help="需求原话")
    p9.add_argument("--slot", action="append", help="已拍板参数，key=value，可多次")
    p9.add_argument("--authorize", action="store_true", help="授权 AI 自己定未定项")
    p9.add_argument("--model", default="")
    p9.add_argument("--round", type=int, default=1)
    p9.add_argument("--no-tool", action="store_true", help="不自动造工具")
    p9.add_argument("--out", default="", help="把指导文件写到这个路径")
    p9.add_argument("--json", action="store_true", help="只输出 JSON（agent 解析用）")
    p9.set_defaults(func=cmd_cycle)

    p10 = sub.add_parser("tools", help="工具自举：缺口 / 造 / 装")
    p10.add_argument("action", choices=["gaps", "draft", "install"])
    p10.add_argument("--name", default="")
    p10.add_argument("--file", default="", help="install 时读这个 .py 文件")
    p10.add_argument("--model", default="")
    p10.add_argument("--cross-model", default="", help="第二把尺子用哪家（默认换一家）")
    p10.add_argument("--json", action="store_true")
    p10.set_defaults(func=cmd_tools)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
