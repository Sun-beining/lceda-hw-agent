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


def trace_width_ipc2221(current_ma: float, delta_t_c: float = 10.0,
                        copper_oz: float = 1.0, internal: bool = False) -> Dict[str, Any]:
    """IPC-2221 图表法反解线宽。I = k·ΔT^0.44·A^0.725（A 单位 mil²）。

    ★ 2026-12-10 统一量纲：**电流一律 mA**（原来这里用 A、别处用 mA，模型传错就错 1000 倍）。
    """
    current_a = current_ma / 1000.0
    k = 0.024 if internal else 0.048
    area_mil2 = (current_a / (k * delta_t_c ** 0.44)) ** (1.0 / 0.725)
    t_mil = copper_oz * OZ_MIL
    w_mil = area_mil2 / t_mil
    return _ret(w_mil * MIL_MM, "mm", "I = k·ΔT^0.44·A^0.725 (A=mil²) → w = A / t",
                {"current_ma": current_ma, "delta_t_c": delta_t_c,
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


def voltage_drop_mv(current_ma: float, length_mm: float, width_mm: float,
                    copper_oz: float = 1.0) -> Dict[str, Any]:
    """走线直流压降。R = ρL/A。★ 电流统一 mA。"""
    current_a = current_ma / 1000.0
    area_m2 = (width_mm * 1e-3) * (copper_oz * 35e-6)
    r = RHO_CU * (length_mm * 1e-3) / area_m2
    return _ret(current_a * r * 1000, "mV", "V = I·R, R = ρL/(w·t)",
                {"current_ma": current_ma, "length_mm": length_mm,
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


def charge_mAh(current_ma: float, seconds: float) -> Dict[str, Any]:
    """单次动作消耗的电荷量：Q(mAh) = I(mA) × t(s) / 3600。

    ★ 2026-12-08 新增：指导模型在算"每次点亮耗多少电"时找不到这支，
      只能自己写 `150mA × 30s ÷ 3600 = 1.25 mAh` —— 这就是心算。
      它当场提出"请后端加一个 charge_mAh"，按分工这属于"缺工具"，补上。
    """
    if seconds < 0:
        raise ValueError("seconds 不能为负")
    q = current_ma * seconds / 3600.0
    return _ret(q, "mAh", "Q(mAh) = I(mA) × t(s) / 3600",
                {"current_ma": current_ma, "seconds": seconds},
                ["电流在整段时间内恒定（PWM 调光要按占空比折算成等效电流）",
                 "不含电池内阻造成的额外损耗"],
                "电荷量定义 Q = I·t（SI 换算：1 mAh = 3.6 C）")


def duty_charge_mAh(current_ma: float, seconds_on: float, times_per_day: float,
                    standby_ua: float = 0.0) -> Dict[str, Any]:
    """每天总耗电（含待机）：点亮 + 24h 待机，一次算清。"""
    if times_per_day < 0 or seconds_on < 0:
        raise ValueError("times_per_day / seconds_on 不能为负")
    active = current_ma * seconds_on * times_per_day / 3600.0
    standby = standby_ua / 1000.0 * 24.0
    return _ret(active + standby, "mAh/天",
                "Q_day = I_on × t_on × N / 3600 + I_standby(µA)/1000 × 24",
                {"current_ma": current_ma, "seconds_on": seconds_on,
                 "times_per_day": times_per_day, "standby_ua": standby_ua},
                ["待机电流按 24h 全时计入（低功耗设计里这项常常比点亮还大）",
                 "未计电池自放电（锂电约 2~3%/月）"],
                "电荷量定义 + 占空比折算")


def solar_daily_mAh(panel_w: float, peak_sun_h: float, efficiency: float,
                    v_batt: float) -> Dict[str, Any]:
    """太阳能板日均充进电池的电荷量：Q = P × h × η / V。"""
    if v_batt <= 0:
        raise ValueError("v_batt 必须 > 0")
    wh = panel_w * peak_sun_h * max(min(efficiency, 1.0), 0.01)
    return _ret(wh / v_batt * 1000.0, "mAh/天",
                "Q(mAh) = P(W) × h_peak × η / V_batt × 1000",
                {"panel_w": panel_w, "peak_sun_h": peak_sun_h,
                 "efficiency": efficiency, "v_batt": v_batt},
                ["peak_sun_h 是「等效峰值日照小时」，不是天亮时长（华东约 3~4h）",
                 "η 含光伏板温升、积灰、角度损失与充电 IC 效率，户外取 0.3~0.5",
                 "阴雨天按 10~20% 折算，做容量设计要按最差连续阴雨天校核"],
                "光伏系统能量平衡 P·h·η（通用口径）")


def battery_capacity_mAh(daily_mAh: float, autonomy_days: float,
                         dod: float = 0.8, derate: float = 0.8) -> Dict[str, Any]:
    """按"要撑几天"反推电池容量：C = Q_day × N / (DoD × 老化折减)。"""
    if dod <= 0 or derate <= 0:
        raise ValueError("dod / derate 必须 > 0")
    return _ret(daily_mAh * autonomy_days / (dod * derate), "mAh",
                "C(mAh) = Q_day × N_autonomy / (DoD × 老化折减)",
                {"daily_mAh": daily_mAh, "autonomy_days": autonomy_days,
                 "dod": dod, "derate": derate},
                ["DoD 是允许放电深度：锂电 0.8，LiFePO4 可到 0.9，铅酸只取 0.5",
                 "老化折减 0.8 表示 3 年后容量只剩 80%（锂电 300~500 次循环后的典型值）",
                 "低温会进一步降低可用容量（-20℃ 时锂电约剩 70%）"],
                "能量平衡 + 放电深度（电池应用通用口径）")


def power_w(v_volt: float, i_ma: float) -> Dict[str, Any]:
    """功率：P(W) = V × I(mA) / 1000。

    ★ 2026-12-08 新增：指导模型算"5V/100mA 板峰值功率"时点名要这支。
      这种一步乘法看着"心算不会错"，但一旦换成 0.55W / 3.7V 反推电流就会错。
    """
    return _ret(v_volt * i_ma / 1000.0, "W", "P(W) = V × I(mA) / 1000",
                {"v_volt": v_volt, "i_ma": i_ma},
                ["按直流稳态计算，不含开关瞬间的浪涌",
                 "交流/脉冲场景要另算有效值或峰值"],
                "电功率定义 P = U·I")


def cycle_count(times_per_day: float, years: float) -> Dict[str, Any]:
    """寿命期内的充放/动作次数：N = 每天次数 × 365 × 年数。"""
    if times_per_day < 0 or years < 0:
        raise ValueError("次数与年数不能为负")
    return _ret(times_per_day * 365.0 * years, "次", "N = n_per_day × 365 × 年数",
                {"times_per_day": times_per_day, "years": years},
                ["按 365 天/年，不含闰年", "浅充放（微循环）与深循环对寿命的伤害不同，"
                 "本式只数次数，不判寿命是否够 —— 那要对照电池 datasheet 的循环寿命曲线"],
                "计数定义（寿命校核的第一步）")


def charge_current_ma(capacity_mah: float, c_rate: float = 0.5) -> Dict[str, Any]:
    """按 C 倍率定充电电流：I(mA) = C(mAh) × C-rate。"""
    if capacity_mah <= 0 or c_rate <= 0:
        raise ValueError("capacity_mah / c_rate 必须 > 0")
    return _ret(capacity_mah * c_rate, "mA", "I(mA) = C(mAh) × C_rate",
                {"capacity_mah": capacity_mah, "c_rate": c_rate},
                ["锂电常规 0.5C，快充 1C 需 datasheet 允许",
                 "太阳能板电流有限时，实际充电电流受板子输出限制，不等于设定值",
                 "线性充电 IC 的功耗 = (Vin - Vbat) × I，压差大时必须降流防过热"],
                "电池 C 倍率定义（通用口径）")


def rc_time_constant_ms(r_ohm: float, c_uf: float) -> Dict[str, Any]:
    """RC 时间常数：τ(ms) = R(Ω) × C(µF) / 1000。"""
    if r_ohm < 0 or c_uf < 0:
        raise ValueError("R / C 不能为负")
    return _ret(r_ohm * c_uf / 1000.0, "ms", "τ(ms) = R(Ω) × C(µF) / 1000",
                {"r_ohm": r_ohm, "c_uf": c_uf},
                ["τ 是到 63.2% 的时间；工程上按 3~5τ 视作稳定",
                 "光敏电阻分压的抗干扰靠 τ 滤掉车灯/闪电，但 τ 太大会让开关灯延迟明显"],
                "RC 一阶电路 τ = RC")


def led_series_resistor_ohm(v_supply: float, v_f: float, i_ma: float) -> Dict[str, Any]:
    """LED 限流电阻：R(Ω) = (Vs - Vf) / I。"""
    if i_ma <= 0:
        raise ValueError("i_ma 必须 > 0")
    if v_supply <= v_f:
        raise ValueError("v_supply 必须大于 v_f，否则点不亮（需要升压或改串并联）")
    r = (v_supply - v_f) / (i_ma / 1000.0)
    p = (v_supply - v_f) * i_ma / 1000.0
    return _ret(r, "Ω", "R = (Vs - Vf) / I；P_R = (Vs - Vf) × I",
                {"v_supply": v_supply, "v_f": v_f, "i_ma": i_ma,
                 "建议电阻额定功率_w": round(p * 2, 3)},
                ["Vf 随温度下降（约 -2mV/℃），恒压驱动时电流会随温升增大",
                 "电池供电时 Vs 从 4.2V 掉到 3.3V，恒压限流会让亮度大幅变化 —— "
                 "要求亮度稳定就得用恒流驱动",
                 "电阻额定功率按算出的 2 倍选，避免发热烫手"],
                "欧姆定律 + LED 正向压降（通用口径）")


def current_ma(power_w: float, voltage_v: float) -> Dict[str, Any]:
    """由功率反推电流：I(mA) = P(W) / V × 1000。

    ★ 2026-12-08 新增：模型想算"0.44W LED 在 3.2V 下多少 mA"，
      点名要 current_ma，当时没有 → 只能心算。I=P/V 是最常被用错的一个式子
      （拿电池标称电压算 LED 侧电流，忽略升压/降压效率）。
    """
    if voltage_v <= 0:
        raise ValueError("voltage_v 必须 > 0")
    return _ret(power_w / voltage_v * 1000.0, "mA", "I(mA) = P(W) / V × 1000",
                {"power_w": power_w, "voltage_v": voltage_v},
                ["按直流稳态、效率 100% 计算",
                 "过 DC-DC 时要除以效率：电池侧电流 = 负载侧 / η（η 常取 0.8~0.9）",
                 "LED 这类非线性负载要用实际工作点电压，不是电源电压"],
                "电功率定义 P = U·I")


def temperature_rise_c(power_w: float, theta_ja_c_per_w: float) -> Dict[str, Any]:
    """结温/壳温升：ΔT(℃) = P(W) × θja(℃/W)。"""
    if theta_ja_c_per_w < 0:
        raise ValueError("theta_ja 不能为负")
    return _ret(power_w * theta_ja_c_per_w, "℃",
                "ΔT = P × θja；Tj = Ta + ΔT",
                {"power_w": power_w, "theta_ja_c_per_w": theta_ja_c_per_w},
                ["θja 依赖封装、焊盘铺铜面积、风冷条件 —— 同一颗芯片在不同板子上能差一倍",
                 "无风冷密闭外壳要按 datasheet 的最差条件取，别取典型值",
                 "算出的 Tj 必须留 20℃ 裕量（电解电容寿命按每降 10℃ 翻倍估算）"],
                "热欧姆定律 ΔT = P·θ（JEDEC 热阻定义）")


ALL = {
    "trace_width_ipc2221": trace_width_ipc2221,
    "microstrip_z0": microstrip_z0,
    "stripline_z0": stripline_z0,
    "diff_pair_note": diff_pair_note,
    "voltage_drop_mv": voltage_drop_mv,
    "i2c_rise_time_ns": i2c_rise_time_ns,
    "ne555_astable": ne555_astable,
    "battery_runtime_h": battery_runtime_h,
    "charge_mAh": charge_mAh,
    "duty_charge_mAh": duty_charge_mAh,
    "solar_daily_mAh": solar_daily_mAh,
    "battery_capacity_mAh": battery_capacity_mAh,
    "power_w": power_w,
    "cycle_count": cycle_count,
    "charge_current_ma": charge_current_ma,
    "rc_time_constant_ms": rc_time_constant_ms,
    "led_series_resistor_ohm": led_series_resistor_ohm,
    "current_ma": current_ma,
    "temperature_rise_c": temperature_rise_c,
}

# ★ 工具自举：把优化模型生成、经人批准的计算器并进来。
#   放在最后一行，保证 auto-gen 的条目不会覆盖手写条目（同名时手写优先）。
try:
    from . import extra as _extra
    for _k, _v in (_extra.ALL or {}).items():
        ALL.setdefault(_k, _v)
except Exception:                                         # noqa: BLE001
    pass
