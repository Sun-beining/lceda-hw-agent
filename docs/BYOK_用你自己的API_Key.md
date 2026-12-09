# 用自己的 API Key（BYOK）

> 目标用户：**评测专家 / 想用自己的模型的用户**。
> 你粘上自己的 key，就能在模型下拉里选它，**用你的额度、记你的 token**。

---

## 怎么用（30 秒）

1. 打开界面 → 输入框那一排点 **🔑**
2. 选一家（DeepSeek / 智谱 / 硅基流动 / 阿里百炼 / 腾讯混元）
3. 把 key 粘进右边的框 → 点 **测**
   - `✔ 能用（deepseek-flash）` = 通了
   - `✘ HTTP 401 key 无效或已过期` = key 不对
4. 点 **存**
5. 模型下拉里会多出一组 **「我的 Key（记你的 token）」**，选它即可

想用别家（OpenAI / Claude 中转 / 自建 vLLM）？面板最下面有 **自定义**：
填 `base`（到 `/v1` 为止，**不要**带 `/chat/completions`）+ 模型名 + key。

```
✓ https://api.openai.com/v1
✗ https://api.openai.com/v1/chat/completions
```

---

## Key 存在哪（这是评测专家最该问的）

| 位置 | 存不存 | 说明 |
|---|---|---|
| **你的浏览器 localStorage** | ✅ 存 | `forge_keys_v1`，明文。**清缓存/换浏览器就没了** |
| 服务端磁盘 | ❌ **不存** | 每次请求随 body 带过去，用完即弃 |
| 服务端内存 | ⚠️ 只在一次请求内 | 用线程局部变量（`threading.local`），请求结束就丢 |
| 日志 / 返回体 | ❌ **不存** | 只回显 `sk-abc…wxyz` 打码形式 |

**推论**：换一台电脑、换一个浏览器，要重新粘。这是故意的 —— 落盘就意味着
它可能被备份、被同步、被误提交到 git。

**风险提示（说实话）**：
- 本工具默认跑在 `127.0.0.1`，key 不出本机。
- 如果你把它**部署到公网**给别人用，请务必上 HTTPS ——
  否则 key 在网络上明文传输。
- 任何拿到你浏览器 localStorage 的脚本都能读走 key。别在装了不明插件的浏览器里粘生产 key。

---

## 计费怎么显示

| 情况 | 界面显示 |
|---|---|
| 服务端已配的模型（价格表里有） | `12345 tokens · ¥0.0180` |
| 你自带的模型（价格表里没有） | `12345 tokens · 按你的账单` |

**不编一个假的钱数**。`_price_of()` 对未知模型返回 `in=0, out=0, unknown=1`，
前端据此显示"按你的账单"，而不是骗你一个 `¥0.0000`。

---

## 自己验一遍（不想开浏览器）

```bash
# 测 key 能不能用（只发 1 个 token，几乎不花钱）
curl -X POST http://127.0.0.1:8810/api/keytest \
  -H "Content-Type: application/json" \
  -d '{"provider":"deepseek","key":"sk-你的key"}'
# → {"ok": true, "model": "deepseek-flash", "masked": "sk-abc…wxyz", ...}

# 用你的 key 跑一次追问
curl -X POST http://127.0.0.1:8810/api/clarify \
  -H "Content-Type: application/json" \
  -d '{"message":"做一个 3.3V LDO 小板",
       "conn":{"base":"https://api.deepseek.com","key":"sk-你的key",
               "provider":"deepseek","model":"deepseek-flash"}}'
```

`conn` 字段会被塞进线程局部变量，**整条链**（ask → audit → optimize → 造工具）
都用这个 key，不会中途掉回服务端的 key。

---

## 已知限制（诚实清单）

- **定时任务**用的是服务端 key（后台线程没有"当前用户"的概念）。
  想让定时任务也用你的 key，得在任务里存 key —— 那就落盘了，**故意没做**。
- **多用户同时用**：各自浏览器各自的 key，互不干扰（线程局部 + 每次请求带）。
  但服务端只有一份 `.forge_memory`，记忆和任务板是共享的。
- **自定义厂商**不做模型名校验 —— 填错名字会得到一个 404，那就是填错了。
