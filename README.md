# 铸板 Forge · 端到端硬件开发 Agent

> 嘉立创EDA「AI 驱动硬件开发工具生态热身赛」参赛项目 · **AI Agent 赛道**
> 一句话需求进，可下单的制造包出。**叠层与阻抗是它的专精技能 —— 别人给的是猜的，它给的是算的。**

`#嘉立创EDA AI生态热身赛`

---

## 它是什么

一个能**真的把小板做出来**的 agent：

```
一句中文需求
   → 需求规格（每条可测）
   → 选型（立创库检索 + 参数核对）
   → 原理图（CLI 生成 + ERC）
   → 布局（规则驱动）
   → ★ 专精：叠层与阻抗（双算 + 不确定声明）
   → 制造包（Gerber / BOM / CPL）
   → 全程判据 + 复验
```

**为什么叠层是专精而不是全部**：社区最成熟的 `easyeda-agent` 在 README 里写明
「受控阻抗所需的介质厚度、Er 和铜厚无法从当前 `eda.*` API 完整读取，不能自动声称阻抗合格」。
这是官方承认的空白 —— 而"这根线多宽才是 50Ω"是工程师问得最多的问题之一。
所以本项目把这一块做成**深井**，其余环节做到"能跑通、可复现"即可。

---

## 能力边界（写清楚，比吹更重要）

| 做 | 不做 |
|---|---|
| 单页原理图、≤ 50 器件 | 多页层次图 / 千级器件 |
| 2 层 / 4 层，常规工艺 | HDI、盲埋孔阵列、阻抗板背钻 |
| 矩形 / 简单异形板框 | 复杂曲面、刚挠结合 |
| 低速数字 + 电源（I²C/UART/GPIO/LDO/升压） | DDR、PCIe、射频匹配、天线设计 |
| 叠层与阻抗：**给答案 + 给不确定度** | 声称"一定合格" |

> 之所以敢写"不做"：官方明说评审会**对照立项目标逐项核验**。
> 写满而做不到，比写少而做到，扣分更狠。

---

## 三条原则（也是评分点）

| 原则 | 具体做法 |
|---|---|
| **不猜** | 阻抗两条独立路径算：解析式（Hammerstad/IPC-2141）+ 场求解器。差 > 5% ⇒ 输出「不确定」，不给结论 |
| **不装懂** | 参数读不到时，列清缺什么，给"最坏情况"的降级结论，绝不静默套默认值 |
| **可复现** | 每个结论带判据编号 + 输入来源（路径/大小/时间/哈希）+ 复现命令；反例也留 |

---

## 目标验收表

见 [`docs/目标验收表.md`](docs/目标验收表.md)。
分两档：**MVP（必须）** 与 **Stretch（加分）**，状态如实标注。

当前状态：**立项阶段**，除环境与 CLI 打通外均未实现（见开发日志）。

---

## 快速开始

> `lceda-pro` 从 **V4.1 起内置 CLI**（V3.2 的 exe 只是 Electron 壳，没有 CLI）。
> 下面几步已在 **4.1.123** 上实测通过，输出见 [`docs/CLI验证.md`](docs/CLI验证.md)。

```bash
# 1. 自检
lceda-pro doctor

# 2. 打开工程并拿到会话（.eprj3 与编辑器双向同步）
lceda-pro open --path ./cases/case1/demo.eprj3 --headless true
lceda-pro session list

# 3. 读真实工程数据（只读，先证明接得上）
lceda-pro invoke --session <id> --code "return await eda.dmt_Project.getCurrentProjectInfo()"

# 4. 查 .eprj3 格式定义（写解析器前必做）
lceda-pro doc format
```

Agent 入口（开发中）：

```bash
python -m forge run --requirement "一块锂电池供电的 555 呼吸灯板，Type-C 充电" --out ./out/case1
```

---

## 骨架已就位（v0.1）

```bash
python -m forge check                       # 体检：工具注册表 + 判据 + 审计（exit 0/1）
python -m forge probe                       # 探针：客户端/CLI 是否可用
python -m forge run --case case1_555        # 脏上下文：判据应拦住（exit 1）
python -m forge run --case case1_555 --clean # 干净上下文：应全绿（exit 0）
```

架构与取舍见 [`docs/架构_骨架_v0.1.md`](docs/架构_骨架_v0.1.md)。

---

## 目录结构

```
docs/     目标验收表 · 开发日志 · CLI 验证 · 设计说明 · 复用声明
src/      agent 骨架：intent / select / schematic / layout / stackup / fab / judge
cases/    可运行案例（输入需求 + 期望产物）
```

---

## 开发记录

按天记录在 [`docs/开发日志.md`](docs/开发日志.md)，每次提交对应真实进展。

---

## 许可证

MIT（见 `LICENSE`）。

## 说明

本项目为赛事期间新立项开发。若复用作者既有开源组件，会在 [`docs/复用声明.md`](docs/复用声明.md) 中逐项列明来源与改动范围。
