# -*- coding: utf-8 -*-
"""tests/run.py —— 知识库 / 计算器 / 引用闸门 的回归测试

判据都是"可证伪"的：
  · 计算器：与黄金值比，误差 <1%（黄金值来自公开公式手算）
  · 知识库：给定查询，期望条目必须出现在前 3
  · 引用闸门：该过的过、该拦的拦（阳阴双对照）

用法：python tests/run.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from forge.calc import basic          # noqa: E402
from forge import kb                  # noqa: E402
from forge.judge import cite          # noqa: E402

pass_n = fail_n = 0


def ok(name, cond, extra=""):
    global pass_n, fail_n
    if cond:
        pass_n += 1
        print("  OK   %s" % name)
    else:
        fail_n += 1
        print("  x    %s%s" % (name, ("  <- " + str(extra)) if extra else ""))


def close(got, want, tol=0.01):
    return want == 0 or abs(got - want) / abs(want) <= tol


print("=" * 66)
print("  [1] 计算器（对黄金值）")
print("=" * 66)
r = basic.trace_width_ipc2221(1.0, 10.0, 1.0, False)
ok("1A/10°C/1oz 外层 ≈ 0.300mm", close(r["value"], 0.300, 0.02), r["value"])
r2 = basic.trace_width_ipc2221(1.0, 10.0, 1.0, True)
ok("内层约为外层的 2~3 倍", 2.0 <= r2["value"] / r["value"] <= 3.0, r2["value"])
r3 = basic.microstrip_z0(0.30, 0.20, 0.035, 4.3)
ok("微带 0.30/0.20/4.3 ≈ 53.5Ω", close(r3["value"], 53.5, 0.02), r3["value"])
r4 = basic.stripline_z0(0.20, 0.40, 0.035, 4.3)
ok("带状 0.20/0.40/4.3 ≈ 39.3Ω", close(r4["value"], 39.3, 0.03), r4["value"])
r5 = basic.voltage_drop_mv(1.0, 50.0, 0.30, 1.0)
ok("1A/50mm/0.30mm 压降 ≈ 82mV", close(r5["value"], 81.9, 0.02), r5["value"])
r6 = basic.i2c_rise_time_ns(4700, 100)
ok("I²C 4.7k+100pF ≈ 398ns", close(r6["value"], 398.2, 0.02), r6["value"])
ok("→ 超 400kHz 的 300ns 限值", r6["value"] > 300, r6["value"])
r7 = basic.i2c_rise_time_ns(3300, 100)
ok("I²C 3.3k+100pF ≈ 280ns 合规", r7["value"] < 300, r7["value"])
r8 = basic.ne555_astable(10e3, 100e3, 10e-6)
ok("555 10k/100k/10µ ≈ 0.686Hz", close(r8["value"], 0.6857, 0.01), r8["value"])
r10 = basic.battery_runtime_h(500, 15)
ok("500mAh / 15mA ≈ 33.3h", close(r10["value"], 33.33, 0.02), r10["value"])
r11 = basic.battery_runtime_h(500, 15, 0.85)
ok("算上 85% 效率 ≈ 28.3h", close(r11["value"], 28.33, 0.02), r11["value"])

r9 = basic.diff_pair_note()
ok("差分阻抗不给数字（只给结论）", r9["value"] == 0.0 and "场求解" in r9["formula"] + str(r9["assumptions"]))

print()
print("=" * 66)
print("  [2] 知识库检索")
print("=" * 66)
CASES = [
    ("Type-C 插上没电 没有供电", ["K-ELEC-003", "K-LESSON-001"]),
    ("I2C 上拉 上升沿 太快", ["K-DIGI-001"]),
    ("回流 跨分割 地平面", ["K-PCB-002"]),
    ("555 频率 占空比", ["K-ANALOG-001"]),
    ("线宽 载流 温升", ["K-ELEC-001"]),
    ("过孔 换层 回流孔", ["K-PCB-004"]),
    ("555 锂电 停振 供电电压", ["K-PROTO-001"]),
    ("呼吸灯 方波 渐变", ["K-PROTO-002"]),
    ("续航 容量 平均电流", ["K-PROTO-004"]),
    ("ESD TVS 结电容", ["K-ELEC-007"]),
    ("SPI CPOL CPHA 时序", ["K-DIGI-003"]),
    ("晶振 负载电容 频偏", ["K-DIGI-005"]),
    ("继电器 续流 反峰", ["K-PROTO-005"]),
    ("散热 热过孔 QFN", ["K-PCB-008"]),
]
for q, want in CASES:
    hits = [e["id"] for e in kb.search(q, 3)]
    ok("%-22s → %s" % (q[:20], ",".join(hits)), any(w in hits for w in want), hits)
ok("知识库共 39 条（7 个域）", len(kb.load()) == 39, len(kb.load()))
ok("每条都有 evidence", all((e.get("evidence") or {}).get("source") for e in kb.load()))

print()
print("=" * 66)
print("  [3] 引用闸门（阳阴双对照）")
print("=" * 66)
good = """1A 走 0.30mm 外层线宽，温升约 10°C [K-ELEC-001]
用场求解复核：微带 0.30/0.20/4.3 得 53.5Ω [CALC:microstrip_z0]"""
g = cite.check(good)
ok("阳：带引用 → 通过", g.ok and not g.unknown, g.detail())

bad = """1A 走 0.30mm 就够了，不用算。
回流一定要连续。"""
b = cite.check(bad)
ok("阴：无引用 → 拦住", not b.ok, b.detail())

unk = """1A 用 0.30mm [K-NOTEXIST-999]"""
u = cite.check(unk)
ok("阴：引用不存在的条目 → 拦住", not u.ok and u.unknown, u.detail())

ext_ok = """继电器的线圈续流要用 1N4148，反向耐压按线圈电压 2 倍留余量 [EXT:常用继电器驱动电路惯例]"""
e1 = cite.check(ext_ok)
ok("阳：外部来源 [EXT:] 可作来源", e1.ok and len(e1.external) == 1, e1.detail())

calcbad = """阻抗 50Ω [CALC:no_such_calc]"""
c = cite.check(calcbad)
ok("阴：引用不存在的计算器 → 拦住", not c.ok and c.unknown, c.detail())

print()
print("=" * 66)
print("  [4] 复用闸门 C5（不重复造轮子）")
print("=" * 66)
from forge.judge import reuse      # noqa: E402
from forge.judge.gates import GATES  # noqa: E402

d1 = reuse.plan("算一下微带线阻抗")
ok("已有计算器 → REUSE 且可开工", d1.verdict == "reuse" and d1.ok, d1.verdict)
d2 = reuse.plan("写一个 3D 外壳渲染器")
ok("四路无候选 → BUILD 且不许开工", d2.verdict == "build" and not d2.ok, d2.verdict)
d3 = reuse.confirm(reuse.plan("写一个 3D 外壳渲染器"), "")
ok("BUILD 不给理由 → 拦住", not reuse.gate_check(d3)["passed"], d3.reason)
d4 = reuse.confirm(reuse.plan("写一个 3D 外壳渲染器"),
                   "查过 calc / kb / 官方 skill / 旧资产，均无现成方案，必须自研")
ok("BUILD 给了理由 → 放行", reuse.gate_check(d4)["passed"], d4.reason)
d5 = reuse.plan("解析 eprj3 工程格式")
ok("官方格式文档命中（不自己反推）",
   any(c["id"] == "R-OFFICIAL-EPRJ3-FMT" for c in d5.candidates),
   [c["id"] for c in d5.candidates])
ok("G-S0-01 已注册到判据表", any(g.id == "G-S0-01" for g in GATES))

print()
print("=" * 66)
print("  [5] 四模型接入：角色卡 / 能力矩阵 / 越权拦截 / 协同闭环")
print("=" * 66)
from forge.roles import ROLES, allowed, denied    # noqa: E402
from forge.roles.bus import Bus, Message, PermissionDenied  # noqa: E402
from forge.roles import runtime                  # noqa: E402

ok("四个角色都在", set(ROLES) == {"guide", "executor", "checker", "optimizer"}, list(ROLES))
ok("执行模型不能跑判据（不能自评）", denied("executor", "gates.run"))
ok("检查模型不能改工程（保持独立）", denied("checker", "project.write"))
ok("优化模型可写经验、但不可放宽判据",
   allowed("optimizer", "kb.write") and denied("optimizer", "gate.relax"))
ok("任何角色都不许放宽判据", all(denied(r, "gate.relax") for r in ROLES),
   [r for r in ROLES if not denied(r, "gate.relax")])
ok("指导模型能用知识库/计算器/复用检查",
   allowed("guide", "kb.search") and allowed("guide", "calc.trace_width_ipc2221")
   and allowed("guide", "reuse.plan"))

b = Bus()
try:
    b.send(Message("VERDICT", "executor", {"x": 1}))
    ok("执行模型发 VERDICT → 应被拒", False)
except PermissionDenied:
    ok("执行模型发 VERDICT → 被拒", True)
try:
    b.call("executor", "gates.run", lambda: 1)
    ok("执行模型调 gates.run → 应被拒", False)
except PermissionDenied:
    ok("执行模型调 gates.run → 被拒", True)

r1 = runtime.run("检查 case1 并修好", defect=True)
ok("注入故障 → 第 1 轮 REWORK", r1.rounds[0]["verdict"] == "REWORK", r1.rounds[0]["verdict"])
ok("第 2 轮 PASS", r1.final == "PASS", r1.final)
ok("状态机走过 REWORK 并落到 DONE",
   "REWORK" in r1.state_path and r1.state_path[-1] == "DONE", r1.state_path)
ok("优化模型沉淀了经验", len(r1.lessons) > 0, len(r1.lessons))
ok("总线出现 LESSON 与 TOOL_PROPOSAL",
   any(m["kind"] == "LESSON" for m in r1.bus_trace)
   and any(m["kind"] == "TOOL_PROPOSAL" for m in r1.bus_trace))

r2 = runtime.run("检查 case1 并修好", defect=False)
ok("干净状态 → 一轮 PASS（不打回）",
   len(r2.rounds) == 1 and r2.final == "PASS", r2.state_path)

print()
print("=" * 66)
print("  [6] 四本记忆 + 上下文注入")
print("=" * 66)
import os, tempfile                       # noqa: E402
_tmp = tempfile.mkdtemp(prefix="forge_mem_")
os.environ["FORGE_MEMORY_DIR"] = _tmp      # 用临时目录，别污染真记忆
from forge import memory                  # noqa: E402

ok("四个角色都有独立记忆", set(memory.ROLES) == {"guide", "executor", "checker", "optimizer"})
memory.append("guide", "requirement", "继电器板", "24V 输入，光耦隔离，8 路", tags=["relay"])
memory.append("guide", "decision", "已确认参数", "coil=24V 0.4W; input=3.3V")
memory.append("executor", "failure", "place_component", "库缺料时报 LACK_STOCK")
ok("写入后能读回（guide=2）", len(memory.load("guide")) == 2, memory.stats())
ok("executor 的记忆不会被 guide 读到", len(memory.load("guide")) == 2 and len(memory.load("executor")) == 1)
hits = memory.search("guide", "继电器")
ok("按语义检索命中", bool(hits) and hits[0]["key"] == "继电器板", [h["key"] for h in hits])
ctx = memory.context("guide", "继电器板", limit=4)
ok("上下文里含记忆内容", "继电器" in ctx and "已确认参数" in ctx, ctx[:60])
memory.user_set("style", "简洁")
ok("用户偏好写入并出现在上下文", "style=简洁" in memory.context("guide", "继电器", 3))
try:
    memory.load("nobody")
    ok("未知角色应报错", False)
except ValueError:
    ok("未知角色报错（记忆也讲权限）", True)

print()
print("=" * 66)
print("  [7] 常驻监控（优化模型的'眼睛'）")
print("=" * 66)
os.environ.setdefault("FORGE_MEMORY_DIR", _tmp)
from forge import serve as sv            # noqa: E402

sv.ACTIVITY.clear()
sv.WATCH["_cooldown"].clear()
ok("空窗口不报警", len(sv.watch_tick()) == 0)
ok("空窗口指标为 0", sv.watch_metrics()["n"] == 0)

# 正常：5 次成功、引用都过、耗时短
for _ in range(5):
    sv._record("ask", 8000, True, 2000, 0.004, cite_ok=True, model="m")
ok("健康数据不报警", len(sv.watch_tick(now=1000)) == 0)

# 引用失败率高
sv.ACTIVITY.clear()
for i in range(6):
    sv._record("ask", 9000, True, 2000, 0.004, cite_ok=(i == 0), model="m")   # 5/6 失败
fired = sv.watch_tick(now=2000)
ok("引用失败率 >50% → 报'引用率低'", any(a["rule"] == "引用率低" for a in fired),
   [a["rule"] for a in fired])

# 冷却：同一告警 30 分钟内不重复
fired2 = sv.watch_tick(now=2100)
ok("冷却生效（不刷屏）", not any(a["rule"] == "引用率低" for a in fired2))

# 错误率高
sv.ACTIVITY.clear()
for i in range(6):
    sv._record("ask", 5000, i < 3, 1000, 0.002, cite_ok=True, model="m")
fired3 = sv.watch_tick(now=99999)
ok("错误率 >20% → 报'错误率高'", any(a["rule"] == "错误率高" for a in fired3),
   [a["rule"] for a in fired3])
ok("告警写进 optimizer 记忆",
   any(m.get("kind") == "alert" for m in memory.load("optimizer")))

print()
print("=" * 66)
print("  ==> %s   （%d 通过 / %d 失败）" % ("PASS" if fail_n == 0 else "FAIL", pass_n, fail_n))
print("=" * 66)
sys.exit(0 if fail_n == 0 else 1)
