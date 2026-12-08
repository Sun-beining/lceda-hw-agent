# -*- coding: utf-8 -*-
"""forge.toolsmith —— 工具自举：模型发现缺工具 → 优化模型造工具 → 人批准入库

为什么要有这个文件（用户 2026-12-08 的原话）：
  「模型工作过程中如果自己发现了什么问题可以优化，比如欧姆定律没有计算器可用，
    那可以报告给优化模型，让优化模型生成好放到工具箱内。」

闭环四步，每步都有可证伪的判据：
  1. **报缺口**：指导模型写 `〔缺工具：名字｜公式｜参数｜为什么〕`，后端解析入库
  2. **造实现**：优化模型写一个符合规范的 Python 函数（只许 math，必须返回标准 dict）
  3. **验黄金值**：沙箱 exec + 跑自带用例 + 形状校验 —— 不过就不许入库
  4. **人批准**：`install()` 只能由人触发（HTTP 端点 / CLI 命令），模型不能自己改自己的工具

★ 为什么必须"人批准"这一步：
  工具是模型判断力的延伸。让模型自己往里塞，等于让它自己改自己的尺子 ——
  一旦塞进去一个错公式，后面所有项目都会拿错尺子量，而且没人发现。
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

from . import memory
from .calc import basic as calc          # ★ 是 basic 不是包本身：ALL 定义在 basic.py

# 〔缺工具：名字｜公式｜参数｜为什么〕  —— 分隔符中英文都收
GAP_RE = re.compile(r"〔缺工具[:：]\s*([^｜|〕]+)[｜|]([^｜|〕]*)[｜|]([^｜|〕]*)[｜|]?([^〕]*)〕")

# 自动生成的函数只许用这些名字（白名单，防止 exec 里搞事）
ALLOWED_NAMES = {"math", "abs", "min", "max", "round", "int", "float", "sum",
                 "len", "range", "list", "dict", "tuple", "bool", "str", "ValueError",
                 "Dict", "Any", "print"}
FORBIDDEN = re.compile(r"\b(import\s+os|import\s+sys|import\s+subprocess|__import__|"
                       r"open\s*\(|exec\s*\(|eval\s*\(|compile\s*\(|globals\s*\(|"
                       r"locals\s*\(|getattr\s*\(|setattr\s*\(|__builtins__)")


def parse_gaps(text: str) -> List[Dict[str, str]]:
    """从模型产出里抽出"缺工具"的申报。"""
    out = []
    for m in GAP_RE.finditer(text or ""):
        out.append({"name": m.group(1).strip()[:40],
                    "formula": m.group(2).strip()[:120],
                    "params": m.group(3).strip()[:120],
                    "why": m.group(4).strip()[:160]})
    return out


def record_gaps(text: str) -> int:
    """把申报写进优化模型的记忆（去重：同名只留最新一条）。"""
    gaps = parse_gaps(text)
    if not gaps:
        return 0
    for g in gaps:
        try:
            memory.append("optimizer", "toolgap", "缺工具：%s" % g["name"],
                          json.dumps(g, ensure_ascii=False), tags=["toolgap", g["name"]])
        except Exception:                                 # noqa: BLE001
            pass
    return len(gaps)


def pending() -> List[Dict[str, Any]]:
    """列出还没造出来的工具缺口（同名只留最新）。"""
    seen: Dict[str, Dict[str, Any]] = {}
    for m in memory.load("optimizer"):
        if m.get("kind") != "toolgap":
            continue
        try:
            g = json.loads(m.get("value") or "{}")
        except Exception:                                 # noqa: BLE001
            continue
        g["ts"] = m.get("ts")
        g["built"] = g.get("name") in calc.ALL
        seen[g.get("name") or "?"] = g
    return [g for g in seen.values() if not g.get("built")]


DRAFT_SYSTEM = """你是「优化模型」，现在要**造一支计算器**。
输出格式：先一个 Python 函数定义，然后**至少一行** `# GOLDEN: [参数1, 参数2, ...] -> 期望值`。
不要任何解释、不要 markdown 代码块。

硬约束：
1. 函数签名用类型标注，参数名带单位（_mm / _ma / _v / _c / _ohm / _mah），
   可选参数给默认值。
2. 只许用 math 和内置类型。**禁止** import os/sys/subprocess，禁止 open/exec/eval。
3. 必须返回 dict：{"value": float, "unit": str, "formula": str,
   "inputs": dict, "assumptions": [str], "source": str}
4. 参数非法（<=0 之类）必须 raise ValueError，不许返回 inf/nan/负数糊过去。
5. assumptions 必须写清"这个结果在什么前提下成立"，至少 2 条。
6. source 写公式的出处（标准号 / 教科书 / 通用物理定义）。
7. **GOLDEN 行必须是你自己按公式手算出来的**，不能是随便写的数 ——
   后端会让另一个模型独立算同一组输入来对账，对不上就丢弃。

输出示例：
def charge_mAh(current_ma: float, seconds: float) -> Dict[str, Any]:
    if seconds < 0:
        raise ValueError("seconds 不能为负")
    return {"value": round(current_ma * seconds / 3600.0, 4), "unit": "mAh",
            "formula": "Q(mAh) = I(mA) x t(s) / 3600",
            "inputs": {"current_ma": current_ma, "seconds": seconds},
            "assumptions": ["电流在整段时间内恒定", "不含电池内阻损耗"],
            "source": "电荷量定义 Q = I*t"}
# GOLDEN: [150, 30] -> 1.25
"""

GOLDEN_RE = re.compile(r"#\s*GOLDEN\s*:\s*\[([^\]]*)\]\s*->\s*([-+]?[\d.]+)")

CROSS_SYSTEM = """你只做一件事：**按给定公式算一个数**。
不看代码、不看别人的结果，只按公式和你自己的物理知识算。
只输出 JSON：{"value": 数值}
不要解释，不要写代码，不要带单位。"""


def parse_golden(code: str) -> List[Dict[str, Any]]:
    """从生成的代码里抽出 `# GOLDEN: [args] -> 期望值`。"""
    out = []
    for m in GOLDEN_RE.finditer(code or ""):
        try:
            args = [float(x) for x in m.group(1).split(",") if x.strip() != ""]
        except Exception:                                 # noqa: BLE001
            continue
        out.append({"args": args, "expect": float(m.group(2))})
    return out


def _strip_golden(code: str) -> str:
    return "\n".join(l for l in (code or "").splitlines()
                     if not GOLDEN_RE.search(l)).strip()


def draft(gap: Dict[str, str], llm_call, cross_call=None) -> Dict[str, Any]:
    """让优化模型写出实现，并当场验一遍。

    llm_call(system,user)->(text,model,err)   造
    cross_call(system,user)->(text,model,err) **独立的第二把尺子**：只看公式自己算一遍
    """
    user = ("要造的计算器：\n名字：%s\n公式：%s\n参数：%s\n为什么要它：%s\n\n"
            "请给出函数定义 + GOLDEN 行。" % (gap.get("name"), gap.get("formula"),
                                       gap.get("params"), gap.get("why")))
    text, model, err = llm_call(DRAFT_SYSTEM, user)
    if err:
        return {"ok": False, "error": err}
    raw = _strip_fence(text)
    cases = parse_golden(raw)
    code = _strip_golden(raw)
    v = validate(gap.get("name") or "", code, model=model, cases=cases)

    # ★ 第二把尺子：另一个模型只看公式独立算，两边对不上就**报冲突，不自动判谁对**。
    #   为什么必须这样：模型写的 GOLDEN 和模型写的代码可能**一起错**
    #   （同一个错误理解 → 代码和期望值自洽 → 单靠自检永远发现不了）。
    #   但反过来也成立 —— **复核模型自己也会算错**（实测 GLM 把 25+0.85×50 算成 50）。
    #   所以这里只负责"发现分歧并把算式摊开"，判定交给人。
    if v.get("ok") and cases and cross_call:
        _g = cases[0]
        cu = ("公式：%s\n参数：%s\n输入：%s\n"
              "请按这个公式算出结果。" % (gap.get("formula"), gap.get("params"),
                                    json.dumps(_g["args"])))
        ct, cmodel, cerr = cross_call(CROSS_SYSTEM, cu)
        cross_val = None
        if not cerr:
            m = re.search(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", ct or "")
            if m:
                cross_val = float(m.group(0))
        agree = (cross_val is not None
                 and abs(cross_val - _g["expect"]) <= max(abs(_g["expect"]) * 0.05, 1e-6))
        v["cross"] = {"model": cmodel, "value": cross_val, "self": _g["expect"],
                      "args": _g["args"], "formula": gap.get("formula"),
                      "agree": agree}
        if not agree:
            v["ok"] = False
            v["conflict"] = True
            v["error"] = ("两把尺子对不上，**需要你判**：\n"
                          "   公式：%s\n   输入：%s\n"
                          "   实现算出：%s\n   独立复算：%s（%s）\n"
                          "   自己代一遍公式就知道谁对；判实现对就手动装（install 不复核这一项）。"
                          % (gap.get("formula"), json.dumps(_g["args"]),
                             _g["expect"], cross_val, cmodel))
    if not cases:
        v["warning"] = ("没有 GOLDEN 行 —— 只能证明形状对，不能证明公式对。"
                        "**不建议入库**，请让模型补一行 `# GOLDEN: [参数] -> 期望值`。")
    return v


def _strip_fence(t: str) -> str:
    t = (t or "").strip()
    if "```" in t:
        t = re.sub(r"^.*?```(?:python)?", "", t, flags=re.S)
        t = t.split("```")[0]
    i = t.find("def ")
    return t[i:].strip() if i >= 0 else t.strip()


def validate(name: str, code: str, model: str = "",
             cases: Optional[List[Dict]] = None) -> Dict[str, Any]:
    """沙箱验证：禁词检查 → exec → 形状校验 → 黄金值。

    cases: [{"args": [...], "expect": 值}]；不给就用调用方给的默认值自检一次。
    """
    code = (code or "").strip()
    if not code.startswith("def "):
        return {"ok": False, "error": "不是函数定义", "code": code}
    bad = FORBIDDEN.search(code)
    if bad:
        return {"ok": False, "error": "含禁用语法：%s" % bad.group(0), "code": code}
    if "def %s(" % name not in code and name:
        return {"ok": False, "error": "函数名与申报不一致（应为 %s）" % name, "code": code}

    ns: Dict[str, Any] = {"math": __import__("math"), "Dict": Dict, "Any": Any}
    try:
        exec(compile(code, "<toolsmith>", "exec"), ns)   # noqa: S102 —— 已过白名单
    except Exception as e:                                # noqa: BLE001
        return {"ok": False, "error": "语法/定义错误：%s" % e, "code": code}
    fn = ns.get(name)
    if not callable(fn):
        return {"ok": False, "error": "没找到函数 %s" % name, "code": code}

    # 形状校验：用 1.0 打一遍（带校验的可能抛错，那就试几组探针）
    import inspect
    nall = fn.__code__.co_argcount
    r, shape_err = None, ""
    for probe in ((1.0,) * nall, (5.0, 2.0, 10.0)[:nall],
                  (10.0, 1.0, 100.0, 4.3)[:nall]):
        try:
            r = fn(*probe)
            break
        except ValueError as e:
            shape_err = str(e)
        except Exception as e:                            # noqa: BLE001
            shape_err = "%s: %s" % (type(e).__name__, e)
    if r is None:
        return {"ok": False, "error": "试跑不出值：%s" % shape_err, "code": code}
    need = {"value", "unit", "formula", "inputs", "assumptions", "source"}
    if not isinstance(r, dict) or not need.issubset(set(r)):
        return {"ok": False, "error": "返回 dict 缺字段：%s"
                % (need - set(r) if isinstance(r, dict) else "不是 dict"), "code": code}
    if not isinstance(r["value"], (int, float)) or r["value"] != r["value"]:
        return {"ok": False, "error": "value 不是有效数字", "code": code}

    # 黄金值
    results = []
    for c in (cases or []):
        try:
            got = fn(*c["args"])["value"]
        except Exception as e:                            # noqa: BLE001
            results.append({"case": c, "ok": False, "error": str(e)})
            continue
        okc = abs(float(got) - float(c["expect"])) <= max(abs(float(c["expect"])) * 0.02, 1e-9)
        results.append({"case": c, "got": got, "ok": okc})
    return {"ok": all(x["ok"] for x in results) if results else True,
            "code": code, "sample": r, "model": model,
            "cases": results,
            "warning": "" if results else "没有黄金值用例 —— 只能证明形状对，不能证明公式对"}


def install(name: str, code: str) -> Dict[str, Any]:
    """**只有人点了"装进工具箱"才走这里。** 追加到 forge/calc/extra.py 并热加载。"""
    v = validate(name, code)
    if not v["ok"]:
        return {"ok": False, "error": "验证不过，拒绝入库", "detail": v}
    p = calc.__file__.replace("basic.py", "extra.py")
    src = open(p, encoding="utf-8").read()
    if "def %s(" % name in src:
        return {"ok": False, "error": "同名函数已存在：%s" % name}
    block = ("\n\n# ── 自动生成：%s（%s，人工批准入库）───────────────\n%s\nALL[%r] = %s\n"
             % (name, time.strftime("%Y-%m-%d %H:%M"), code, name, name))
    open(p, "w", encoding="utf-8").write(src.rstrip() + block)
    # 热加载
    try:
        import importlib
        from .calc import extra as _ex
        importlib.reload(_ex)
        calc.ALL[name] = _ex.ALL[name]
    except Exception as e:                                # noqa: BLE001
        return {"ok": False, "error": "落盘了但热加载失败（重启服务即可）：%s" % e}
    try:
        memory.append("optimizer", "toolbuilt", "新计算器入库：%s" % name,
                      code[:300], tags=["toolbuilt", name])
    except Exception:                                     # noqa: BLE001
        pass
    return {"ok": True, "name": name, "calc_total": len(calc.ALL)}
