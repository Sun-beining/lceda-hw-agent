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

## 双读者：给人看，也给执行模型看

每份文档末尾自动追加 **「给执行模型的结构化摘要」**（JSON：specs / must_check / kb_refs / next_actions），
确定性生成、不额外花 token。

**联网已接**：`/api/ask` 在知识库覆盖不足（≥3 分条目 <3 条）时自动调 DeepSeek 服务端搜索，
结果以 `[EXT:url]` 引用；界面上可点开核对来源。

主动沟通（CONSULT）的设计见
[`docs/下一步_双读者_主动沟通_联网.md`](docs/下一步_双读者_主动沟通_联网.md) —— **这两项目前尚未实现**。

---

## 常驻监控与优化日报

```bash
curl localhost:8777/api/watch                 # 监控状态 + 近50次指标 + 最近告警
curl -X POST localhost:8777/api/watch/report  # 立即出日报（落盘 .forge_memory/reports/）
```

- 服务启动即自动巡检（每 300s），4 条规则：错误率 / 引用率 / 单次成本 / 响应时长
- 同一告警有冷却（15~30 分钟），不会刷屏
- 日报含：运行指标 · 告警 · **知识库缺口（标注是否已覆盖）** · 优化建议

详见 [`docs/监控与日报.md`](docs/监控与日报.md)。

---

## 检查模型 / 优化模型已启用

```bash
curl -X POST localhost:8777/api/audit    -d '{"md":"<文档>","message":"<需求>"}'  # 检查模型审一遍
curl -X POST localhost:8777/api/optimize -d '{}'                                  # 优化模型给建议
```

界面上每份文档下方有「让检查模型审一遍」「让优化模型给建议」两个按钮。
**检查模型默认用另一家厂商**（如智谱 GLM-4-Flash），避免"自己批自己"。

免费额度与注册步骤见 [`docs/免费模型_API_注册指引.md`](docs/免费模型_API_注册指引.md)。

---

## 四本记忆（带上下文思考）

四个角色各一本记忆（`.forge_memory/<role>.jsonl`，已 gitignore），每次调模型前自动注入：

- **指导**记：用户要什么 / 确认过什么 / 问过什么
- **执行**记：哪些工具在什么情况下失败
- **检查**记：哪些判据常红、哪些处方有效
- **优化**记：哪些经验已固化
- **用户偏好**（`user.json`）跨角色共享，界面右上角可改「风格」

实测：同一句需求问两次 —— 第一次 6 个问题，把"已答"写进记忆后再问变 5 个，
且**少掉的正是那 4 个已答项**，还引用了记忆里的 `220VAC 2A` 追问爬电距离。

设计与边界见 [`docs/记忆与上下文.md`](docs/记忆与上下文.md)。

---

## 四个模型已接入（可跑）

```bash
python -m forge roles   # 四张角色卡 + 能力矩阵（谁能用什么，一览）
python -m forge demo    # 注入故障 → 检查打回 → 执行修好 → 优化沉淀经验
```

权限是**代码**不是建议：执行模型调 `gates.run` 会当场 `PermissionDenied`；
任何角色都不能 `gate.relax`（放宽判据）。
详见 [`docs/四模型接入_角色卡与能力矩阵.md`](docs/四模型接入_角色卡与能力矩阵.md)。

---

## 四模型架构（指导 / 执行 / 检查 / 优化）

完整设计见 [`docs/系统设计_四模型架构.md`](docs/系统设计_四模型架构.md)：职责边界、协作流程、
四类产物（TaskSpec / Artifacts+Trace / Verdict / ToolProposal·Lesson·判据增量）、
检查模型 10 类检查项、以及"谁检查检查者"。

已落地的第一条闸门是 **C5 复用检查**（开工前查"是否重复造轮子"）：

```bash
python -m forge reuse "算一下微带线阻抗"        # → REUSE（命中已有计算器）
python -m forge reuse "写一个 3D 外壳渲染器"    # → BUILD → 不许开工（要 --reason）
python -m forge reuse "写一个 3D 外壳渲染器" --reason "查过 calc/kb/官方skill/旧资产，无现成方案，必须自研"
```

---

## 怎么跑起来（有后端 = 真思考）

```bash
python -m forge.serve            # http://127.0.0.1:8777
# 浏览器打开该地址：界面会调 /api/ask → 检索知识库 → 查复用 → 判断槽位
# → DeepSeek 组织文档（约 15~25 秒）→ 引用闸门校验 → 返回带 [K-xxx]/[CALC:name] 的文件
```

直接双击 `web/index.html` 也能开，但那是**本地规则模式**（不思考），页面顶部徽章会写明。
两者的区别不是"好不好看"，是**有没有真的查库、算数、被闸门拦**。

---

## 界面（v0.2）：原理图设计助手

打开 `web/index.html`（无需服务器、无第三方依赖）：

- 左侧对话：描述需求，或点示例；**缺关键参数会先追问**（层数/电流/供电/板框/高速），答完才出文件
- 追问的取舍与旧框架 S1 的对应关系见 [`docs/S1_需求追问设计.md`](docs/S1_需求追问设计.md)
- 右侧出文档：**原理图要点 / PCB Layout 注意事项 / 检查表**，可切页签、可下载 `.md`
- PCB 部分固定覆盖三件事：**阻抗控制 · 信号干扰 · 回流路径**，并按模块给具体注意
- 最后一节专门列「需要你确认的参数」—— 不猜

```bash
node web/test_generator.js          # 生成器功能测试（4 个用例）
node web/test_generator.js --dump   # 额外导出示例到 docs/
```

示例产物：[`docs/示例_原理图设计指导_555.md`](docs/示例_原理图设计指导_555.md)

> 当前是**规则库驱动**（演示模式），尚未接大模型；接模型是下一步。
> 界面里已明确标注这一点，避免让人误以为是模型输出。

---

## 知识库 · 经验库 · 计算器（反幻觉的三根柱子）

```bash
python -m forge kb "Type-C 插上没电"            # 检索知识库（带出处/适用条件/反例）
python -m forge calc trace_width_ipc2221 current_a=1 delta_t_c=10   # 数字由函数算，不由模型编
python tests/run.py                              # 22 条断言：计算器黄金值 + 检索 + 引用闸门
```

- **知识库** `forge/kb/entries.json`：14 条，每条带 `claim / when / why / evidence / counter_example`
- **经验库**：`K-LESSON-*` 专门放我们踩过的坑（CC 漏下拉 / 网络标号重复 / 3.3V≠来源）
- **计算器** `forge/calc/`：7 支，带公式、前提、黄金值；差分阻抗**故意不给数字**
- **引用闸门** `forge/judge/cite.py`：技术性断言必须挂 `[K-xxx]` 或 `[CALC:name]`，否则判不过

设计与取舍见 [`docs/知识库_经验库_计算器.md`](docs/知识库_经验库_计算器.md)。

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
