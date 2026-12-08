# -*- coding: utf-8 -*-
"""forge.calc.basic —— 计算器（只算，不判断）

为什么必须有这一层（用户的原话）：
  "要让接进来的大模型的大脑里直接把这部分知识放在记忆里，而不是在 token 库里按概率生成。"

⇒ **数字不交给模型生成，交给函数算。** 模型只负责：选哪个函数 + 给什么输入 + 解释结果。

设计约束：
  1. 每个函数返回 dict：value / unit / formula / inputs / assumptions / evidence
  2. assumptions 必须写清"这个结果在什么前提下成立"—— 违反前提就不许用
  3. 模块级 selftest 带黄金值（±3%），改公式必须能让它红

单位一律显式写进参数名（_mm / _a / _c），避免"忘了换算"这类最贵的错。
"""
from __future__ import annotations

import math
from typing import Any, Dict

RHO_CU = 1.72e-8        # 铜电阻率 Ω·m @20°C
OZ_MIL = 1.378          # 1oz 铜 = 1.378 mil
MIL_MM = 0.0254


def _ret(value, unit, formula, inputs, assumptions, source) -> Dict[str, Any]:
    return {"value": round(float(value), 4), "unit": unit, "formula": formula,
            "inputs": inputs, "assumptions": assumptions, "source": source}


def trace_width_ipc2221(current_a: float, delta_t_c: float = 10.0,
                        copper_oz: float = 1.0, internal: bool = False) -> Dict[str, Any]:
    """IPC-2221 图表法反解线宽。I = k·ΔT^0.44·A^0.725（A 单位 mil²）。"""
    k = 0.024 if internal else 0.048
    area_mil2 = (current_a / (k * delta_t_c ** 0.44)) ** (1.0 / 0.725)
    t_mil = copper_oz * OZ_MIL
    w_mil = area_mil2 / t_mil
    return _ret(w_mil * MIL_MM, "mm", "I = k·ΔT^0.44·A^0.725 (A=mil²) → w = A / t",
                {"current_a": current_a, "delta_t_c": delta_t_c,
                 "copper_oz": copper_oz, "internal": internal},
                ["自然对流、单根走线", "不适用于大面积铺铜或强制风冷", "IPC 曲线本身有 ±10% 工程裕度"],
                "IPC-2221B 6.2")


def microstrip_z0(w_mm: float, h_mm: float, t_mm: float = 0.035,
                  er: float = 4.3) -> Dict[str, Any]:
    """外层微带特征阻抗（Hammerstad 简化式）。"""
    z0 = 87.0 / math.sqrt(er + 1.41) * math.log(5.98 * h_mm / (0.8 * w_mm + t_mm))
    return _ret(z0, "Ω", "Z0 = 87/√(er+1.41)·ln(5.98h/(0.8w+t))",
                {"w_mm": w_mm, "h_mm": h_mm, "t_mm": t_mm, "er": er},
                ["微带：一侧介质一侧空气", "未计绿油（绿油会使 Z0 降 1~3Ω）",
                 "w/h 在 0.1~10 之间误差 < 3%"],
                "Hammerstad & Jensen (1980)")


def stripline_z0(w_mm: float, b_mm: float, t_mm: float = 0.035,
                 er: float = 4.3) -> Dict[str, Any]:
    """内层带状线特征阻抗。b 为两块参考面之间的总介质厚度。"""
    z0 = 60.0 / math.sqrt(er) * math.log(4.0 * b_mm / (0.67 * math.pi * w_mm * (0.8 + t_mm / w_mm)))
    return _ret(z0, "Ω", "Z0 = 60/√er·ln(4b/(0.67πw(0.8+t/w)))",
                {"w_mm": w_mm, "b_mm": b_mm, "t_mm": t_mm, "er": er},
                ["带状线：上下都有参考面", "b 为两参考面间距（不是单层介质厚）"],
                "IPC-2141A")


def diff_pair_note(er: float = 4.3) -> Dict[str, Any]:
    """差分阻抗没有可靠闭式解 —— 这里只给结论，不给数字（防止编数）。"""
    return _ret(0.0, "—", "无（需 2D 场求解）", {"er": er},
                ["差分阻抗与间距/线宽/介质强耦合，闭式解误差可达 10~20%",
                 "正确做法：叠层确定后用场求解器算，或用板厂阻抗计算器复核"],
                "Bogatin, Signal and Power Integrity - Simplified")


def voltage_drop_mv(current_a: float, length_mm: float, width_mm: float,
                    copper_oz: float = 1.0) -> Dict[str, Any]:
    """走线直流压降。R = ρL/A。"""
    area_m2 = (width_mm * 1e-3) * (copper_oz * 35e-6)
    r = RHO_CU * (length_mm * 1e-3) / area_m2
    return _ret(current_a * r * 1000, "mV", "V = I·R, R = ρL/(w·t)",
                {"current_a": current_a, "length_mm": length_mm,
                 "width_mm": width_mm, "copper_oz": copper_oz},
                ["20°C 直流", "忽略过孔与焊点电阻", "不含交流趋肤效应"],
                "IPC-2152 / 通用公式")


def i2c_rise_time_ns(rp_ohm: float, cb_pf: float) -> Dict[str, Any]:
    """I²C 开漏上升时间（NXP UM10204）。tr ≈ 0.8473·Rp·Cb。"""
    tr = 0.8473 * rp_ohm * cb_pf * 1e-12 * 1e9
    return _ret(tr, "ns", "tr = 0.8473·Rp·Cb",
                {"rp_ohm": rp_ohm, "cb_pf": cb_pf},
                ["标准/快速模式（100k/400kHz）", "Cb 含走线、引脚、器件电容",
                 "400kHz 要求 tr ≤ 300ns"],
                "NXP UM10204 7.1")


def ne555_astable(r1_ohm: float, r2_ohm: float, c_f: float) -> Dict[str, Any]:
    """555 无稳态：f 与占空比。"""
    t = (r1_ohm + 2 * r2_ohm) * c_f
    f = 1.44 / t
    duty = (r1_ohm + r2_ohm) / (r1_ohm + 2 * r2_ohm) * 100
    return _ret(f, "Hz", "f = 1.44/((R1+2R2)·C)；D = (R1+R2)/(R1+2R2)",
                {"r1_ohm": r1_ohm, "r2_ohm": r2_ohm, "c_f": c_f},
                ["标准双电阻接法", "忽略电源电压与温度漂移", "占空比恒 >50%，做不到 50%"],
                "TI NE555 datasheet SLFS022")


def battery_runtime_h(capacity_mah: float, avg_current_ma: float,
                      efficiency: float = 1.0) -> Dict[str, Any]:
    """续航粗估：t = 容量 ÷ 平均电流（效率 <1 时乘进去）。"""
    if avg_current_ma <= 0:
        raise ValueError("avg_current_ma 必须 > 0")
    hours = capacity_mah * max(min(efficiency, 1.0), 0.1) / avg_current_ma
    return _ret(hours, "h", "t = C(mAh) / I_avg(mA) × 效率",
                {"capacity_mah": capacity_mah, "avg_current_ma": avg_current_ma,
                 "efficiency": efficiency},
                ["平均电流按占空比折算", "不含温升与老化", "DC-DC 效率按 0.8~0.9 代入"],
                "通用电池应用口径")


ALL = {
    "trace_width_ipc2221": trace_width_ipc2221,
    "microstrip_z0": microstrip_z0,
    "stripline_z0": stripline_z0,
    "diff_pair_note": diff_pair_note,
    "voltage_drop_mv": voltage_drop_mv,
    "i2c_rise_time_ns": i2c_rise_time_ns,
    "ne555_astable": ne555_astable,
    "battery_runtime_h": battery_runtime_h,
}
