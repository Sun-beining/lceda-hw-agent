# CLI —— 给「另一个 agent」用的接口

> 用户原话：「有可能使用这个 agent 的不是人，是其它 agent。
>   图形 UI 方便人使用，命令行 CLI 方便 AI 使用。」

界面（`http://127.0.0.1:8810/`）是给人的；**这个文件描述的是给程序的**。

---

## 0. 先分清 CLI 和 MCP

| | CLI | MCP |
|---|---|---|
| 是什么 | 一个可执行程序，参数进 / stdout+exit code 出 | 一套 JSON-RPC 协议，规定"工具怎么自描述、怎么被调" |
| 谁调 | 人，或 agent 的 shell 工具 | agent 宿主直接调，不走 shell |
| 能自描述吗 | 不能（得读 `--help` 或本文档） | **能**（`tools/list` 返回名字+schema） |
| 适合 | 单步、可管道、可进 CI | 多步交互、结构化返回、权限控制 |

**关系**：CLI 是底座，MCP 是外壳。真要做 MCP server，内部照样调本文档里的这些函数。

---

## 1. 契约（比命令本身更重要）

**凡是给 agent 用的命令，都遵守三条：**

1. **`--json` 时 stdout 只有一段可解析 JSON**，不带标题、不带颜色、不带进度条。
2. **退出码是契约**，不用解析文字：

| 退出码 | 含义 | agent 该做什么 |
|---|---|---|
| `0` | 一次通过（检查模型判 pass） | 继续下一步 |
| `1` | 需要返修 / 还有未拍板项 | 读 `pending` 或 `questions`，补信息后重跑 |
| `2` | 跑挂了（网络/模型/参数） | 读 `error`，别重试同一个调用 |

3. **失败不静默**：任何降级（模型不可用、引用不足、工具缺失）都必须出现在 JSON 的
   `error` / `warning` / `pending` / `calc.failed` 里，不许"看起来成功其实没做"。

---

## 2. 主入口：`cycle`（一次跑完四个模型）

```bash
python -m forge.cli cycle \
  --req "做一个 5V 转 3.3V 的 LDO 供电小板，Type-C 输入，输出 300mA，给 nRF52832 用" \
  --slot "layers=2 层" --slot "supply=Type-C" --slot "current=300mA" \
  --json > out.json
echo $?     # 0=通过 1=要返修 2=挂了
```

| 参数 | 说明 |
|---|---|
| `--req` | 需求原话（必填） |
| `--slot k=v` | 已拍板的参数，可多次 |
| `--authorize` | 授权 AI 自己定未定项（等价于人说"你定吧"） |
| `--round N` | 第几轮（默认 1；返修时递增，防死循环） |
| `--no-tool` | 不自动造工具 |
| `--out PATH` | 把指导文件写到文件 |

**返回结构**（节选）：

```json
{
  "ok": true,
  "first_pass": false,
  "steps": [
    {"role": "guide",     "ok": true, "ms": 22973, "note": "出稿 5079 字"},
    {"role": "checker",   "ok": true, "ms": 34836, "note": "verdict=rework 意见7条"},
    {"role": "optimizer", "ok": true, "ms": 19643, "note": "建议 3 条"},
    {"role": "toolsmith", "ok": true, "note": "造 ldo_junction_temp：通过"}
  ],
  "guide":     {"kind": "doc", "md": "...", "pending": [], "calc": {...}, "cite": {...}},
  "checker":   {"report": {"verdict": "rework", "issues": [...]}},
  "optimizer": {"report": {"suggestions": [...]}},
  "toolsmith": {"gap": {...}, "draft": {"ok": true, "code": "..."}}
}
```

**如果 `guide.kind == "ask"`**：说明还有没拍板的事，`steps[0].ok=false`，
`stopped_at="guide（还有未拍板项）"`，`guide.questions` 里是待定项。
这时候**不要**往下走 —— 要么补 `--slot`，要么加 `--authorize`。

---

## 3. 单步命令

```bash
# 只问不写（S1 需求沟通）
python -m forge.cli ...            # 暂无独立子命令，走 HTTP /api/clarify

# 知识库检索（带出处）
python -m forge.cli kb "锂电 过放保护"

# 计算器（数字不靠模型编）
python -m forge.cli calc charge_mAh current_ma=150 seconds=30

# 复用闸门（开工前查有没有现成的）
python -m forge.cli reuse "555 呼吸灯" --reason "..."

# 四个角色的职责与能力矩阵
python -m forge.cli roles
```

---

## 4. 工具自举（模型缺工具时）

```bash
# 看还有哪些缺口没造
python -m forge.cli tools gaps --json

# 让优化模型造一支（内部会跑沙箱 + 交叉对账）
python -m forge.cli tools draft --name ldo_junction_temp --json > draft.json

# ★ 只有人能走这一步：把代码装进工具箱
python -m forge.cli tools install --name ldo_junction_temp --file ldo.py --json
```

**为什么 install 必须人来做**：工具是模型判断力的延伸。让它自己往里塞，
等于让它自己改自己的尺子 —— 塞进去一个错公式，后面所有项目都会拿错尺子量。

`draft` 的返回里有个关键字段 `cross`：另一个模型**只看公式**独立算的结果。
`agree=false` 时 `conflict=true`，**不自动判谁对**（复核模型自己也会算错，
实测 GLM 把 `25+0.85×50` 算成 50）。此时把 `formula` 和 `args` 摊开给人判。

---

## 5. HTTP 接口（想走网络时）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 知识库/计算器数量、key 是否就绪 |
| GET | `/api/tools/gaps` | 待造的工具缺口 |
| POST | `/api/cycle` | 一次跑完四模型（同 CLI `cycle`） |
| POST | `/api/ask` | 只出稿 |
| POST | `/api/clarify` | 只追问 |
| POST | `/api/audit` | 只审查 |
| POST | `/api/optimize` | 只给建议 |
| POST | `/api/tools/draft` | 造工具（不装） |
| POST | `/api/tools/install` | 装工具（人触发） |

---

## 6. 给 agent 的最小调用范式

```
1. cycle --req "..." --json
2. 读 exit code
   0 → 拿 guide.md + checker.report，交付
   1 → 看 guide.kind
        "ask" → 把 questions 抛给用户/上游，拿到答案后带 --slot 重跑
        "doc" → 看 checker.report.issues，改完重跑（--round 递增）
   2 → 读 error，别重试
3. 如果 toolsmith.draft.ok → 提示人去 install
```

**不要**做的事：
- 不要解析人类可读的输出（`--json` 才是契约）
- 不要跳过 `checker` 直接用 `guide.md`（它是没审过的草稿）
- 不要自动 `install` 工具（那是人的决定）
