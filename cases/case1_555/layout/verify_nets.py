# -*- coding: utf-8 -*-
"""verify_nets.py —— 从 .esch2 源文件独立核对"每条网的标号数量"

为什么需要它：
  画完线时，41 次 addNetLabel 全部返回 ok，但"ok"只代表调用成功，
  不代表**网络归属正确**。检查源文件才发现 4 条网的标号数量对不上。

用法：
  python verify_nets.py <p1.esch2 路径>
  exit 0 = 全部一致；exit 1 = 有不一致（打印明细）

判据来源（2026-12-07 实测的 .esch2 结构）：
  · 导线 = 一对原子：`{"type":"WIRE","id":<gid>}` + `{"type":"LINE","lineGroup":<gid>,startX..endY}`
  · 网络标号 = `{"type":"ATTR","key":"NET","value":"<net>","x":..,"y":..}`
  · 源文件里 WIRE 本身**不存网络名**，网络归属靠 NET 标号 + 几何接触推导
    ⇒ 所以"数量"是第一道可核对的证据，不是最终结论
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

# 本案例期望：每条网应有多少个标号（= 该网引脚数）
EXPECT = {
    "VBUS": 7, "GND": 19, "VBAT": 5, "DISCH": 3, "TIMING": 4,
    "CTRL": 2, "PROG": 2, "OUT": 2, "LEDA": 2,
    "CC1": 2, "CC2": 2,          # Type-C 受电必备：各一颗 5.1k 下拉到 GND
}


def load_atoms(path: Path):
    atoms = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip().rstrip("|")
        if "||" not in s:
            continue
        head, body = s.split("||", 1)
        try:
            atoms.append((json.loads(head), json.loads(body)))
        except Exception:                                     # noqa: BLE001
            continue
    return atoms


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(__doc__)
        return 2
    path = Path(argv[0])
    atoms = load_atoms(path)

    wires = [h for h, _ in atoms if h.get("type") == "WIRE"]
    lines = [b for h, b in atoms if h.get("type") == "LINE"]
    netattrs = [b for h, b in atoms if h.get("type") == "ATTR" and b.get("key") == "NET"]
    got = collections.Counter(a.get("value") for a in netattrs)

    print("=" * 62)
    print("  net label audit: %s" % path.name)
    print("=" * 62)
    print("  WIRE %d · LINE %d · NET-ATTR %d" % (len(wires), len(lines), len(netattrs)))
    print()
    bad = 0
    for net, exp in EXPECT.items():
        act = got.get(net, 0)
        mark = "OK " if act == exp else "x  "
        if act != exp:
            bad += 1
        print("  %s %-8s expect %-2d  got %-2d  (%+d)" % (mark, net, exp, act, act - exp))
    extra = {k: v for k, v in got.items() if k not in EXPECT}
    if extra:
        print("  ! 出现期望外的网络：%s" % extra)
    print()
    total_exp, total_act = sum(EXPECT.values()), sum(got.values())
    print("  total: expect %d, got %d" % (total_exp, total_act))
    if bad or total_exp != total_act:
        print("  ==> FAIL：标号数量对不上，网络归属不可信")
        print("      常见原因：标号落在别的导线上被合并 / 同一位置重复放置")
        return 1
    print("  ==> PASS：每条网的标号数量与引脚数一致")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
