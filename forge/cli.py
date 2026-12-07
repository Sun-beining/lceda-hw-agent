# -*- coding: utf-8 -*-
"""forge.cli —— 唯一入口

    python -m forge check                 # 体检：工具注册表 + 判据 + 审计
    python -m forge probe                 # 探针：客户端/CLI 是否可用
    python -m forge run --case case1_555  # 跑一个案例（当前只跑骨架空转）

设计原则：**退出码要能透传**。CI 和 agent 都不能假装通过。
"""
from __future__ import annotations

import argparse
import sys
from typing import Any, Dict, List

from . import kb
from .calc import basic as calc
from .core.loop import Budget, Loop, Step
from .judge import reuse as reuse_mod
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

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
