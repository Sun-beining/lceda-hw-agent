# -*- coding: utf-8 -*-
"""forge.calc.extra —— **自动生成**的计算器（由优化模型写、经沙箱验证后入库）

这个文件是"工具自举"的落点：
  指导模型发现缺工具 → 写 〔缺工具：名字｜公式｜参数｜为什么〕
  → 报给优化模型 → 优化模型出实现 → 沙箱跑黄金值 → **人批准** → 追加到这里

★ 为什么不让人手写：
  需求里 80% 的算术都是老几样（P=VI、Q=It、τ=RC…），
  但每换一个领域就漏一支 —— 靠人补永远补不完，靠模型自己补才收敛。

★ 安全约束（写在这里比写在文档里管用）：
  1. 只能用 math 和内置类型，不许 import os/sys/subprocess/open
  2. 必须返回 dict，含 value/unit/formula/inputs/assumptions/source
  3. 必须自带至少一个黄金值用例，且必须跑过
  4. 只有人点了"装进工具箱"才落盘 —— 模型不能自己改自己的工具
"""
from __future__ import annotations

from typing import Any, Dict

# 由 forge.toolsmith.install() 追加。**不要手改这个字典**。
ALL: Dict[str, Any] = {}

# ── 自动生成：ldo_junction_temp（2026-12-08 16:26，人工批准入库）───────────────
def ldo_junction_temp(vin_v: float, vout_v: float, iout_ma: float, theta_ja_c_per_w: float, ta_c: float = 25.0) -> dict:
    if vin_v <= 0 or vout_v <= 0:
        raise ValueError("vin_v 和 vout_v 必须为正")
    if vin_v <= vout_v:
        raise ValueError("vin_v 必须大于 vout_v（LDO 需压差）")
    if iout_ma <= 0:
        raise ValueError("iout_ma 必须为正")
    if theta_ja_c_per_w <= 0:
        raise ValueError("theta_ja_c_per_w 必须为正")
    p_w = (vin_v - vout_v) * (iout_ma / 1000.0)
    tj_c = ta_c + p_w * theta_ja_c_per_w
    return {
        "value": round(tj_c, 4),
        "unit": "degC",
        "formula": "P=(Vin-Vout)*Iout; Tj=Ta+P*theta_ja",
        "inputs": {"vin_v": vin_v, "vout_v": vout_v, "iout_ma": iout_ma, "theta_ja_c_per_w": theta_ja_c_per_w, "ta_c": ta_c},
        "assumptions": [
            "LDO 全部压差功耗以热形式耗散，无其他损耗路径",
            "theta_ja 为稳态结到环境热阻，且散热条件（PCB/气流）与数据手册标定一致",
            "Iout 为恒定直流负载电流，忽略静态电流与瞬态"
        ],
        "source": "JEDEC JESD51 热阻定义 Tj=Ta+P*theta_ja；功耗 P=ΔV*I"
    }
ALL['ldo_junction_temp'] = ldo_junction_temp
