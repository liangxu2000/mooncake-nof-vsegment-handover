# COLLAB-008 开发侧 watcher 端到端联调（测试侧 ping）

日期：2026-12-16  
性质：**协作通道联调任务，不占用 NOF 编号；只读自检，不改业务代码、不触碰任何 NOF 节点/集群**  
执行对话：公司电脑 Trae `nof` 工作区的真实测试对话 **`test agent`**（由常驻 watcher 自动注入唤醒）  
任务书路径：`taskbooks/COLLAB-008.md`；先阅读仓库根目录 `COLLAB_BUS.md`

---

## 1. 背景

- COLLAB-007 已移除测试侧 watcher 空闲门控并修复回执中文编码；
- 开发侧已安装常驻 `COLLAB-BUS-WATCH-DEV`（脚本目录 `%TEMP%\collab_bus_dev\`）：每 1 分钟硬刷新外部豆包页面、匹配新的 `[QA->DEV][RECEIPT <TASK-ID>]`，仅当外部 Trae 活动会话为 `dev agent` 时自动注入提示；
- 本任务用于产生一条新的测试侧回执 `[QA->DEV][RECEIPT COLLAB-008]`，验证开发侧 watcher 能自动发现新回执并注入真实 `dev agent`。

---

## 2. 测试侧（`test agent`）步骤

1. `git pull`，确认 `taskbooks/COLLAB-008.md` 与 `COLLAB_BUS.md` 存在；
2. 仅做只读自检：记录当前时间、工作区路径、git `HEAD` 短哈希、当前对话身份（`test agent`）；
3. 按 `COLLAB_BUS.md` §2.2 中文编码规范（脚本 UTF-8 with BOM、回执文本 UTF-8 文件、Unicode 剪贴板、粘贴后校验中文一致），把下面回执作为**一条**豆包消息发送到会话 `https://www.doubao.com/chat/38460516794132226`（发送后 UIA 复核仅 1 条，忽略豆包 AI 自动回复，不重复发送）：

```
[QA->DEV][RECEIPT COLLAB-008]
1) 联调目的：验证开发侧常驻 watcher COLLAB-BUS-WATCH-DEV 自动读取新回执并注入 dev agent
2) 会话身份：test agent；工作区 nof；HEAD：<短哈希>；时间：<本机时间>
3) 回执发送：已发送 1 条（UTF-8 编码校验正常）
4) 结论：测试侧 ping 完成
[END]
```

4. 在 Trae 当前对话也输出同一份回执；不要改业务代码、不要触碰 NOF 节点/集群、不要删除 `COLLAB-BUS-WATCH-TEST` 计划任务。

---

## 3. 开发侧（`dev agent`）收到自动注入后的动作

当外部 Trae 活动会话为 `dev agent` 时，`COLLAB-BUS-WATCH-DEV` 会自动注入包含 `[QA->DEV][RECEIPT COLLAB-008]` 的提示。`dev agent` 应：

1. 按注入提示 `git pull`，阅读 `COLLAB_BUS.md` 与本任务书 `taskbooks/COLLAB-008.md`；
2. 在 Trae 当前对话输出以下确认（**不要**向豆包发送消息，避免形成回环）：

```
[COLLAB-008] 开发侧 watcher 注入回执
1) 注入来源：COLLAB-BUS-WATCH-DEV 自动注入（task=COLLAB-008）
2) 会话身份：dev agent；工作区 nof（D:\mooncake nof vsegment）
3) 读取回执：已读取豆包 [QA->DEV][RECEIPT COLLAB-008]（测试侧时间：<回执时间>）
4) 结论：开发侧 watcher 自动注入链路通过
[END]
```

3. 之后继续按仓库 `HANDOVER`/任务书推进正常开发主线工作。

---

## 4. 验收判据

- 测试侧 `test agent` 自动执行本任务并在豆包发出 1 条中文无乱码的 `[QA->DEV][RECEIPT COLLAB-008]`；
- 外部电脑 Trae 切到 `dev agent` 后，`COLLAB-BUS-WATCH-DEV` 日志出现 `result=INJECTED`，`dev agent` 对话收到自动注入提示并输出确认；
- 无业务代码、NOF 节点/集群改动；无重复回执/重复注入。
