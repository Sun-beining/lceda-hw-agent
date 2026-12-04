# 案例 1（练习跑）· 555 呼吸灯 + Type-C 充电

> 目的：按赛事"报名前必做"，用 `lceda-pro` CLI + `easyeda-cli` Skill 真跑一遍。
> 记录全部为本机实跑输出，未修饰。

## 0. 环境

| 项 | 值 |
|---|---|
| 客户端 | 4.1.123.e61f456f（CLI 内置） |
| Skill | `easyeda/easyeda-cli-skill`，装在 `~/.workbuddy/skills/easyeda-cli` |
| 检测 | `detect-easyeda-cli.sh --text` → edition=lceda-pro · version=4.1.123 · **CLI usable: true** |
| 运行模式 | **ONLINE**（`mode query` → `{"mode":"ONLINE"}`）|
| 会话 | `lceda-pro open --headless true` → sessionId `0f7cfc15-...` |

> ⚠️ 因为模式是 ONLINE，`createProject` 会忽略 `fileFormat`，工程落在**云端**，
> 不是本地 `.eprj3` 文件夹。要产出可提交的 `.eprj3`，需要把客户端切到半离线/全离线模式
> （`mode switch` 在 ONLINE 下调不动，必须在客户端设置里改）。

## 1. 建工程 + 原理图页

```js
const pid = await eda.dmt_Project.createProject('555呼吸灯_练习_' + stamp, 'case1-555-' + stamp,
                                                 undefined, undefined, 'competition practice');
await eda.dmt_Project.openProject(pid);          // ★ 必须显式打开，否则后续 API 看不到工程
await eda.dmt_Project.waitForReady(pid, 60000);
const su = await eda.dmt_Schematic.createSchematic();      // → "Schematic1"
const pu = await eda.dmt_Schematic.createSchematicPage(su); // → "P1"
```

实测返回：
```json
{"projectId":"fc6e83b9...","friendlyName":"555呼吸灯_练习_1796369902310",
 "schematicName":"Schematic1","pageName":"P1","pageCount":1}
```

## 2. 器件检索 + 放置（Source API）

```js
const hit = (await eda.lib_Device.search('NE555')).find(d => d.name === 'NE555');
await eda.sch_SourcePrimitiveComponent.add({
  projectId, schematicName, pageName, libraryUuid: hit.libraryUuid, name: hit.name, x, y, designator
});
```

实测：**12 个器件中 11 个一次放成功**，只有 10K 电阻名字猜错。

| 位号 | 器件 | 结果 |
|---|---|---|
| U1 | NE555 | ✅ |
| U2 | TP4056 | ✅ |
| J1 | TYPE-C-16PIN | ✅ |
| D1 | LED0603-R | ✅ |
| R1 | RMC06031K1%N | ✅ |
| R2 | RMC060310KFN（10K）| ✅（先误放 110K，已删掉重放）|
| R3 | RMC0603100K5%N（100K）| ✅ |
| R4 | RMC06031.2K1%N（1.2K，充电电流设定）| ✅ |
| C1 | CC0805KKX7R6BB106（10µF）| ✅ |
| C2 | CC0603KRX7R9BB104（100nF）| ✅ |
| C3 | CC0603KRX7R9BB105（1µF）| ✅ |
| BT1 | XH2.54-2P 贴片卧式（电池座）| ✅ |

## 3. 踩到的坑（都真实发生）

| 坑 | 现象 | 解法 |
|---|---|---|
| `createProject` 后直接 `createSchematic` | `createSchematic returned undefined` | 必须先 `openProject(pid)` 再 `waitForReady` |
| `getAllProjectsUuid()` | 返回 0 条（裸编辑器会话）| 不要靠它找工程；createProject 的返回值才是真 |
| `get({...identity})` | `PARAM_REQUIRED: primitiveId 与 designator 必须给出其一` | 只能按单个位号/图元查，不是列表接口 |
| 10K 电阻名字 | `RMC0603110K1%N` 是 **110K**，被 `/10K/` 正则误匹配 | 必须精确匹配器件名，不能模糊匹配 |
| `--version` | `UNKNOWN_FLAG` | 版本从 `--help` 头部读 |

## 4. 当前状态 & 下一步

- ✅ 工程、原理图页、12 个真实库器件已落地（客户端已激活窗口，可直接看）
- ❌ 还没连线（下一步：`sch_SourcePrimitiveWire.add` + `sch_SourcePin.getGeometry` 取引脚坐标）
- ❌ 还没导出 BOM/网表（下一步：找 `eda.*ManufactureData` 的导出接口）
- ❌ 还没有本地 `.eprj3`（需要先把客户端切到半离线模式）

## 5. 复现命令

```bash
lceda-pro doctor
lceda-pro open --headless true            # 取 sessionId
lceda-pro invoke --session <id> --code-file step1_create.js
lceda-pro invoke --session <id> --code-file step3_place.js
lceda-pro activate                         # 把窗口调出来看
lceda-pro session close --session <id>
```

---

## 6. 切到半离线后的重做（2026-12-04 15:47）

**为什么重做**：切模式后，之前那个工程是**云端**的，本地工作区看不到它 —— 这是模式隔离，
不是丢数据。既然赛事要 `.eprj3`，正好借这次重建成**本地文件夹工程**。

```
mode query  → {"mode":"HALF_OFFLINE"}
createProject(..., fileFormat 默认为 EPRJ3) → 落在 D://lceda-pro//projects//Forge_555_<stamp>//
```

**落盘结构（这是 `.eprj3` 的真身）**

```
Forge_555_1796370435595/
├── forge_555_1796370435595.eprj3      ← 工程索引（534B JSON：boards/format:"folder"）
├── eprj3-intro.md                     ← 官方自带：格式说明（.eprj3 = 文件夹化、Git 友好）
├── sch/Schematic1_1/
│   ├── p1.esch2                       ← 450KB，行式 JSON：{"type":...}||{...}|
│   └── schematic1_1.ecfg              ← 该原理图的设计规则
├── pcb/pcb1.epcb2
└── panel/panel1.epan2
```

> **关键认知**：`.eprj3` 不是单个数据库文件，而是**一堆可读 JSON 的目录**，
> 所以"读工程/改工程/版本管理"三件事天然成立 —— 这正是本项目选择它做底座的理由。

**这一轮结果**

| 动作 | 结果 |
|---|---|
| 建本地工程 | `Forge_555_1796370435595` |
| 清理重复原理图 | 删掉空的 `Schematic1`，保留有页的 `Schematic1_1` |
| 放器件 | **12/12 全部成功**（`step4_place_local.js`）|
| 可见窗口 | `open --path ...\forge_555_....eprj3` → 已在你屏幕上打开 |
| 入库 | 整个工程复制到 `cases/case1_555/project/`（459KB）|

**新坑**

| 坑 | 现象 | 解法 |
|---|---|---|
| 云端工程与本地工程互不可见 | 切模式后"没看到项目" | **不是丢**：online 的工程在云端，half-offline 只看本地。要本地就先建本地工程 |
| `createProject` 在同一工程里可能留下多个原理图 | `Schematic1` 与 `Schematic1_1` 并存，空的在前 | `dmt_Schematic.deleteSchematic()` 删空的，再用有页的那个 |
| `.eprj3` 索引文件名会被小写化 | 目录 `Forge_555_...`，索引文件 `forge_555_....eprj3` | 不要按目录名硬拼文件名，用 `os.listdir` 找 `*.eprj3` |
