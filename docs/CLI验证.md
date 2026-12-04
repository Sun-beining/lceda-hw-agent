# CLI 真实接入验证（2026-12-04）

> 目的：证明"本项目的每一步都走嘉立创EDA CLI 的真实接口"，而不是预置结果。
> 下面每条都是**本机实跑**的输出（只删了无关日志行，未改数字）。

## 环境

| 项 | 值 |
|---|---|
| 客户端 | `D:\lceda-pro` · **4.1.123.e61f456f**（原 3.2.186 就地升级） |
| CLI 入口 | `lceda-pro.exe`（同一可执行文件，V4 起内置子命令） |
| 平台 | Windows 11 · 无管理员权限 |

## 1. 自检

```bash
$ lceda-pro doctor
{"ok":true,"value":{"endpoint":"JLCEDAPro07494c2a","connected":false,
 "bridgeVersion":null,"versionMatch":null,"resultChannel":null},
 "logs":[],"durationMs":71}
```

`connected:false` 是正常的 —— 此时还没有编辑器会话。

## 2. 打开工程并拿到会话

```bash
$ lceda-pro open --path "D:\_dl\probe\示例工程_快速入门.eprj2" --headless true
{"ok":true,"value":{"sessionId":"05f52d4e-dcda-4f98-a82e-587f15782c5d",
 "renderId":1,"path":"D:/_dl/probe/示例工程_快速入门.eprj2","headless":true},
 "logs":[],"durationMs":1389}
```

```bash
$ lceda-pro session list
{"ok":true,"value":[{"sessionId":"05f52d4e-...","renderId":1,"status":"alive",
 "headless":true,"origin":"cli","path":"D:/_dl/probe/示例工程_快速入门.eprj2",
 "title":"D:/_dl/probe/示例工程_快速入门 | 嘉立创EDA(专业版) - V4.1.123"}]}
```

## 3. 调 `eda.*` 读真实工程数据

```bash
$ lceda-pro invoke --session <id> --code "return await eda.dmt_Project.getCurrentProjectInfo()"
{"ok":true,"value":{"itemType":"Project","uuid":"219ddee7...",
 "friendlyName":"示例工程_快速入门","name":"/示例工程_快速入门",
 "data":[{"itemType":"Board","name":"波形变换电路",
          "schematic":{"itemType":"Schematic","uuid":"82a499c5...",
                       "name":"波形产生与变换","page":[...]}}]}}
```

⇒ **这是真数据**：工程 → 板 → 原理图 → 页面，层级结构完整。

## 4. 可用的关键子命令（V4.1.123 实测 `--help`）

| 命令 | 用途 | 本项目会用到 |
|---|---|---|
| `open --path ... [--headless true]` | 打开工程，返回 sessionId；`.eprj3` 双向同步 | ✅ |
| `session list/close/abort` | 会话管理 | ✅ |
| `invoke --session <id> --code <js>` | 在编辑器命令空间跑 JS，调 `eda.*` | ✅ 核心 |
| `doc api [--class-name --method-name]` | 查 `eda` 命名空间 API | ✅ |
| `doc format [--type]` | 查**设计文件格式**（`.eprj3` 结构） | ✅ 核心 |
| `format validate <file>` | 校验生成/编辑后的 eprj3 源文本 | ✅ 写回前必跑 |
| `mode switch/query` | 离线 / 半离线模式 | 备用 |
| `--mcp http --port 3030` | **CLI 自带 MCP 服务** | ✅ agent 接入 |

## 5. 踩到的坑（写下来省下一次）

| 坑 | 表现 | 正确做法 |
|---|---|---|
| `invoke` 直接跟代码 | `{"ok":false,"error":{"code":"INVALID_ARGS","message":"code must be a non-empty string"}}` | 必须 `--code "<js>"`（或用 `--code-file`） |
| PowerShell 抓不到 stdout | `$x = & lceda-pro --help` 为空 | 用管道 `\| Out-String` 或 `Start-Process -Wait -RedirectStandardOutput` |
| 旧安装无 CLI | `Cannot find module 'D:\lceda-pro\doctor'` | V3.2 的 exe 只是 Electron 壳，**CLI 从 V4 才有** |
| 安装器忽略 `/DIR` | 指定 `D:\lceda-pro-v4`，实际**就地升级**了 `D:\lceda-pro` | 客户端有既存安装时会原地升级，无法并存（如需并存要手工复制目录） |
