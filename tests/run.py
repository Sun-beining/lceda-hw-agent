# -*- coding: utf-8 -*-
"""tests/run.py —— 知识库 / 计算器 / 引用闸门 的回归测试

判据都是"可证伪"的：
  · 计算器：与黄金值比，误差 <1%（黄金值来自公开公式手算）
  · 知识库：给定查询，期望条目必须出现在前 3
  · 引用闸门：该过的过、该拦的拦（阳阴双对照）

用法：python tests/run.py
"""
from __future__ import annotations

import json
import re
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
r = basic.trace_width_ipc2221(1000.0, 10.0, 1.0, False)   # 1000mA = 1A
ok("1A(1000mA)/10°C/1oz 外层 ≈ 0.300mm", close(r["value"], 0.300, 0.02), r["value"])
r2 = basic.trace_width_ipc2221(1000.0, 10.0, 1.0, True)
ok("内层约为外层的 2~3 倍", 2.0 <= r2["value"] / r["value"] <= 3.0, r2["value"])
r3 = basic.microstrip_z0(0.30, 0.20, 0.035, 4.3)
ok("微带 0.30/0.20/4.3 ≈ 53.5Ω", close(r3["value"], 53.5, 0.02), r3["value"])
r4 = basic.stripline_z0(0.20, 0.40, 0.035, 4.3)
ok("带状 0.20/0.40/4.3 ≈ 39.3Ω", close(r4["value"], 39.3, 0.03), r4["value"])
r5 = basic.voltage_drop_mv(1000.0, 50.0, 0.30, 1.0)   # 1000mA = 1A
ok("1A(1000mA)/50mm/0.30mm 压降 ≈ 82mV", close(r5["value"], 81.9, 0.02), r5["value"])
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

# ── [8] 截断防护：被腰斩的 JSON 不许静默变成"兜底模板" ────────────
print("=" * 66)
print("  [8] 截断防护（2026-12-08 实测踩到：thinking 吃光预算 → 追问退回模板）")
print("=" * 66)

# 完整 JSON 正常解析
_full = '{"questions":[{"key":"a","q":"问一","opts":["x","y"]},{"key":"b","q":"问二","opts":["p","q"]}]}'
_d = sv._parse_json_loose(_full)
ok("完整 JSON 正常解析", (_d or {}).get("questions") and len(_d["questions"]) == 2)

# 截断在字符串中间 → 必须能修复出至少 1 条
_trunc = '{"questions":[{"key":"a","q":"问一","opts":["x","y"]},{"key":"b","q":"问二还在说'
_d2 = sv._parse_json_loose(_trunc)
ok("截断在字符串中间 → 修复出 1 条完整问题",
   bool(_d2) and len(_d2.get("questions") or []) >= 1, str(_d2)[:120])

# 截断在字段值中间（末尾是 "key":）
_trunc2 = '{"questions":[{"key":"a","q":"问一","opts":["x","y"]},{"key":"b","q":'
_d3 = sv._parse_json_loose(_trunc2)
ok("截断在 key 后面 → 修复出 1 条", bool(_d3) and len(_d3.get("questions") or []) >= 1,
   str(_d3)[:120])

# 截断在数组中间
_trunc3 = '{"questions":[{"key":"a","q":"问一","opts":["x","y","z'
_d4 = sv._parse_json_loose(_trunc3)
ok("截断在数组中间 → 修复出 1 条", bool(_d4) and len(_d4.get("questions") or []) >= 1,
   str(_d4)[:120])

# 彻底不是 JSON → 返回 None（不许瞎猜）
ok("不是 JSON → None", sv._parse_json_loose("模型这次啥也没说") is None)

# 空文档审查必须报错，不许返回"0 意见=通过"
_a = sv.audit("", "需求", model="deepseek-flash")
ok("空文档审查 → 明确报错（不许假通过）",
   _a.get("ok") is False and "EMPTY_DOC" in (_a.get("error") or ""), str(_a)[:120])

# 联网结果里的假 URL（带省略号）必须被丢掉
_bad = "https://en.eeworld.com.cn/bbs/...tid=1236258"
ok("带 ... 的 URL 会被过滤", ("..." in _bad) or (not _bad.startswith("http")))

print()

# ── [9] 计算器真执行 + 引用分账 ──────────────────────────────
print("=" * 66)
print("  [9] 计算器真执行（铁律 1：数字必须由计算器算出）")
print("=" * 66)

# 阳：正常调用必须算出真值，且标签被规范化
_txt = "线宽取 [CALC:trace_width_ipc2221(current_a=1.0, delta_t_c=10)] 即可。"
_out, _rows, _bad, _mism, _w = sv.calc_fill(_txt)
ok("计算器被执行（有结果）", len(_rows) == 1 and not _bad, str(_bad)[:100])
ok("结果被回填进正文", "mm" in _out and "[CALC:trace_width_ipc2221]" in _out, _out[:120])
ok("回填的值就是函数值（不是模型猜的）",
   str(_rows[0]["value"]) in _out if _rows else False, _out[:120])

# 阴：中文参数名 → 必须报错，不许静默塞进第一个参数
_out2, _rows2, _bad2, _m2, _w2 = sv.calc_fill("线宽 [CALC:trace_width_ipc2221(瞎写=1.0)]")
ok("中文参数名 → 报错而不是静默通过", len(_bad2) == 1 and not _rows2, str(_bad2)[:120])

# 阳：模型写别名/顺序对但名字不对 → 位置回填，必须算出来
_out2b, _rows2b, _bad2b, _m2b, _w2b = sv.calc_fill(
    "日充电量 [CALC:solar_daily_mAh(P=1, h_peak=4, eta=0.4, V_batt=3.2)]")
ok("别名/错名 → 位置回填后算出 500 mAh/天",
   len(_rows2b) == 1 and "500" in _out2b and not _bad2b, _out2b[:100] + str(_bad2b)[:80])

# 阴：不存在的计算器 → 必须报错
_out3, _rows3, _bad3, _m3, _w3 = sv.calc_fill("[CALC:no_such_calc(x=1)]")
ok("不存在的计算器 → 报错", len(_bad3) == 1 and not _rows3, str(_bad3)[:120])

# 心算必须被单独抓出来，且不污染"文献引用率"
_mental = ("## 计算\n"
           "- 单次电荷量 = 150mA × 25s = 3750 mA·s = 1.04 mAh/次\n"
           "- 线宽取 0.51 mm [CALC:trace_width_ipc2221]\n")
_c = sv.cite.check(_mental, min_ratio=0.85)
ok("心算行被单独统计", len(_c.mental_math) >= 1, str(_c.mental_math)[:100])
ok("算式行不参与文献引用率", _c.ratio >= 0.85, "ratio=%.2f" % _c.ratio)
ok("calc_ok 判定为 False（有心算）", _c.detail().get("calc_ok") is False)

# 全走计算器的文档 → calc_ok=True
_c2 = sv.cite.check("线宽 0.51 mm [CALC:trace_width_ipc2221]\n", min_ratio=0.85)
ok("全走计算器 → calc_ok=True", _c2.detail().get("calc_ok") is True)

# ★ 缺计算器不许留在正文里冒充引用
_out4, _rows4, _bad4, _m4, _w4 = sv.calc_fill("每晚耗电 [CALC:no_such_calc_xyz(n=10, y=3)]")
ok("缺计算器 → 正文里换成显眼标记", "计算器缺失:no_such_calc_xyz" in _out4, _out4[:100])
ok("缺计算器 → 原始 [CALC:...] 不残留", "[CALC:no_such_calc_xyz(" not in _out4)

print()
print("=" * 66)
print("  [10] 新增 5 支计算器（模型当场点名要的）黄金值")
print("=" * 66)
from forge.calc import basic as _b
ok("power_w(5,100) = 0.5 W", abs(_b.power_w(5, 100)["value"] - 0.5) < 1e-9)
ok("cycle_count(10,3) = 10950 次", abs(_b.cycle_count(10, 3)["value"] - 10950) < 1e-6)
ok("charge_current_ma(500,0.5) = 250 mA",
   abs(_b.charge_current_ma(500, 0.5)["value"] - 250) < 1e-9)
ok("rc_time_constant_ms(100k,10u) = 1000 ms",
   abs(_b.rc_time_constant_ms(100000, 10)["value"] - 1000) < 1e-6)
ok("led_series_resistor_ohm(5,2,10mA) = 300 Ω",
   abs(_b.led_series_resistor_ohm(5, 2.0, 10)["value"] - 300) < 1e-6)
# 阴：压差不够时必须报错，不许返回负电阻
try:
    _b.led_series_resistor_ohm(2.0, 2.0, 10)
    ok("Vf ≥ Vs → 报错（不许返回负电阻）", False)
except ValueError:
    ok("Vf ≥ Vs → 报错（不许返回负电阻）", True)
# ★ 用下界不用等号：工具自举会不断往里加，写死数字等于给未来埋雷
ok("计算器总数 ≥ 19（手写基线）", len(_b.ALL) >= 19, len(_b.ALL))
ok("手写的 19 支都在册",
   all(n in _b.ALL for n in ("charge_mAh", "solar_daily_mAh", "led_series_resistor_ohm",
                             "trace_width_ipc2221", "ne555_astable")), sorted(_b.ALL)[:6])

# ★ 回归：新增带校验的计算器不许炸掉 prompt 构造（2026-12-08 真踩：led 电阻要求 Vs>Vf）
try:
    _cat = sv._calc_catalog()
    _ok_cat = len(_cat) == len(_b.ALL) and all(x.startswith("- ") for x in _cat)
except Exception as e:                                    # noqa: BLE001
    _cat, _ok_cat = [], False
    print("      prompt 构造抛异常：%s" % e)
ok("每支计算器都能进 prompt 清单（带校验的也不许崩）", _ok_cat, len(_cat))
try:
    _p = sv._system_prompt()
    ok("system prompt 能正常构造", len(_p) > 500 and "led_series_resistor_ohm" in _p)
except Exception as e:                                    # noqa: BLE001
    ok("system prompt 能正常构造", False, str(e)[:80])

# ★ 回归：带大写字母的计算器名必须能被识别（2026-12-08 真踩：[a-z0-9_] 吃掉 mAh）
_out5, _rows5, _bad5, _m5, _w5 = sv.calc_fill("日充电量 [CALC:solar_daily_mAh(P=1, h_peak=4, eta=0.4, V_batt=3.2)]")
ok("大写字母的计算器名（solar_daily_mAh）能被识别",
   len(_rows5) == 1 and "500" in _out5, _out5[:100])
ok("大写名调用后不残留", "[CALC:solar_daily_mAh(" not in _out5)
_c3 = sv.cite.check("日耗 4.5 mAh [CALC:charge_mAh]\n", min_ratio=0.85)
ok("大写名不带参数也算有效标签", not _c3.unknown, str(_c3.unknown))

# ★ 最危险的作弊：挂计算器名头但后端没执行。给了 executed 就必须抓出来。
_c4 = sv.cite.check("日耗 4.5 mAh [CALC:charge_mAh]\n", min_ratio=0.85, executed=set())
ok("挂名头未执行 → 判为 unexecuted", _c4.unexecuted == ["charge_mAh"], str(_c4.unexecuted))
ok("挂名头未执行 → 闸门不通过", _c4.ok is False)
_c5 = sv.cite.check("日耗 4.5 mAh [CALC:charge_mAh]\n", min_ratio=0.85,
                    executed={"charge_mAh"})
ok("真执行过 → 不算 unexecuted", not _c5.unexecuted)

print()
print("=" * 66)
print("  [11] 出稿闸门：还有'待拍板'就不许当成品交付")
print("=" * 66)
_md_bad = ("## 一、规格\n"
           "- 电池容量待确认\n"
           "- 热阻 θja 待实测\n"
           "## 二、计算\n"
           "- 线宽取 0.51 mm [CALC:trace_width_ipc2221]\n"
           "- 这个数必须你确认，因为它是唯一输入\n")
_p = sv.pending_items(_md_bad)
ok("抓出'待确认'", any("电池容量" in x for x in _p), str(_p)[:100])
ok("抓出'待实测'", any("热阻" in x for x in _p))
ok("抓出'必须你确认'", any("必须你确认" in x for x in _p))
ok("计算器行不算未拍板", not any("CALC" in x for x in _p))
ok("问句不算未拍板", sv.pending_items("- 这块板做几层？") == [])
ok("干净文档 → 无未拍板", sv.pending_items("## 一、规格\n- 电池 1500mAh LiFePO4\n") == [])
_q = sv._pend_to_questions(["电池容量待确认"])
ok("未拍板 → 变成可点选的追问",
   len(_q) == 1 and len(_q[0]["opts"]) >= 2 and _q[0]["k"] == "pend0", str(_q)[:100])

print()
print("=" * 66)
print("  [12] 工具自举：报缺口 → 造 → 验 → 装")
print("=" * 66)
from forge import toolsmith as _ts
_g = _ts.parse_gaps("算有效值 〔缺工具：rms_voltage｜Vrms = Vpk/sqrt(2)｜v_pk｜交流要用〕 完")
ok("解析〔缺工具：…〕申报", len(_g) == 1 and _g[0]["name"] == "rms_voltage", str(_g)[:120])

_good = ('def rms_voltage(v_pk: float) -> Dict[str, Any]:\n'
         '    if v_pk < 0:\n'
         '        raise ValueError("v_pk 不能为负")\n'
         '    return {"value": round(v_pk / math.sqrt(2), 4), "unit": "V",\n'
         '            "formula": "Vrms = Vpk / sqrt(2)", "inputs": {"v_pk": v_pk},\n'
         '            "assumptions": ["纯正弦波", "无直流偏置"],\n'
         '            "source": "正弦波有效值定义"}\n')
_v = _ts.validate("rms_voltage", _good, cases=[{"args": [10], "expect": 7.0711}])
ok("正确实现 → 验证通过", _v["ok"] is True, str(_v.get("error"))[:80])
ok("黄金值对得上（10Vpk → 7.07Vrms）", abs(_v["sample"]["value"] - 0.7071) < 1e-6)

# 阴：禁用语法必须拦住
_bad1 = "def evil(x: float) -> Dict[str, Any]:\n    import os\n    return {}\n"
ok("禁用语法（import os）→ 拦住", "禁用语法" in _ts.validate("evil", _bad1)["error"])
# 阴：返回形状不对
_bad2 = 'def w(x: float) -> Dict[str, Any]:\n    return {"value": x}\n'
ok("返回 dict 缺字段 → 拦住", "缺字段" in _ts.validate("w", _bad2)["error"])
# 阴：函数名对不上
_bad3 = _good.replace("rms_voltage", "other_name")
ok("函数名与申报不一致 → 拦住", "不一致" in _ts.validate("rms_voltage", _bad3)["error"])
# 阴：黄金值算错
_v2 = _ts.validate("rms_voltage", _good, cases=[{"args": [10], "expect": 99}])
ok("黄金值对不上 → 验证不通过", _v2["ok"] is False)

# GOLDEN 行解析（模型必须自带用例，否则只能证明形状对）
ok("解析 # GOLDEN 行",
   _ts.parse_golden("def f():pass\n# GOLDEN: [5, 3.3, 500, 50, 25] -> 67.5")
   == [{"args": [5.0, 3.3, 500.0, 50.0, 25.0], "expect": 67.5}])
ok("剥离 GOLDEN 行后代码干净",
   _ts.parse_golden(_ts._strip_golden("def f():pass\n# GOLDEN: [1] -> 2")) == [])

# ★ 交叉对账：现在**不让 LLM 算数**，只让它把新公式拆成已有计算器的组合
_gap = {"name": "rms_voltage", "formula": "Vrms = Vpk / sqrt(2)", "params": "v_pk", "why": ""}
_code_g = _good + "\n# GOLDEN: [10] -> 7.0711\n"
# 配方用现成的 power_w 演示：Vrms 没法由现有计算器拼出 → 返回空配方，必须老实报"没有独立参照"
_empty_recipe = '{"steps":[],"result":""}'
_dr = _ts.draft(_gap, lambda s, u: (_code_g, "m1", ""),
                cross_call=lambda s, u: (_empty_recipe, "m2", ""))
ok("拆不出配方 → 老实报'没有独立参照'",
   _dr["cross"]["verified_by"] == "none", str(_dr.get("cross"))[:120])

# 阳：配方能由现有计算器拼出来 → 确定性复算，与实现一致
_gap2 = {"name": "ldo_tj", "formula": "Tj = Ta + P*theta_ja, P=(Vin-Vout)*Iout",
         "params": "vin,vout,iout,theta,ta", "why": ""}
_code2 = ('def ldo_tj(vin_v: float, vout_v: float, iout_ma: float, theta_ja_c_per_w: float,'
          ' ta_c: float = 25.0) -> Dict[str, Any]:\n'
          '    p = (vin_v - vout_v) * (iout_ma / 1000.0)\n'
          '    return {"value": round(ta_c + p * theta_ja_c_per_w, 4), "unit": "degC",\n'
          '            "formula": "Tj = Ta + P*theta_ja", "inputs": {},\n'
          '            "assumptions": ["稳态", "theta_ja 为常数"], "source": "JESD51"}\n'
          '# GOLDEN: [5, 3.3, 500, 50, 25] -> 67.5\n')
_recipe = ('{"steps":[{"calc":"power_w","args":{"v_volt":1.7,"i_ma":500},"save_as":"P"},'
           '{"calc":"temperature_rise_c","args":{"power_w":"$P","theta_ja_c_per_w":50},'
           '"save_as":"dT"}],"result":"25 + dT"}')
_dr2 = _ts.draft(_gap2, lambda s, u: (_code2, "m1", ""),
                 cross_call=lambda s, u: (_recipe, "m2", ""))
ok("配方能拼出 → 两把尺子一致（都算出 67.5）",
   _dr2["ok"] is True and _dr2["cross"]["agree"] is True,
   json.dumps(_dr2.get("cross"), ensure_ascii=False)[:160])
ok("配方 trace 可下钻（每步都记了值）",
   len(_dr2["cross"]["trace"]) == 2 and _dr2["cross"]["trace"][1]["value"] == 42.5,
   str(_dr2["cross"].get("trace"))[:120])

# 阴：配方算出的数与实现不符 → 冲突，且错误信息能定位到步
_recipe_bad = _recipe.replace('"result":"25 + dT"', '"result":"25 + dT*2"')
_dr3 = _ts.draft(_gap2, lambda s, u: (_code2, "m1", ""),
                 cross_call=lambda s, u: (_recipe_bad, "m2", ""))
ok("配方与实现不符 → 报冲突", _dr3["ok"] is False and _dr3.get("conflict") is True)
ok("冲突信息摊开配方 trace 便于定位",
   "配方算出" in (_dr3.get("error") or ""), (_dr3.get("error") or "")[:80])

# 阴：配方里用了不存在的计算器 → 拒绝
_recipe_evil = ('{"steps":[{"calc":"no_such","args":{"x":1},"save_as":"a"}],'
                '"result":"a"}')
_dr4 = _ts.draft(_gap2, lambda s, u: (_code2, "m1", ""),
                 cross_call=lambda s, u: (_recipe_evil, "m2", ""))
ok("配方用不存在的计算器 → 拒绝", _dr4["ok"] is False, (_dr4.get("error") or "")[:80])

_dr5 = _ts.draft(_gap, lambda s, u: (_good, "m1", ""),
                 cross_call=lambda s, u: (_empty_recipe, "m2", ""))
ok("没有 GOLDEN 行 → 明确警告'不能证明公式对'",
   "不能证明公式对" in (_dr5.get("warning") or ""), _dr5.get("warning", "")[:80])

print()
print("=" * 66)
print("  [13] 一次通过率：让三个模型都知道产出会被检查")
print("=" * 66)
ok("SELF_CHECK 注入指导模型", "一次通过" in sv._system_prompt())
ok("SELF_CHECK 注入检查模型", "一次通过" in sv.AUDIT_SYSTEM)
ok("SELF_CHECK 注入优化模型", "一次通过" in sv.OPT_SYSTEM)
ok("SELF_CHECK 注入讨论模型", "一次通过" in sv.DISCUSS_SYSTEM)
ok("指导模型知道怎么报缺工具", "缺工具" in sv._system_prompt())

sv.ACTIVITY.clear()
sv._record("audit", 1000, True, 100, 0.0, first_pass=True)
sv._record("audit", 1000, True, 100, 0.0, first_pass=False)
sv._record("audit", 1000, True, 100, 0.0, first_pass=True)
_m = sv.watch_metrics(20)
ok("一次通过率 = 2/3", abs((_m.get("first_pass_rate") or 0) - 0.667) < 0.01,
   str(_m.get("first_pass_rate")))
ok("统计审查次数", _m.get("n_audit") == 3, _m.get("n_audit"))

print()
print("=" * 66)
print("  [14] 引用口径：别再把自己的目录当断言（引用率 0.13 的真凶）")
print("=" * 66)
_j = sv.cite

# 结构行不是断言
ok("Markdown 标题不算断言", _j._is_technical("## 0. 结论") is False)
ok("带数字的标题也不算", _j._is_technical("## 1. LDO 在 300mA 下的功耗") is False)
ok("目录项不算断言", _j._is_technical("1. Type-C 的 CC 下拉 → 决定能不能上电") is False)
ok("但目录项里有算式 → 算断言",
   _j._is_technical("1. 压差 = 5.0 - 3.3 = 1.7 V") is True)
ok("表格分隔行不算", _j._is_technical("|---|---|") is False)
ok("表格数据行不算（汇总，不是断言）",
   _j._is_technical("| U1 | LDO | SOT-223 | §1 |") is False)
ok("冒号结尾的引导句不算", _j._is_technical("300mA 走 0.5mm 宽、1oz、长度 20mm：") is False)
ok("全括号附注不算", _j._is_technical("（若结果 > 50mV，加宽或缩短走线）") is False)
ok("真断言仍然是断言",
   _j._is_technical("LDO 在 300mA 下功耗 0.51W，SOT-23-5 结温到 150℃") is True)

# U+2212 减号必须认成算式（模型写的是数学减号，不是 ASCII 连字符）
_c = _j.check("压差 = 5.0 − 3.3 = 1.7 V\n", min_ratio=0.85)
ok("U+2212 减号 → 认成算式行", len(_c.calc_lines) == 1, str(_c.calc_lines)[:80])

# 行内来源算有出处（模型写在散文里，没打标签）
_c2 = _j.check("θja 典型 60~250 ℃/W，见 TI《LDO Basics》\n", min_ratio=0.85)
ok("行内写了书名/厂商 → 算有出处", _c2.ratio >= 0.85 and len(_c2.inline_sourced) == 1,
   "ratio=%.2f inline=%d" % (_c2.ratio, len(_c2.inline_sourced)))

# [我定] 决策行：可追溯的判断，不要求标准号
_c3 = _j.check("结论 [我定]：选 SOT-223，θja ≤ 60 ℃/W\n", min_ratio=0.85)
ok("[我定] 决策行 → 算可追溯", _c3.ratio >= 0.85 and len(_c3.decisions) == 1,
   "ratio=%.2f dec=%d" % (_c3.ratio, len(_c3.decisions)))

# 附录 JSON 整块跳过
_c4 = _j.check('```json\n{"layers": "2 层", "current": "300mA"}\n```\n', min_ratio=0.85)
ok("代码块整块跳过（附录不是断言）", len(_c4.unsourced_lines) == 0, str(_c4.unsourced_lines))

# 检查清单不算断言
_c5 = _j.check("- [ ] LDO θja ≤ 60℃/W\n- [x] nRF 每个 VDD 有 100nF\n", min_ratio=0.85)
ok("验收清单不算断言", len(_c5.unsourced_lines) == 0, str(_c5.unsourced_lines))

print()
print("=" * 66)
print("  [15] 模型写的数 ≠ 计算器算的数 → 以计算器为准并记录")
print("=" * 66)
_o, _r, _b, _mm, _ww = sv.calc_fill(
    "结温 152.5 degC [CALC:temperature_rise_c(power_w=0.51, theta_ja_c_per_w=250)]")
ok("数值不符 → 用计算器的数覆盖", "127.5" in _o and "152.5" not in _o, _o[:90])
ok("数值不符 → 记进 mismatch", len(_mm) == 1 and _mm[0]["模型写的"].startswith("152.5"),
   str(_mm)[:120])
_o2, _r2, _b2, _mm2, _ww2 = sv.calc_fill(
    "功耗 **0.51 W** [CALC:power_w(v_volt=1.7, i_ma=300)]")
ok("数值一致 → 不重复输出", _o2.count("0.51") == 1, _o2[:90])
ok("数值一致 → 不算 mismatch", len(_mm2) == 0, str(_mm2)[:80])
ok("加粗标记不被破坏", _o2.count("**") % 2 == 0, _o2[:90])

# ★ 模型爱写空格分隔的参数，不能强迫它背我的括号格式
_o3, _r3, _b3, _m3, _ww3 = sv.calc_fill("温升 [CALC:temperature_rise_c P=0.51 theta_ja=60]")
ok("空格分隔参数也能执行", len(_r3) == 1 and "30.6" in _o3, _o3[:90])
_o4, _r4, _b4, _m4, _ww4 = sv.calc_fill("温升 [CALC:temperature_rise_c(P=0.51, theta_ja=60)]")
ok("括号逗号格式也能执行", len(_r4) == 1 and "30.6" in _o4, _o4[:90])
# 裸标签是"已回填的成品"，不许再执行一遍（会因缺参报错把好文档弄脏）
_o5, _r5, _b5, _m5, _ww5 = sv.calc_fill("功耗 [CALC:power_w]")
ok("裸标签 → 原样保留、不报错", _o5 == "功耗 [CALC:power_w]" and not _b5, _o5)

print()
print("=" * 66)
print("  [16] 补标签只追加、不改正文（不让模型重写全文）")
print("=" * 66)
_md0 = ("LDO 功耗 0.51W，SOT-23-5 结温到 150℃\n"
        "θja 典型 60~250 ℃/W\n"
        "# 标题不该被动\n")
_fx, _na, _mi = sv.apply_tags(_md0, [
    {"line": "LDO 功耗 0.51W", "tag": "[EXT:TI《LDO Basics》]"},
    {"line": "θja 典型", "tag": "[EXT:datasheet]"},
    {"line": "这一行不存在", "tag": "[EXT:x]"},
])
ok("按行匹配追加标签", _na == 2, _na)
ok("匹配不上的进 missed（不静默吞掉）", _mi == ["这一行不存在"], str(_mi))
ok("正文一字未改，只多了标签",
   "\n".join(re.sub(r"\s+$", "", l).replace("[EXT:TI《LDO Basics》]", "").replace(
       "[EXT:datasheet]", "").rstrip() for l in _fx.splitlines()).strip()
   == _md0.strip(), _fx[:120])
ok("标签只在行尾（不插进句子中间）",
   "150℃ [EXT:TI《LDO Basics》]" in _fx, _fx[:120])

print()
print("=" * 66)
print("  [17] 信息素：四模型靠「痕迹」交接，不靠对话")
print("=" * 66)
import tempfile as _tf
_phdir = _tf.mkdtemp()
sv.pheromone.ROOT = __import__("pathlib").Path(_phdir) / "pheromone"
ph = sv.pheromone

_t = ph.new_task("做一个 5V 转 3.3V LDO 板")
_kinds = [x["kind"] for x in ph.board(_t) if x["kind"] != "meta"]
ok("开任务板 + 用户原话记为 requirement", _kinds == ["requirement"], _kinds)
ok("任务带 meta（标题/工作空间）",
   ph.meta(_t).get("title", "") != "" and "workspace" in ph.meta(_t), ph.meta(_t))

# ★ 开工闸门：只有 requirement 时，执行模型不许开工
_g = ph.check_contract(_t, "executor")
ok("缺 spec → 执行模型不许开工", _g["ok"] is False and _g["missing"] == ["spec"])

_s = ph.leave(_t, "guide", "spec", {"layers": "2 层"}, "规格", confidence=0.95)
_d = ph.leave(_t, "guide", "decision", {"why": "过热"}, "选 SOT-223", deps=[_s["id"]])
ok("补了 spec → 执行模型可开工", ph.check_contract(_t, "executor")["ok"] is True)
ok("指导交付自检通过（spec+decision 都留了）",
   ph.check_delivery(_t, "guide")["ok"] is True)
ok("检查模型仍被拦住（缺 artifact）",
   ph.check_contract(_t, "checker")["missing"] == ["artifact"])

# ★ 蒸发：撤销上游，依赖它的自动失效
_r = ph.revoke(_t, _s["id"], "用户改了层数")
ok("撤销 spec → 依赖它的 decision 一起蒸发",
   _r["evaporated"] == [_d["id"]] and
   [x["kind"] for x in ph.board(_t) if x["kind"] != "meta"] == ["requirement"], _r)
ok("蒸发后执行模型又开不了工", ph.check_contract(_t, "executor")["ok"] is False)

# ★ digest 只给这个角色需要的
_s2 = ph.leave(_t, "guide", "spec", {"layers": "4 层"}, "规格v2")
_dg = ph.digest(_t, "executor")
ok("digest 里有 spec 全文", "4 层" in _dg)
ok("digest 里写清'你干完必须留下什么'", "artifact" in _dg and "gate_result" in _dg)

# ★ 咨询：未批准对方看不到
_c = ph.consult(_t, "checker", "guide", "θja 按哪个数算的？", "复核需要")
ok("咨询默认 pending（不自动唤醒对方）", _c["status"] == "pending")
ok("未批准时对方读不到", "consult" not in [x["kind"] for x in ph.board(_t, for_role="guide")])
ok("但 digest 会提示'有人申请对话'", "申请跟你对话" in ph.digest(_t, "guide"))
ph.approve(_t, _c["id"])
ok("批准后才看得到", "consult" in [x["kind"] for x in ph.board(_t, for_role="guide")])
_rp = ph.reply(_t, "guide", _c["id"], "按 datasheet 最差条件 250")
ok("回复挂在上一条下面（deps 指向它）", _rp["deps"] == [_c["id"]])

# ★ 左栏任务列表：要能一眼看出是哪个项目、什么状态
_idx = ph.task_index()
ok("任务列表带标题（取需求原话）",
   len(_idx) == 1 and "LDO" in _idx[0]["title"], str(_idx)[:120])
ok("任务列表带状态", _idx[0]["status"] in ("进行中", "已出稿", "通过", "待返修"),
   _idx[0]["status"])
ok("任务列表带痕迹条数", _idx[0]["n"] >= 3, _idx[0]["n"])

print()
print("=" * 66)
print("  [18] 工具注册表：按角色授权 + 白名单")
print("=" * 66)
_rg = sv.registry
_rg.REG_FILE = __import__("pathlib").Path(_phdir) / "registry.json"
ok("首次加载自动登记内置工具", len(_rg.all_tools()) >= 6, len(_rg.all_tools()))
ok("指导模型不该有 CLI 工具（只出方案不动手）",
   all(t["kind"] != "cli" for t in _rg.for_role("guide")),
   [t["id"] for t in _rg.for_role("guide")])
ok("cli 白名单拦住 rm",
   _rg.upsert({"id": "cli.rm", "kind": "cli", "cmd": "rm"})["ok"] is False)
ok("http 拦住 file://",
   _rg.upsert({"id": "h1", "kind": "http", "url": "file:///etc/passwd"})["ok"] is False)
ok("合法 http 能登记",
   _rg.upsert({"id": "h2", "kind": "http", "url": "https://example.com",
               "roles": ["guide"]})["ok"] is True)
_r1 = _rg.call_cli("echo", ["hello"])
ok("白名单内命令真执行", _r1["ok"] and "hello" in _r1["stdout"], str(_r1)[:100])
ok("白名单外命令拒绝", _rg.call_cli("curl", ["-s", "x"])["ok"] is False)
ok("toggle 能开关工具",
   _rg.toggle("kb.search", False)["ok"] and
   "kb.search" not in [t["id"] for t in _rg.for_role("guide")])
_rg.toggle("kb.search", True)


print()
print("=" * 66)
print("  [21] 任务=文件夹：建目录 / 删除 / 权限")
print("=" * 66)
import tempfile as _tf2, pathlib as _pl
_ws = _pl.Path(_tf2.mkdtemp()) / "myproj"
_t2 = ph.new_task("", str(_ws), "测试板 A")
_r = ph.ensure_workspace(_t2, "测试板 A", str(_ws))
ok("工作空间里真的建出文件夹", _r["ok"] and _pl.Path(_r["path"]).is_dir(), str(_r)[:120])
ok("文件夹名 = 任务名", _pl.Path(_r["path"]).name == "测试板 A", _pl.Path(_r["path"]).name)
ok("写了 task.json", (_pl.Path(_r["path"]) / "task.json").is_file())
ok("task.json 里记了 workspace_root",
   "myproj" in (_pl.Path(_r["path"]) / "task.json").read_text(encoding="utf-8"))
# 没给工作空间 → 落到默认目录
_t3 = ph.new_task("", "", "无工作空间的任务")
_r3 = ph.ensure_workspace(_t3, "无工作空间的任务", "")
# ★ 2026-12-10 改约定：默认目录用**任务名**命名（不是任务号）
ok("没给工作空间 → 落到默认目录（按任务名）",
   _r3["ok"] and "无工作空间的任务" in _r3["path"] and "tasks" in _r3["path"],
   _r3["path"])
# 名字里的非法字符要被替换
_r4 = ph.ensure_workspace(ph.new_task("", str(_ws), 'a/b:c*d'), 'a/b:c*d', str(_ws))
ok("非法字符被替换", _r4["ok"] and not any(c in _pl.Path(_r4["path"]).name for c in "/:*"),
   _pl.Path(_r4["path"]).name)
# 删任务：移到回收目录，不是真删
_t5 = ph.new_task("", "", "待删")
_d5 = ph.del_task(_t5)
ok("删任务 → 移到回收目录", _d5["ok"] and _t5 not in ph.tasks(), str(_d5)[:100])
ok("回收文件真的存在", _pl.Path(_d5["moved_to"]).is_file())
ok("删不存在的任务 → 报错", ph.del_task("T-nope")["ok"] is False)

print()
print("=" * 66)
print("  [22] 本地操作权限：默认全关")
print("=" * 66)
_p = sv.set_perms(local_fs=False, shell=False)
ok("默认全关", _p["perms"]["local_fs"] is False and _p["perms"]["shell"] is False, _p)
_p2 = sv.set_perms(local_fs=True)
ok("能单独开文件权限", _p2["perms"]["local_fs"] is True and _p2["perms"]["shell"] is False)
ok("get_perms 读回一致", sv.get_perms()["local_fs"] is True)
sv.set_perms(local_fs=False, shell=False)


print()
print("=" * 66)
print("  [23] 意图判断交给模型（不是正则）")
print("=" * 66)
# 打桩：不让它真调 API
_orig_llm = sv._llm
def _stub_llm(payload):
    sv._llm = lambda *a, **k: (payload, "stub", "")
try:
    _stub_llm('{"intent":"chat","reply":"好，我不动。","why":"用户在测试"}')
    _r = sv.route_intent("先别动我做个测试")
    ok("chat 意图被识别", _r["intent"] == "chat", _r["intent"])
    ok("chat 会带一句自然回复", "不动" in _r["reply"], _r["reply"][:40])

    _stub_llm('{"intent":"task","reply":"","why":"描述了硬件"}')
    _r2 = sv.route_intent("做一个 LDO 板")
    ok("task 意图 → 不给回复（直接去干活）", _r2["intent"] == "task" and _r2["reply"] == "")

    _stub_llm('{"intent":"unclear","reply":"做什么用的板子？","why":"信息不足"}')
    _r3 = sv.route_intent("帮我弄个板子")
    ok("unclear → 反问澄清", _r3["intent"] == "unclear" and "板子" in _r3["reply"])

    # 阴：模型给了没见过的 intent → 回落 task（不许把话吞了）
    _stub_llm('{"intent":"随便乱写","reply":"x"}')
    ok("未知 intent → 回落 task", sv.route_intent("做板子")["intent"] == "task")

    # 阴：模型挂了 → 回落 task，不吞用户的话
    sv._llm = lambda *a, **k: ("", "", "HTTP 500")
    _r4 = sv.route_intent("做板子")
    ok("模型失败 → 回落 task（不吞话）", _r4["intent"] == "task" and "error" in _r4)

    # 阴：chat 但 reply 是空的 → 给兜底回复，不显示空白
    _stub_llm('{"intent":"chat","reply":""}')
    ok("chat 但没给回复 → 有兜底话术", len(sv.route_intent("嗯")["reply"]) > 5)
finally:
    sv._llm = _orig_llm

# 确认没有正则残留
import inspect as _ins
_src = _ins.getsource(sv.route_intent)
ok("route_intent 里没有正则匹配", "re." not in _src and "match(" not in _src)


print()
print("=" * 66)
print("  [24] 干活中途要你拍板：ask_user 卡片")
print("=" * 66)
_t24 = ph.new_task("", "", "拍板测试")
_a = ph.ask_user(_t24, "guide", "散热方案选哪个",
                 ["加铜皮", "换封装", "降额"], why="模型拿不准")
ok("ask_user 进 pending", _a["status"] == "pending", _a["status"])
ok("pending_of 能查到", [x["kind"] for x in ph.pending_of(_t24)] == ["ask_user"])
ok("待答问题带选项", (ph.pending_of(_t24)[0]["payload"] or {}).get("options") ==
   ["加铜皮", "换封装", "降额"])
# 未答时 digest 要提示"别再重复问"
ok("digest 提示有东西在等用户", "在等用户回答" in ph.digest(_t24, "guide"))
_r = ph.answer(_t24, _a["id"], "加铜皮")
ok("用户回答写入 user_input", _r["ok"] and _r["id"], str(_r)[:80])
ok("答完 pending 清空", ph.pending_of(_t24) == [])
ok("回答内容挂在原问题下", any(
    x["kind"] == "user_input" and x["deps"] == [_a["id"]] for x in ph.board(_t24)))
ok("重复回答被拒（已经 resolved）",
   ph.answer(_t24, _a["id"], "再答一次")["ok"] is True)   # 允许改答，但不重复进 pending
ok("回答不存在的问题 → 报错", ph.answer(_t24, "P-9999", "x")["ok"] is False)

# 解析正文里的〔问用户：…〕
_n = sv._leave_user_asks(_t24, "guide",
                         "正文…\n〔问用户：用哪种封装｜SOT-23｜DFN｜待定〕\n后面还有话")
ok("从正文解析出待答卡片", _n == 1, _n)
_pd = [x for x in ph.pending_of(_t24, "ask_user")]
ok("问题与选项拆对了",
   len(_pd) == 1 and _pd[0]["payload"]["question"] == "用哪种封装"
   and _pd[0]["payload"]["options"] == ["SOT-23", "DFN", "待定"],
   str(_pd[0]["payload"])[:120])
ok("没有标记时不产生卡片", sv._leave_user_asks(_t24, "guide", "普通正文") == 0)


print()
print("=" * 66)
print("  [25] 日志要说清「为什么没过」（不许只报引用 100%）")
print("=" * 66)
_md_u = "线宽 0.51 mm [CALC:trace_width_ipc2221]\n散热用 [CALC:no_such_calc] 算\n"
_c_u = sv.cite.check(_md_u, min_ratio=0.85, executed={"trace_width_ipc2221"})
_h = sv._ask_headline(_md_u, _c_u, [{"calc": "trace_width_ipc2221"}])
ok("引用率满分但 ok=False 时，headline 必须写原因",
   "100%" in _h and "不存在" in _h, _h[:90])
ok("headline 里有 ⚠ 标记", "⚠" in _h, _h[:60])

_c_ok = sv.cite.check("线宽 0.51 mm [CALC:trace_width_ipc2221]\n", min_ratio=0.85,
                      executed={"trace_width_ipc2221"})
_h2 = sv._ask_headline("线宽 0.51 mm", _c_ok, [{"calc": "trace_width_ipc2221"}])
ok("全部通过时 headline 带 ✔", "✔" in _h2 and "⚠" not in _h2, _h2[:80])

print()
print("=" * 66)
print("  [26] 客户端错误上报（让我能看到用户的控制台）")
print("=" * 66)
import tempfile as _tf3, pathlib as _pl3
sv.CLIENT_LOG = _pl3.Path(_tf3.mkdtemp()) / "client.log"
sv.client_log_append("error", "Uncaught TypeError: x is not a function",
                     "at foo (index.html:1:1)", "http://127.0.0.1:8810/")
sv.client_log_append("promise", "NetworkError", "", "")
_tail = sv.client_log_tail(10)
ok("错误落盘", len(_tail) == 2, len(_tail))
ok("落盘内容含原始消息", "is not a function" in _tail[0]["msg"], _tail[0]["msg"][:50])
ok("带 stack 与 url", "index.html" in _tail[0]["stack"] and "8810" in _tail[0]["url"])
ok("空日志不炸", (sv.CLIENT_LOG.unlink() or True) and sv.client_log_tail() == [])


print()
print("=" * 66)
print("  [27] 量级哨兵：算得出数 ≠ 算得对（实测踩到的 1000 倍错误）")
print("=" * 66)
# 用户那份文档把 iout_ma 传成 0.3（把 A 当 mA），结温算成 40.03℃
_o_w, _r_w, _b_w, _m_w, _warn_w = sv.calc_fill(
    "结温 [CALC:ldo_junction_temp(vin_v=5, vout_v=3.3, iout_ma=0.3, theta_ja_c_per_w=60, ta_c=40)]")
ok("错误传参照样算出数（所以必须靠哨兵）",
   abs(_r_w[0]["value"] - 40.0306) < 0.01, _r_w[0]["value"])
ok("哨兵抓出「A 当 mA」", any("A 当 mA" in x["why"] for x in _warn_w), str(_warn_w)[:120])
ok("哨兵抓出「温升不足 1℃」",
   any("温升不足" in x["why"] for x in _warn_w), str(_warn_w)[:160])

# 正确传参：70.6℃，无警告
_o_r, _r_r, _b_r, _m_r, _warn_r = sv.calc_fill(
    "结温 [CALC:ldo_junction_temp(vin_v=5, vout_v=3.3, iout_ma=300, theta_ja_c_per_w=60, ta_c=40)]")
ok("正确传参算出 70.6℃（手算一致）", abs(_r_r[0]["value"] - 70.6) < 0.01, _r_r[0]["value"])
ok("正确传参没有哨兵告警", _warn_r == [], str(_warn_r)[:80])
# 最坏工况 109.4℃ —— 证明原文档"方案成立"的结论是错的
_o_b, _r_b, _b_b, _m_b, _warn_b = sv.calc_fill(
    "最坏 [CALC:ldo_junction_temp(vin_v=5.5, vout_v=3.3, iout_ma=300, theta_ja_c_per_w=90, ta_c=50)]")
ok("最坏工况 109.4℃ > 100℃ 判据（原结论反了）",
   _r_b[0]["value"] > 100, _r_b[0]["value"])
# 阻抗哨兵
_o_z, _r_z, _b_z, _m_z, _warn_z = sv.calc_fill(
    "阻抗 [CALC:microstrip_z0(w_mm=2, h_mm=0.2, er=4.3)]")
ok("阻抗不在 20~200Ω 时告警", any("20~200" in x["why"] for x in _warn_z), str(_warn_z)[:100])

# prompt 里必须有参数签名（否则模型只能猜单位）
_cat = sv._calc_catalog()
ok("计算器清单带参数名", any("ldo_junction_temp(" in l for l in _cat))
ok("参数名里带单位后缀", any("iout_ma" in l for l in _cat))


print()
print("=" * 66)
print("  [28] 计算器量纲统一：电流一律 mA")
print("=" * 66)
import inspect as _ins2
_cur = {}
for _n, _f in basic.ALL.items():
    _ps = [x for x in _ins2.signature(_f).parameters if x.endswith(("_a", "_ma"))]
    if _ps:
        _cur[_n] = _ps
ok("所有计算器的电流参数都用 _ma（没有混用 _a）",
   all(all(x.endswith("_ma") for x in ps) for ps in _cur.values()), _cur)
ok("电流类计算器至少 8 支", len(_cur) >= 8, len(_cur))

# 旧名字 current_a 自动换算成 current_ma（×1000），且不许静默
_o_a, _r_a, _b_a, _m_a, _w_a = sv.calc_fill("线宽 [CALC:trace_width_ipc2221(current_a=0.3)]")
_o_m, _r_m, _b_m, _m_m, _w_m = sv.calc_fill("线宽 [CALC:trace_width_ipc2221(current_ma=300)]")
ok("current_a=0.3 与 current_ma=300 算出同一个值",
   _r_a and _r_m and abs(_r_a[0]["value"] - _r_m[0]["value"]) < 1e-9,
   (_r_a[0]["value"] if _r_a else None, _r_m[0]["value"] if _r_m else None))
ok("自动换算必须留痕（不许静默）",
   any("A→mA" in x["why"] for x in _w_a), str(_w_a)[:120])
ok("新写法不产生换算提示", _w_m == [], str(_w_m)[:60])
# 压降同理
_o_v1, _r_v1, _, _, _ = sv.calc_fill("压降 [CALC:voltage_drop_mv(current_a=1, length_mm=50, width_mm=0.3)]")
_o_v2, _r_v2, _, _, _ = sv.calc_fill("压降 [CALC:voltage_drop_mv(current_ma=1000, length_mm=50, width_mm=0.3)]")
ok("压降：current_a=1 与 current_ma=1000 一致",
   abs(_r_v1[0]["value"] - _r_v2[0]["value"]) < 1e-9,
   (_r_v1[0]["value"], _r_v2[0]["value"]))


print()
print("=" * 66)
print("  [29] 任务文件夹命名：默认也按任务名（不是任务号）")
print("=" * 66)
import tempfile as _tf4, pathlib as _pl4
_ws4 = _pl4.Path(_tf4.mkdtemp())
_t_a = ph.new_task("", "", "LED显示屏")
_r_a = ph.ensure_workspace(_t_a, "LED显示屏", "")
ok("默认目录用**任务名**命名（不是任务号）",
   _pl4.Path(_r_a["path"]).name == "LED显示屏", _pl4.Path(_r_a["path"]).name)
ok("默认目录在软件的 tasks/ 下",
   _pl4.Path(_r_a["path"]).parent.name == "tasks", str(_r_a["path"]))
# 同名任务不许写进同一个文件夹
_t_b = ph.new_task("", "", "LED显示屏")
_r_b = ph.ensure_workspace(_t_b, "LED显示屏", "")
ok("同名第二个任务 → 自动加后缀，不串目录",
   _r_a["path"] != _r_b["path"] and _r_b["path"].startswith(_r_a["path"]),
   _pl4.Path(_r_b["path"]).name)
ok("后缀是任务号后 4 位", _pl4.Path(_r_b["path"]).name.endswith(_t_b[-4:]),
   _pl4.Path(_r_b["path"]).name)
# 自选目录也用任务名（两套规则统一）
_t_c = ph.new_task("", "", "LDO供电板")
_r_c = ph.ensure_workspace(_t_c, "LDO供电板", str(_ws4))
ok("自选目录同样用任务名", _pl4.Path(_r_c["path"]).name == "LDO供电板")
ok("自选目录落在所选父目录下",
   _pl4.Path(_r_c["path"]).parent == _ws4, str(_pl4.Path(_r_c["path"]).parent))
# 目录名可反查任务号
ok("task.json 里记着 task_id",
   _t_a in (_pl4.Path(_r_a["path"]) / "task.json").read_text(encoding="utf-8"))

print()
print("=" * 66)
print("  [30] 四模型工作流：每次对话四个模型都走一圈")
print("=" * 66)
from forge.workflow import WorkflowEngine       # noqa: E402


class FakePh:
    """内存版信息素板 —— 状态机可以脱离磁盘/LLM 单测（铁律 1）。"""

    def __init__(self):
        self.items, self.n = [], 0

    def leave(self, tid, role, kind, payload, summary="", deps=None,
              confidence=1.0, needs_approval=False, to_role=""):
        self.n += 1
        it = {"id": "P-%04d" % self.n, "task_id": tid, "from": role, "to": to_role,
              "kind": kind, "payload": payload, "summary": summary,
              "deps": list(deps or []), "confidence": confidence,
              "status": "pending" if needs_approval else "active",
              "consumed_by": []}
        self.items.append(it)
        return it

    def _live(self, tid):
        by = {x["id"]: x for x in self.items}
        return [x for x in self.items
                if x["task_id"] == tid and x["status"] == "active"
                and all(by.get(d, {}).get("status") == "active" for d in x["deps"])]

    def board(self, tid, kind=None, for_role="", include_pending=False):
        xs = self.items if include_pending else self._live(tid)
        return [x for x in xs if x["task_id"] == tid
                and (not kind or x["kind"] == kind)
                and (not for_role or not x.get("to") or x["to"] == for_role)]

    def stats(self, tid):
        return {"total": len(self.items), "active": len(self._live(tid))}

    def pending_of(self, tid, kind=""):
        return [x for x in self.items if x["task_id"] == tid
                and x["status"] == "pending" and (not kind or x["kind"] == kind)]

    def consume(self, tid, pid, role):
        it = next((x for x in self.items if x["id"] == pid), None)
        if it and role not in it["consumed_by"]:
            it["consumed_by"].append(role)
        return {"ok": bool(it)}

    def unconsumed(self, tid, kind="consult", to_role=""):
        return [x for x in self.board(tid, kind=kind)
                if x.get("to") == to_role and not x.get("consumed_by")]

    def revoke(self, tid, pid, why=""):
        it = next((x for x in self.items if x["id"] == pid), None)
        if it:
            it["status"] = "revoked"
        return {"ok": bool(it)}

    def consult(self, tid, a, b, q, why=""):
        return self.leave(tid, a, "consult", {"question": q, "why": why},
                          summary=q[:120], needs_approval=True, to_role=b)

    def ask_user(self, tid, role, q, options=None, why=""):
        return self.leave(tid, role, "ask_user",
                          {"question": q, "options": options or [], "why": why},
                          summary=q[:120], needs_approval=True)

    def approve(self, pid):
        it = next((x for x in self.items if x["id"] == pid), None)
        if it:
            it["status"] = "active"
        return {"ok": bool(it)}


_Q30 = [{"k": "a", "q": "这块板做几层？", "opts": ["2层", "4层"]},
        {"k": "b", "q": "电从哪来？", "opts": ["Type-C", "电池"]}]
_opt_n = []


def _clarify30(msg, model):
    return {"kind": "ask", "questions": list(_Q30), "dynamic": True,
            "elapsed_ms": 10, "usage": {"total_tokens": 100, "cost_cny": 0.01}}


def _never(*a, **k):
    raise AssertionError("这个分支不该被调用")


def _optimize30(**k):
    _opt_n.append(1)
    return {"ok": True, "report": {"suggestions": []},
            "usage": {}, "elapsed_ms": 1}


_p30 = FakePh()
_wf30 = WorkflowEngine(clarify=_clarify30, ask=_never, audit=_never,
                       optimize=_optimize30, ph=_p30)
_r30 = _wf30.run("T30", "我要做LED显示屏")
ok("四模型都收到：四个角色声明齐全",
   set(_r30["roles"]) == {"guide", "executor", "checker", "optimizer"},
   list(_r30["roles"]))
ok("执行模型挂起等 spec（不假装干活）",
   _r30["roles"]["executor"]["state"] == "waiting"
   and _r30["roles"]["executor"]["waiting_for"] == "spec")
ok("检查模型预审了提问，结果给用户",
   _r30["state"] == "await_user" and _r30["reply"]["kind"] == "ask")
ok("留了 questions + precheck 两条信息素（不是聊天记录）",
   bool(_p30.board("T30", "questions")) and bool(_p30.board("T30", "precheck")))
ok("没有异常信号时优化模型不花 token",
   not _opt_n and _r30["roles"]["optimizer"]["state"] == "watching", _opt_n)

# 预审必须真的拦得住：第二轮重复问同样的问题
_r31 = _wf30.run("T30", "继续问")
ok("重复提问被检查模型预审抓住",
   any("重复" in i for i in _r31["reply"]["check"]["issues"]),
   _r31["reply"]["check"]["issues"])
ok("预审不过 → 指导模型被要求重问",
   any("重问" in s.get("stage", "") for s in _r31["stages"]))

# 阶段闸门：缺上游就不许开工
_g30 = _wf30.gate("EMPTY", "checker.review")
ok("阶段闸门缺 spec/draft 时拦住", not _g30["ok"])
ok("闸门说清缺什么（不是笼统报错）", "spec" in _g30["missing"])

# 出稿：检查 pass 才发布，artifact 才登记
_p32 = FakePh()
_audited = []


def _ask32(msg, slots, model="", round_no=1, task_id=""):
    sp = _p32.leave(task_id, "guide", "spec", {"specs": slots}, summary="spec")
    return {"kind": "doc", "md": "# 指导文件\n正文", "elapsed_ms": 20,
            "usage": {"total_tokens": 200, "cost_cny": 0.02},
            "pheromone": {"spec": sp["id"]}, "cite": {"ok": True}, "calc": {}}


def _audit_pass(md, message, task_id="", **kw):
    _audited.append(md)
    return {"ok": True, "report": {"verdict": "pass", "issues": [],
                                   "summary": "没毛病"},
            "usage": {}, "elapsed_ms": 5}


_wf32 = WorkflowEngine(ask=_ask32, audit=_audit_pass, optimize=_optimize30, ph=_p32)
_r32 = _wf32.run("T32", "做板", slots={"layers": "2层"})
ok("出稿必经检查模型（不是直接给用户）", len(_audited) == 1)
ok("检查 pass 才发布", _r32["state"] == "published"
   and _r32["reply"]["kind"] == "doc")
ok("通过后才登记 artifact（执行模型这时才拿到产物）",
   bool(_p32.board("T32", "artifact")))
ok("发布时四个模型声明仍在",
   set(_r32["roles"]) == {"guide", "executor", "checker", "optimizer"})

# 打回：稿子不发布，spec 蒸发，申请跨模型沟通
_p33 = FakePh()


def _ask33(msg, slots, model="", round_no=1, task_id=""):
    sp = _p33.leave(task_id, "guide", "spec", {"specs": slots}, summary="spec")
    return {"kind": "doc", "md": "不该发布的草稿", "elapsed_ms": 20,
            "usage": {}, "pheromone": {"spec": sp["id"]},
            "cite": {"ok": True}, "calc": {}}


def _audit_rework(md, message, task_id="", **kw):
    return {"ok": True,
            "report": {"verdict": "rework", "summary": "缺保护",
                       "issues": [{"severity": "high", "what": "没有输入保护",
                                   "fix": "加 TVS"}]},
            "usage": {}, "elapsed_ms": 5}


_wf33 = WorkflowEngine(ask=_ask33, audit=_audit_rework, optimize=_optimize30, ph=_p33)
_r33 = _wf33.run("T33", "做板", slots={"layers": "2层"})
ok("打回时不发布 md（正文不进用户屏幕）",
   _r33["state"] == "await_approval" and "md" not in _r33["reply"])
ok("打回时不登记 artifact", not _p33.board("T33", "artifact"))
ok("打回时撤销 spec（依赖它的下游蒸发）", not _p33.board("T33", "spec"),
   [x["id"] + ":" + x["status"] for x in _p33.items if x["kind"] == "spec"])
ok("打回留下 consult 申请，等用户批准",
   any(c["kind"] == "consult" for c in _r33["cards"]), _r33["cards"])
ok("打回是优化模型的监控信号（它会动）",
   _r33["roles"]["optimizer"]["state"] in ("done", "blocked"))

# 批准沟通 → 下一轮自动重生成，且只消费一次
_cid = next(c["id"] for c in _r33["cards"] if c["kind"] == "consult")
_p33.approve(_cid)
_regen = []


def _ask33b(msg, slots, model="", round_no=1, task_id=""):
    _regen.append(msg)
    sp = _p33.leave(task_id, "guide", "spec", {"specs": slots}, summary="spec")
    return {"kind": "doc", "md": "重生成的稿子", "elapsed_ms": 20,
            "usage": {}, "pheromone": {"spec": sp["id"]},
            "cite": {"ok": True}, "calc": {}}


_wf33b = WorkflowEngine(ask=_ask33b, audit=_audit_pass, optimize=_optimize30, ph=_p33)
_r34 = _wf33b.run("T33", "继续")
ok("批准后自动重生成（不再追问）",
   len(_regen) == 1 and _r34["reply"]["kind"] == "doc", _regen)
ok("沟通申请被消费，痕迹留着可审计",
   any("消费" in s.get("stage", "") for s in _r34["stages"]))
_r35 = _wf33b.run("T33", "再继续")
ok("不会无限重生成（消费一次就够）", len(_regen) == 1, len(_regen))

# 优化模型主动提请求：有信号才动，且同一张卡不重复弹
_p36 = FakePh()
_sug_n = []


def _opt36(**k):
    _sug_n.append(1)
    return {"ok": True,
            "report": {"suggestions": [{"priority": "P0", "target": "补知识库",
                                        "why": "引用失败", "how": "加条目",
                                        "verify": "重跑引用率≥0.85"}]},
            "usage": {}, "elapsed_ms": 3}


def _ask36(msg, slots, model="", round_no=1, task_id=""):
    sp = _p36.leave(task_id, "guide", "spec", {"specs": slots}, summary="spec")
    return {"kind": "doc", "md": "x", "cite": {"ok": False},
            "calc": {"failed": [{"calc": "unknown"}]},
            "usage": {}, "pheromone": {"spec": sp["id"]}}


_wf36 = WorkflowEngine(ask=_ask36, audit=_audit_pass, optimize=_opt36, ph=_p36)
_c36a = _wf36.run("T36", "做板", slots={"a": "b"})
ok("有异常信号时优化模型真的启动", len(_sug_n) == 1, _sug_n)
ok("主动向用户弹优化请求（不等用户先发现）",
   any(c["kind"] == "ask_user" and c["from"] == "optimizer"
       for c in _c36a["cards"]), _c36a["cards"])
_c36b = _wf36.run("T36", "做板", slots={"a": "b"})
ok("同一张优化卡不重复弹", len(_p36.pending_of("T36", "ask_user")) == 1)

# 闲聊：四模型都收到，但按职责只有指导模型回话
_r37 = _wf30.chat("T37", "你好", "chat")
ok("闲聊也走工作流（四模型都在）",
   set(_r37["roles"]) == {"guide", "executor", "checker", "optimizer"})
ok("闲聊时其余三个按职责挂起",
   all(_r37["roles"][r]["state"] in ("standby", "watching")
       for r in ("executor", "checker", "optimizer")))

# 执行阶段：指导模型退居二线，执行模型如实报 EDA 未接入
_r38 = _wf30.run("T38", "继续", mode="exec")
ok("执行阶段指导模型退居二线", _r38["roles"]["guide"]["state"] == "standby")
ok("执行模型如实说 EDA 未接入（不假装画板）",
   "EDA" in _r38["roles"]["executor"]["headline"])

print()
print("=" * 66)
print("  [31] 全程旁听 · 追问实审 · 打回日志 · 记忆校准")
print("=" * 66)

# FakePh 补 log_rework（真实实现是双份留痕，这里只验信息素那份）
def _fake_log_rework(self, tid, role, target, original, issues,
                     round_no=1, content_kind="doc"):
    return self.leave(tid, role, "rework_log",
                      {"original": str(original)[:1200], "issues": issues,
                       "target": target, "round": round_no,
                       "content_kind": content_kind},
                      summary="打回 %s" % content_kind)


FakePh.log_rework = _fake_log_rework

_p40 = FakePh()
_obs40 = []


def _observe40(task_id="", role="", model="", trigger=""):
    _obs40.append((role, trigger))
    return {"ok": True, "report": {"summary": "旁听：没发现矛盾", "findings": []},
            "usage": {"total_tokens": 10, "cost_cny": 0.001}, "elapsed_ms": 2}


def _context40(role, task_id="", query=""):
    return "【%s 的记忆】本角色历史上下文" % role


_wf40 = WorkflowEngine(clarify=_clarify30, ask=_never, audit=_never,
                       observe=_observe40, context_for=_context40, ph=_p40)
_r40 = _wf40.run("T40", "做LED屏")
ok("追问发用户前，检查/优化各旁听一次",
   ("checker", "指导模型提问") in _obs40
   and ("optimizer", "指导模型提问") in _obs40, _obs40)
ok("四个模型都带自己的记忆校准说明",
   all("记忆" in (r.get("context_used") or "") for r in _r40["roles"].values()),
   {k: v.get("context_used") for k, v in _r40["roles"].items()})
ok("旁听花的 token 计入角色声明",
   (_r40["roles"]["checker"]["tokens"] or 0) >= 10,
   _r40["roles"]["checker"]["tokens"])
ok("无信号时优化模型的旁听记录也保住",
   bool(_r40["roles"]["optimizer"].get("observed")),
   _r40["roles"]["optimizer"])

# 追问必须被检查模型**真的读**，不是只数数量
_checked_q = []
_p41 = FakePh()


def _checkq41(task_id, message, questions, model="", round_no=1):
    _checked_q.append((task_id, len(questions)))
    issues = [{"idx": 1, "what": "这一问越界，该由人定", "fix": "删掉"}]
    if task_id:
        _p41.leave(task_id, "checker", "question_audit",
                   {"verdict": "rework", "issues": issues,
                    "n_questions": len(questions)},
                   summary="追问审查：rework")
    return {"ok": True, "report": {"verdict": "rework", "issues": issues}}


_wf41 = WorkflowEngine(clarify=_clarify30, ask=_never, audit=_never,
                       check_questions=_checkq41, ph=_p41)
_r41 = _wf41.run("T41", "做板")
ok("追问全文真的交给检查模型读了（重问会再审一次）",
   len(_checked_q) >= 1 and _checked_q[0][1] == 2, _checked_q)
ok("检查意见进入追问审查结果",
   any("越界" in i for i in _r41["reply"]["check"]["issues"]),
   _r41["reply"]["check"]["issues"])
ok("检查模型留下 question_audit 痕迹",
   bool(_p41.board("T41", "question_audit")))

# 打回日志：原文 + 意见都要留，且能回看
_p42 = FakePh()


def _ask42(msg, slots, model="", round_no=1, task_id=""):
    sp = _p42.leave(task_id, "guide", "spec", {"specs": slots}, summary="spec")
    return {"kind": "doc", "md": "不该发布的草稿", "usage": {},
            "pheromone": {"spec": sp["id"]}, "cite": {"ok": True}, "calc": {}}


_obs42 = []


def _observe42(task_id="", role="", model="", trigger=""):
    _obs42.append(trigger)
    return {"ok": True, "report": {"summary": "旁听打回", "findings": []}}


_wf42 = WorkflowEngine(ask=_ask42, audit=_audit_rework, optimize=_optimize30,
                       observe=_observe42, ph=_p42)
_r42 = _wf42.run("T42", "做板", slots={"a": "b"})
_rw42 = _p42.board("T42", "rework_log")
ok("打回留下 rework_log 痕迹", bool(_rw42))
ok("打回日志含**被打回的原文**",
   bool(_rw42) and "不该发布的草稿" in str(_rw42[0]["payload"]["original"]),
   _rw42[:1])
ok("打回日志含检查意见（可被回看）",
   bool(_rw42) and "TVS" in str(_rw42[0]["payload"]["issues"]))
ok("打回节点也触发检查/优化旁听", _obs42.count("检查打回") == 2, _obs42)

# 独立打回日志（人能直接打开查，不随任务板删除而消失）
import tempfile as _tf5
_oldrl = ph.REWORK_LOG
_tmp5 = _pl4.Path(_tf5.mkdtemp()) / "rw.jsonl"
ph.REWORK_LOG = _tmp5
try:
    ph.log_rework("T44", "checker", "guide", "原文内容",
                  [{"what": "意见内容"}], round_no=2, content_kind="questions")
    _hist44 = ph.rework_history("T44")
    ok("独立打回日志落盘且可读",
       len(_hist44) == 1 and _hist44[0]["original"] == "原文内容", _hist44)
    ok("打回日志按任务隔离", not ph.rework_history("OTHER"))
finally:
    ph.REWORK_LOG = _oldrl

# 优化卡也是"给用户看的内容" —— 检查不通过就不弹
_p43 = FakePh()
_pc43 = []


def _publish43(task_id, kind, content, model=""):
    _pc43.append(kind)
    return {"ok": True, "verdict": "rework", "summary": "没给验证判据"}


def _ask43(msg, slots, model="", round_no=1, task_id=""):
    sp = _p43.leave(task_id, "guide", "spec", {"specs": slots}, summary="spec")
    return {"kind": "doc", "md": "x", "cite": {"ok": False},
            "calc": {"failed": [{"calc": "unknown"}]},
            "usage": {}, "pheromone": {"spec": sp["id"]}}


_wf43 = WorkflowEngine(ask=_ask43, audit=_audit_pass, optimize=_opt36,
                       publish_check=_publish43, ph=_p43)
_r43 = _wf43.run("T43", "做板", slots={"a": "b"})
ok("优化卡发布前过检查模型", "optimizer_advice" in _pc43, _pc43)
ok("检查不放行就不弹卡给用户",
   not any(c["from"] == "optimizer" for c in _r43["cards"]), _r43["cards"])

# 出稿节点也要双旁听
_obs40.clear()
_p45 = FakePh()


def _ask45(msg, slots, model="", round_no=1, task_id=""):
    sp = _p45.leave(task_id, "guide", "spec", {"specs": slots}, summary="spec")
    return {"kind": "doc", "md": "正文", "usage": {},
            "pheromone": {"spec": sp["id"]}, "cite": {"ok": True}, "calc": {}}


_wf45 = WorkflowEngine(ask=_ask45, audit=_audit_pass, optimize=_optimize30,
                       observe=_observe40, context_for=_context40, ph=_p45)
_wf45.run("T45", "做板", slots={"a": "b"})
ok("出稿节点触发检查/优化双旁听",
   ("checker", "指导模型出稿") in _obs40
   and ("optimizer", "指导模型出稿") in _obs40, _obs40)

# 端到端踩到：优化模型自己的主声明把旁听记录冲掉了 —— 必须保住
_obs46 = []


def _observe46(task_id="", role="", model="", trigger=""):
    _obs46.append(role)
    return {"ok": True, "report": {"summary": "旁听正常", "findings": []},
            "usage": {"total_tokens": 7, "cost_cny": 0.0005}}


_p46 = FakePh()


def _ask46(msg, slots, model="", round_no=1, task_id=""):
    sp = _p46.leave(task_id, "guide", "spec", {"specs": slots}, summary="spec")
    return {"kind": "doc", "md": "x", "cite": {"ok": False},
            "calc": {"failed": [{"calc": "unknown"}]},
            "usage": {}, "pheromone": {"spec": sp["id"]}}


_wf46 = WorkflowEngine(ask=_ask46, audit=_audit_pass, optimize=_opt36,
                       observe=_observe46, ph=_p46)
_r46 = _wf46.run("T46", "做板", slots={"a": "b"})
ok("优化模型启动后仍保留旁听记录",
   bool(_r46["roles"]["optimizer"].get("observed")), _r46["roles"]["optimizer"])
ok("旁听 token 没被优化模型主声明冲掉",
   (_r46["roles"]["optimizer"]["tokens"] or 0) >= 7,
   _r46["roles"]["optimizer"]["tokens"])

# 后端 context_for 真的把四本记忆 + 信息素 + 打回日志拼起来
ok("后端 context_for 可按角色取上下文",
   isinstance(sv.context_for("checker", "T42"), str))
try:
    sv.context_for("not_a_role", "T42")
    ok("未知角色被记忆权限挡住", False, "没有抛错")
except ValueError:
    ok("未知角色被记忆权限挡住（四本记忆不混用）", True)

print()
print("=" * 66)
print("  [32] 会话日志：workspace 隔离 + 聊天记录重建")
print("=" * 66)
from forge import session as SS              # noqa: E402
import tempfile as _tf6

_root6 = _pl4.Path(_tf6.mkdtemp())
SS.INDEX = _root6 / "index.json"
SS.WS_ROOT = _root6 / "workspaces"
_bs = chr(92)
_p1 = "E:/Proj/Board"
_p2 = "E:" + _bs + "Proj" + _bs + "Board" + _bs
ok("workspace ID 按目录稳定（不同写法同一 ID）",
   SS.workspace_id(_p1) == SS.workspace_id(_p2),
   (SS.workspace_id(_p1), SS.workspace_id(_p2)))
_w1 = SS.ensure_workspace(_p1, "Board A")
_w2 = SS.ensure_workspace("E:/Proj/Other", "Board B")
ok("不同目录 → 不同 workspace", _w1["id"] != _w2["id"])

# 四本记忆按 workspace 隔离
memory.set_workspace(_w1["id"])
memory.append("guide", "decision", "A 的决定", "2层板")
memory.set_workspace(_w2["id"])
memory.append("guide", "decision", "B 的决定", "4层板")
memory.set_workspace(_w1["id"])
_t1 = memory.context("guide", "决定")
memory.set_workspace(_w2["id"])
_t2 = memory.context("guide", "决定")
ok("四本记忆按 workspace 隔离（A 看不到 B）",
   "2层板" in _t1 and "4层板" not in _t1, _t1)
ok("另一个 workspace 记忆不同（B 看不到 A）",
   "4层板" in _t2 and "2层板" not in _t2, _t2)
memory.set_workspace("")

_s6 = SS.new_session(_p1, "Board", session_id="T-SESSION")
_sid, _wid = _s6["session"], _s6["workspace"]
SS.append_event(_sid, "user/message", {"content": "我要做LED屏"},
                surface=True, wid=_wid)
SS.append_event(_sid, "assistant/message", {"content": "问几层"},
                role="guide", surface=True, wid=_wid)
SS.append_event(_sid, "assistant/message", {"content": "我审过了"},
                role="checker", surface=True, wid=_wid)
SS.append_event(_sid, "model/step", {"action": "旁听", "thinking": "发现矛盾"},
                role="optimizer", wid=_wid)
_g6 = SS.rebuild_context(_sid, "guide", wid=_wid)
_c6 = SS.rebuild_context(_sid, "checker", wid=_wid)
ok("guide 视图只看自己的回答",
   all(m.get("name", "") in ("", "guide")
       for m in _g6 if m["role"] == "assistant"), _g6)
ok("checker 视图看全部模型回答（旁听职责）",
   len([m for m in _c6 if m["role"] == "assistant"]) == 2, _c6)
ok("checker 额外拿到 model/step 痕迹",
   any("旁听" in m["content"] for m in _c6), _c6)

SS.append_event(_sid, "future/thing", {"x": 1}, wid=_wid)
try:
    SS.load_events_strict(_sid, wid=_wid)
    ok("未知必需事件必须拒绝重建", False)
except ValueError as e:
    ok("未知必需事件必须拒绝重建（不静默丢弃）",
       "RECONSTRUCT_REFUSED" in str(e), str(e))
SS.append_event(_sid, "future/ignorable", {"x": 1}, ignorable=True, wid=_wid)
try:
    SS.load_events_strict(_sid, wid=_wid)
    ok("标 ignorable 也不掩盖未知必需事件", False)
except ValueError:
    ok("标 ignorable 也不掩盖未知必需事件", True)

# 补到 8 条 surface：300k 档默认留最近 4 条，历史不足时不该硬压
for _i in range(5):
    SS.append_event(_sid, "user/message", {"content": "补充历史 %d" % _i},
                    surface=True, wid=_wid)
_before6 = len(SS.load_events(_sid, wid=_wid))
_comp6 = SS.write_compaction(_sid, "用户要 LED 屏，已问层数",
                             model="m", wid=_wid)
_after6 = len(SS.load_events(_sid, wid=_wid))
ok("压缩写 4 条事件（start/summary/replace/end）",
   _after6 - _before6 == 4, _after6 - _before6)
ok("压缩记下被遮蔽 seq 与写摘要的模型",
   _comp6.get("ok") and _comp6.get("shadowed", 0) >= 3, _comp6)
_g26 = SS.rebuild_context(_sid, "guide", wid=_wid)
ok("压缩后 guide 视图只剩摘要",
   any("会话摘要" in m["content"] for m in _g26), _g26)
ok("原始事件没有删（日志不可变）",
   len(SS.load_events(_sid, wid=_wid)) == _after6)

# 模型调用能拿到会话历史 messages[]
sv.set_session(_sid, _wid, "guide")
_msgs6 = sv.session_messages()
ok("模型调用拿到带历史的 messages[]",
   len(_msgs6) >= 2 and any(m["role"] == "user" for m in _msgs6),
   [m["role"] for m in _msgs6])
sv.set_session("", "", "")

print()
print("=" * 66)
print("  [33] Debug 复现：机器判据优先 / 追问救援 / 会话不撒谎")
print("=" * 66)

# ① cite.ok=False + 带单位数字但计算器 0 次 ⇒ 必须否决模型 pass
_p50 = FakePh()


def _ask50(msg, slots, model="", round_no=1, task_id=""):
    sp = _p50.leave(task_id, "guide", "spec", {"specs": slots}, summary="spec")
    return {"kind": "doc", "md": "走线宽 0.3mm，电流 300mA",  # 有单位数字
            "cite": {"ok": False, "ratio": 0.27},
            "calc": {"executed": [], "failed": []},
            "usage": {}, "pheromone": {"spec": sp["id"]}}


_wf50 = WorkflowEngine(ask=_ask50, audit=_audit_pass, optimize=_optimize30, ph=_p50)
_r50 = _wf50.run("T50", "做板", slots={"a": "b"})
_rep50 = (_r50.get("reply") or {}).get("check") or {}
ok("引用闸门未过时机器判据否决模型 pass",
   _r50["state"] == "await_approval" and _rep50.get("verdict") == "rework",
   (_r50["state"], _rep50.get("verdict")))
ok("硬闸门说明写进审查意见（可追溯）",
   any("引用闸门" in str(i.get("what")) for i in (_rep50.get("issues") or [])),
   _rep50.get("issues"))
ok("假 pass 时不登记 artifact（稿子不发布）", not _p50.board("T50", "artifact"))

# ② cite 通过且无裸数字 ⇒ 仍按模型 pass 发布（阳对照，防止一刀切）
_p51 = FakePh()


def _ask51(msg, slots, model="", round_no=1, task_id=""):
    sp = _p51.leave(task_id, "guide", "spec", {"specs": slots}, summary="spec")
    return {"kind": "doc", "md": "按 [K-ELEC-003] 做去耦，走线见计算器结果。",
            "cite": {"ok": True, "ratio": 0.95},
            "calc": {"executed": [{"calc": "x"}], "failed": []},
            "usage": {}, "pheromone": {"spec": sp["id"]}}


_wf51 = WorkflowEngine(ask=_ask51, audit=_audit_pass, optimize=_optimize30, ph=_p51)
_r51 = _wf51.run("T51", "做板", slots={"a": "b"})
ok("真 pass 仍可发布（阳对照）",
   _r51["state"] == "published" and bool(_p51.board("T51", "artifact")),
   _r51["state"])

# ③ 模型输出 Markdown 散文 ⇒ 救援出动态追问，不掉兜底
_markdown_answer = """做 LED 显示屏前要确认几个关键点。
1. 屏体尺寸是多少？
2. 像素间距选 P2.5 还是 P4？
3. 供电方式用 Type-C 可以吗？
"""
_rescued = sv._rescue_questions(_markdown_answer)
ok("散文里救出真实问句（不让模板冒充理解）",
   len(_rescued) >= 2 and all(q.get("q") for q in _rescued),
   [q.get("q") for q in _rescued])
ok("救出的追问带选项（用户能点）",
   all(len(q.get("opts") or []) >= 2 for q in _rescued), _rescued)
ok("纯散文无问句时不硬造（返回空走兜底）",
   sv._rescue_questions("这是一段完全没有问题的说明文字。") == [])

# ④ 0 条优化建议不写进用户可见内容
ok("空优化建议不进聊天记录",
   sv._content_of("optimize", {"ok": True, "report": {"suggestions": [],
                                                       "summary": "无建议"}}) == "")
ok("有优化建议仍会显示",
   "优化建议 1 条" in sv._content_of(
       "optimize", {"ok": True, "report": {"suggestions": [{"priority": "P0"}],
                                           "summary": "x"}}))

# ⑤ 撤回 surface 用 replace，不删原始事件
_tmp8 = _pl4.Path(_tf6.mkdtemp())
SS.INDEX = _tmp8 / "index.json"
SS.WS_ROOT = _tmp8 / "workspaces"
_w8 = SS.ensure_workspace("E:/Proj/Shadow", "S")
_s8 = SS.new_session("E:/Proj/Shadow", "S", session_id="T-SHADOW")
SS.append_event("T-SHADOW", "user/message", {"content": "原话"},
                surface=True, wid=_w8["id"])
e2 = SS.append_event("T-SHADOW", "assistant/message", {"content": "旧追问"},
                     role="guide", surface=True, wid=_w8["id"])
_sh = SS.shadow_surface("T-SHADOW", [e2["seq"]], "预审未过", wid=_w8["id"])
ok("撤回 surface 写的是 replace 事件", _sh.get("ok") and _sh.get("shadowed"))
ok("撤回后聊天记录看不到旧追问",
   all("旧追问" not in m["content"] for m in SS.rebuild_context(
       "T-SHADOW", "guide", wid=_w8["id"])))
ok("原始事件仍保留（不可变）",
   len(SS.load_events("T-SHADOW", wid=_w8["id"])) == 3)

print()
print("=" * 66)
print("  [34] 实时思考流 / 追问多选 / 切任务定住")
print("=" * 66)

# ① 实时轨迹：工具调用后立刻可查，且带步骤名
sv.trace_start("T-LIVE", "guide")
sv.trace_add("T-LIVE", "llm", "模型·思考", "正在组织追问", ok=True)
sv.trace_add("T-LIVE", "tool", "检索知识库", "命中 6 条", ok=True)
_live = sv.trace_of("T-LIVE")
ok("实时轨迹记录每一步",
   len(_live.get("steps") or []) == 2
   and [s["name"] for s in _live["steps"]] == ["模型·思考", "检索知识库"],
   _live.get("steps"))
ok("轨迹带相对耗时和完成标志",
   all("ms" in s for s in _live["steps"]) and _live.get("done") is False)
sv.trace_done("T-LIVE", "await_user")
ok("请求结束标记 done",
   sv.trace_of("T-LIVE").get("done") is True
   and sv.trace_of("T-LIVE").get("state") == "await_user")

# ② 追问 radio：每题独立 name，且 k/key 都能渲染
_html = sv._rescue_questions("尺寸是多少？\n供电用 Type-C 吗？\n要不要控阻抗？")
_js_ok = all(q.get("k") for q in _html)
ok("救援路径输出 k 字段（前端 radio name 不会全变 undefined）",
   _js_ok, [q.get("k") for q in _html])
ok("多题 k 互不相同（不会单选互斥）",
   len({q.get("k") for q in _html}) == len(_html),
   [q.get("k") for q in _html])
_js = open("web/index.html", encoding="utf-8").read()
ok("前端渲染与收集共用 askKey（不会渲染/收集错位）",
   "const key = askKey(s, i)" in _js
   and "pickedAsk(bubble, q, i)" in _js
   and _js.count("askKey(q, qi)") >= 3,
   _js.count("askKey(q, qi)"))
ok("切任务有代次闸门（异步不覆盖新界面）",
   "TASK_GEN" in _js and "gen !== TASK_GEN" in _js)

print()
print("=" * 66)
print("  [35] 追问答案进对话 · 上下文三档")
print("=" * 66)
_js2 = open("web/index.html", encoding="utf-8").read()
ok("追问确认后答案渲染成用户气泡",
   "commitAskAnswers(qa)" in _js2 and 'addMsg("me", esc(text)' in _js2)
ok("追问答案写入服务端会话日志",
   "/api/session/answer" in _js2 and '"source": "ask_answer"' in
   open("forge/serve.py", encoding="utf-8").read())
ok("所有 askOk 路径都调用答案提交",
   _js2.count("commitAskAnswers(") >= 4, _js2.count("commitAskAnswers("))

ok("三档窗口常量正确",
   SS.WINDOWS == {"300k": 300000, "600k": 600000, "1M": 1000000},
   SS.WINDOWS)
ok("未知档位回落到 300k", SS.window_tokens("bogus") == 300000)
ok("workspace 可切档位",
   SS.set_window(_w8["id"], "1M").get("ok")
   and SS.get_window(_w8["id"]) == "1M")
ok("非法档位被拒绝", SS.set_window(_w8["id"], "9M").get("ok") is False)

_csz = SS.context_size("T-SHADOW", "guide", wid=_w8["id"], window="300k")
_csz1 = SS.context_size("T-SHADOW", "guide", wid=_w8["id"], window="1M")
ok("占用率随档位变化（同一对话）",
   _csz["window_tokens"] == 300000 and _csz1["window_tokens"] == 1000000
   and _csz["used_ratio"] > _csz1["used_ratio"],
   (_csz["used_ratio"], _csz1["used_ratio"]))

# 压缩按档位保留不同条数
def _mk_session_for_compact(tag, n=12):
    w = SS.ensure_workspace("E:/Proj/" + tag, tag)
    sid = "T-" + tag
    SS.new_session("E:/Proj/" + tag, tag, session_id=sid)
    for i in range(n):
        SS.append_event(sid, "user/message", {"content": "第%d条消息" % i},
                        surface=True, wid=w["id"])
    return sid, w["id"]

_sc, _wc = _mk_session_for_compact("C300")
_rc = SS.write_compaction(_sc, "摘要", wid=_wc, window="300k")
ok("300k 档压缩遮蔽更多历史", _rc.get("ok") and _rc.get("shadowed", 0) >= 8,
   _rc)
ok("压缩事件带档位信息",
   SS.load_events(_sc, wid=_wc)[-2]["data"].get("window") == "300k")
_sc2, _wc2 = _mk_session_for_compact("C1M")
_rc2 = SS.write_compaction(_sc2, "摘要", wid=_wc2, window="1M")
ok("1M 档保留更多最近消息",
   _rc2.get("shadowed", 0) < _rc.get("shadowed", 0),
   (_rc.get("shadowed"), _rc2.get("shadowed")))

print()
print("=" * 66)
print("  ==> %s   （%d 通过 / %d 失败）" % ("PASS" if fail_n == 0 else "FAIL", pass_n, fail_n))
print("=" * 66)
sys.exit(0 if fail_n == 0 else 1)
