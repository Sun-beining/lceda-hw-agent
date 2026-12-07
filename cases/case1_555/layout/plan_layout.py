# -*- coding: utf-8 -*-
"""plan_layout.py —— 原理图布局规划器（模块分组 + 冲突消解 + 出坐标）

输入：每个器件的引脚包围盒（来自 sch_SourcePrimitiveComponent.get 的 pins）
输出：新的 (x, y) 坐标 + 一张"模块块"清单 + 预期包围盒

规则（可复核）：
  R1 每个器件有效包围盒 = 引脚盒 ± MARGIN（默认 30，单位 0.01 inch ≈ 0.76mm）
     —— 为什么加边距：官方重叠检查算的是"画布轴对齐包围盒"，含符号本体与文字，
        单纯用引脚盒会偏小（实测 U1/U2 官方交点比引脚盒大 36×51）
  R2 模块内垂直堆叠，间距 GAP_IN = 30
  R3 模块之间水平间隔 GAP_BLOCK = 80（视觉分块，也留接线通道）
  R4 一行放不下（> W_MAX）就换行；行间距 GAP_ROW = 80
  R5 所有坐标吸附到 10 的整数倍（0.1 inch 栅格），避免"差一点"引发的视觉杂乱
"""
import json, math

MARGIN = 30
GAP_IN = 30
GAP_BLOCK = 80
GAP_ROW = 80
W_MAX = 1080          # A4 横向可用宽度（1169 - 左右各 45 边距）
Y_TOP = 700           # 第一行顶边

# 实测数据（2026-12-07 采自工程）
PINBOX = {
 'U1': (-20, 50, 90, 80),    # (minX,minY,maxX,maxY) 引脚盒
 'U2': (35, 40, 135, 80),
 'J1': (80, 0, 180, 130),
 'D1': (155, 60, 195, 60),
 'R1': (200, 60, 240, 60),
 'R2': (245, 60, 285, 60),
 'R3': (20, 120, 60, 120),
 'R4': (65, 120, 105, 120),
 'C1': (110, 120, 150, 120),
 'C2': (155, 120, 195, 120),
 'C3': (200, 120, 240, 120),
 'BT1': (245, 100, 280, 150),
}
CUR = {k: (v[0] - (v[2]-v[0])//2 - 0, 0) for k, v in {}.items()}  # unused

# 当前锚点（用于换算：引脚盒是绝对坐标，锚点 = 器件 x,y）
ANCHOR = {'U1': (40,60), 'U2': (85,60), 'J1': (130,60), 'D1': (175,60),
          'R1': (220,60), 'R2': (265,60), 'R3': (40,120), 'R4': (85,120),
          'C1': (130,120), 'C2': (175,120), 'C3': (220,120), 'BT1': (265,120)}

def eff_size(des):
    """有效包围盒尺寸（宽, 高），引脚盒 + 两侧边距"""
    x0,y0,x1,y1 = PINBOX[des]
    return (x1-x0) + 2*MARGIN, (y1-y0) + 2*MARGIN

# 模块划分：按信号流（电源输入 → 充电 → 电池 → 振荡 → 输出）
BLOCKS = [
 ("A 电源输入", ['J1','C3']),
 ("B 充电",     ['U2','R4','C1']),
 ("C 电池",     ['BT1']),
 ("D 振荡",     ['U1','R2','R3','C2']),
 ("E 输出",     ['R1','D1']),
]

def snap(v): return int(round(v/10.0))*10

def plan():
    place = {}
    cx, cy = 60, Y_TOP
    row_h = 0
    blocks_meta = []
    for name, parts in BLOCKS:
        w = max(eff_size(p)[0] for p in parts)
        h = sum(eff_size(p)[1] for p in parts) + GAP_IN*(len(parts)-1)
        if cx + w > W_MAX and cx > 60:
            cx = 60
            cy -= row_h + GAP_ROW
            row_h = 0
        # 模块内垂直堆叠（顶对齐）
        top = cy
        for p in parts:
            pw, ph = eff_size(p)
            # 锚点取"有效盒中心"
            px = snap(cx + w/2)
            py = snap(top - ph/2)
            place[p] = (px, py)
            top -= ph + GAP_IN
        blocks_meta.append({"block": name, "x": cx, "w": w, "h": h, "parts": parts})
        cx += w + GAP_BLOCK
        row_h = max(row_h, h)
    return place, blocks_meta

def expected_boxes(place):
    out = {}
    for des,(px,py) in place.items():
        w,h = eff_size(des)
        out[des] = (px-w/2, py-h/2, px+w/2, py+h/2)
    return out

def overlaps(boxes):
    bad = []
    ks = list(boxes)
    for i in range(len(ks)):
        for j in range(i+1, len(ks)):
            a, b = boxes[ks[i]], boxes[ks[j]]
            ox = min(a[2],b[2]) - max(a[0],b[0])
            oy = min(a[3],b[3]) - max(a[1],b[1])
            if ox > 0 and oy > 0:
                bad.append((ks[i], ks[j], round(ox,1), round(oy,1)))
    return bad

if __name__ == "__main__":
    place, meta = plan()
    boxes = expected_boxes(place)
    bad = overlaps(boxes)
    print("  模块块：")
    for m in meta:
        print("    %-10s x=%-5d w=%-4d h=%-4d parts=%s" % (m['block'], m['x'], m['w'], m['h'], ','.join(m['parts'])))
    print("\n  新坐标（0.1 inch 栅格）：")
    for d in sorted(place): print("    %-4s -> (%d, %d)" % (d, *place[d]))
    print("\n  按【有效盒 + 规则】自算重叠：%d 处 %s" % (len(bad), bad if bad else ''))
    json.dump({"place": {k: list(v) for k,v in place.items()},
               "blocks": meta, "expected": {k: [round(x,1) for x in v] for k,v in boxes.items()},
               "overlaps": bad}, open("layout/plan.json","w",encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("  → layout/plan.json")
