# 开发规范 & 开发前准备

> 写给两个月后的自己：**先看这一页，再动手。**

---

## 一、`git push` 到底是什么

Git 有四个地方，很多人卡在分不清它们：

```
工作区            暂存区             本地仓库              远端仓库
(你改的文件)  →   (git add)   →   (git commit)   →   (git push)   →   GitHub
                ↑ 挑要提交的        ↑ 存成本地历史        ↑ 把历史送上网
```

- `git add` / `git commit` 都只动**你电脑上的 `.git` 目录**，断网也能做（所以现在 7 个提交没丢）。
- `git push` 才是**联网动作**：把本地多出来的提交打包，通过 HTTPS/SSH 传到 GitHub。
- `git status` 里 `[ahead 6]` 的意思就是：**本地比远端多 6 个提交，还没送出去。**

**所以"推送不通"= 本地一切正常，只是"快递发不出去"。**

---

## 二、这次的推送为什么不通（诊断过，不是猜）

| 测试 | 结果 | 说明 |
|---|---|---|
| `git ls-remote origin`（最小请求）| `CONNECT tunnel failed, response 502` | 代理拒绝了到 github.com:443 的隧道 |
| `curl -x 127.0.0.1:49343 https://github.com` | `HTTP/1.1 502 Bad Gateway` | **同一个代理对同一个站点也 502** ⇒ 不是 git 的问题 |
| 直连（去掉代理）| 超时无响应 | 裸连不通 |
| `gh api repos/...` | **成功**（返回 pushed_at）| 走的是 `api.github.com`，不是 `github.com`，路由不同 |
| SSH 22 / ssh.github.com:443 | 无响应 | 两条 SSH 通路都不通 |

**结论**：本机代理（`http://127.0.0.1:49343`）的上游对 `github.com` 返回 502，而 `api.github.com` 可达。
**不是仓库、不是权限、不是提交有问题**（`gh api` 已证明账号可读该仓库）。

### 三种解法（按优先级）

```bash
# ① 换代理节点 / 关掉再开（最可能有效，需要你在客户端操作）
# ② 若代理有可用节点，临时指定给 git：
git -c http.proxy=http://127.0.0.1:<可用端口> push origin master
# ③ 网络恢复后一条命令补推：
git push origin master --tags
```

**兜底（已做）**：`git bundle create ... --all` 生成了单文件备份
`E:\IAR PROJECTS\_backup\lceda-hw-agent-20261207.bundle`（1.1 MB，含全部分支与 tag）。
真要换机器，`git clone <bundle>` 就能完整恢复 —— **比 zip 靠得住，因为它连历史一起带走。**

---

## 三、每次开发前的 60 秒检查

```bash
git status -sb          # 有没有 ahead（上次没推上去的）
python -m forge check   # 骨架体检：工具/判据/审计（exit 0 才能继续）
git log --oneline -5    # 上次做到哪了
```

---

## 四、分支与提交规范（一个人也要有纪律）

| 项 | 规矩 | 为什么 |
|---|---|---|
| 主干 | `master` 永远可跑（`forge check` = 0）| 评审会 `git clone` 后直接跑 |
| 开发 | `dev` 或 `feat/xxx` 短分支 | 半成品不进主干 |
| 提交信息 | `type(scope): 一句话` + 空行 + 为什么 | 评审会看提交历史判断"是不是真做的" |
| type | `feat` / `fix` / `docs` / `test` / `chore` / `refactor` | 统一 |
| 提交粒度 | 一个提交只做一件事 | 回滚时才敢下手 |
| 里程碑 | 每次"能跑通新东西"打 tag（已打 `v0.1.0`）| 视频和验收表引用 tag，不引用"最新" |

**提交信息模板**

```
feat(tools): 加 place_component —— 支持坐标/旋转/位号

为什么：case1 的器件是脚本硬编码坐标，agent 需要能自己放。
判据：G-S3-01（重叠=0）；自检：放两颗同坐标应报 OVERLAP。
```

> 赛事要求"真实的连续开发记录"。**这个模板本身就是给评审看的证据**：
> 每条都能回答"做了什么 / 为什么 / 凭什么判它对了"。

---

## 五、还没做、但开发前该补的

| # | 事项 | 什么时候做 | 判据 |
|---|---|---|---|
| 1 | **push 恢复**（见第二节三解法）| 网络恢复时 | 远端 HEAD == 本地 HEAD |
| 2 | **pre-push 钩子**：推之前自动跑 `forge check` | D2 | 故意让 gate 红，push 应被拦住 |
| 3 | **GitHub Actions**：push 时跑 `forge check` | W2（公开仓库有 CI 是加分）| 徽章显示 passing |
| 4 | **案例冻结**：case1 的工程文件打 tag，避免后续改动破坏"黄金样本" | 已随 v0.1.0 | `git checkout v0.1.0 -- cases/case1_555` 可还原 |
| 5 | **判据表落地成文件**（`docs/目标验收表.md` 已有）+ 每条 gate 编号对应 | D3 | 验收表的每个编号都能在 `gates.py` 找到 |
| 6 | **故障注入清单**（3 类错误怎么写坏） | D4 | 每种注入都能被 gate 抓到 |
| 7 | **多模型配置**（key 不进仓库，用环境变量） | W7 | `.env.example` 存在，`.env` 在 .gitignore |

---

## 六、绝对不能进仓库的东西

| 东西 | 原因 |
|---|---|
| 任何 API key / token | 公开仓库 = 全世界可见，泄露要立刻吊销 |
| 公司项目的原理图 / PCB / BOM / 项目名 | **权属问题**，比技术问题严重 |
| 客户端安装包（238MB）| 仓库不是网盘 |
| `_backup/` 里的 bundle | 体积大，且含历史冗余 |

`.gitignore` 已有 Python 与临时目录规则；新增密钥类文件时必须先加规则再创建文件。

---

## 七、当前状态（2026-12-07 13:25）

```
本地分支 master · 领先 origin/master 7 个提交 · tag v0.1.0 已打
远端最后成功推送：2026-12-04T07:48Z（对应 18334ca）
备份：E:\IAR PROJECTS\_backup\lceda-hw-agent-20261207.bundle（--all）
```
