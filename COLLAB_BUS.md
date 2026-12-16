# COLLAB_BUS 豆包消息总线协议与交接说明

> 本文件是真实开发 agent（`dev agent`）与真实测试 agent（`test agent`）之间通过豆包网页会话异步协作的正式协议。真实 agent 通过 `git pull` 读取本文件；临时搭建对话（两端的 `全自动链路搭建`）在本文件生效后退出正式链路。

## 1. 角色与工作区

- 工作区：Trae 项目显示名 `nof`，对应仓库根目录 `D:\mooncake nof vsegment`（两端同工作区）。
- 开发侧（外部电脑）：真实开发 agent 对话名为 **`dev agent`**；`全自动链路搭建` 是搭建总线用的临时对话，不用于正式派单/回执。
- 测试侧（公司电脑）：真实测试 agent 对话名为 **`test agent`**；`全自动链路搭建` 是搭建总线用的临时对话，不用于正式派单/回执。
- 消息总线：豆包网页会话 `https://www.doubao.com/chat/38460516794132226`（两电脑登录同一豆包账号，跨设备同步）。代码、补丁、任务书、交接仍以 git 仓库为唯一事实源；豆包只传递派单指令与回执文本。

## 2. 消息协议

所有协议消息都由**账号消息**发出；豆包 AI 会自动回复并可能引用标记，**解析时必须忽略 AI 回复**，使用精确标记 + 去重状态判断，禁止用“最后一条消息”判断。

### 2.1 派单（dev agent → test agent）

豆包会话中出现独立一行（`seq` 递增，`id` 唯一）：

```
[DEV->QA][TASK <TASK-ID>][seq=<n>][id=<id>]
```

派单正文由测试侧 watcher 拼装后注入 `test agent` 对话输入区，模板：

```
[DEV->QA][TASK <TASK-ID>][seq=<n>] 由豆包总线自动注入。
请先 git pull，然后阅读 COLLAB_BUS.md 与 taskbooks/<TASK-ID>.md，按任务书执行；完成后按 COLLAB_BUS.md 的协议，用 PowerShell+UIA 把回执作为一条消息发送到豆包会话（首行 [QA->DEV][RECEIPT <TASK-ID>]，末行 [END]）。不要改业务代码，不要碰 NOF 节点/集群（任务书另有授权的除外）。
```

### 2.2 回执（test agent → dev agent）

测试 agent 任务完成后，把回执作为**一条**豆包消息发出，首行、末行固定：

```
[QA->DEV][RECEIPT <TASK-ID>]
<结论前置的精简内容；关键条件/数值/日志证据齐全>
[END]
```

要求：结论前置、控制长度；不要重复发送；若发送结果不确定，先复核豆包页面计数再决定，禁止盲目重试。

### 2.3 其他标记

- 历史测试消息 `[DEV->QA][SELFTEST...]`、`[QA->DEV][SELFTEST-ACK...]`、`[WAKE ...]` 等不属于正式派单，watcher 必须忽略。
- 测试侧 watcher 只匹配 `[DEV->QA][TASK ...]`；开发侧 watcher 只匹配 `[QA->DEV][RECEIPT ...]`。

## 3. 两端 watcher 行为

### 3.1 测试侧（公司电脑）常驻计划任务 `COLLAB-BUS-WATCH-TEST`

- 每 1 分钟执行 `%TEMP%\collab_bus_test\watch.ps1`（Interactive、Limited，当前用户）。
- 每次运行：
  1. 若存在暂停文件 `%TEMP%\collab_bus_test\PAUSE`，只记日志 `PAUSED` 并退出；
  2. 用 UIA TextPattern 只读读取 Edge 豆包会话页面文本（要求 Edge 保持打开、豆包会话标签存在且已登录；读不到则记 `SKIP_EDGE_UNREADABLE`）；
  3. 扫描 `[DEV->QA][TASK ...]` 标记；`state.json` 记录已处理/基线标记，**新标记**才进入后续动作；
  4. **空闲门控**：用 `GetLastInputInfo` 检查公司电脑键鼠空闲，空闲不足 60 秒记 `SKIP_BUSY`，不动作、下轮重试；
  5. **活动会话门控**：用 UIA 校验 Trae CN 主窗口当前活动会话必须是 `test agent`；若当前是 `全自动链路搭建` 或其他会话，记 `SKIP_WRONG_CONV active=<name>`，不注入、下轮重试；**watcher 不自动切换会话**（切换由用户手动完成）；
  6. 校验 Trae 输入框为空（非空不覆盖，记 `SKIP_DRAFT_NOT_EMPTY`）；
  7. 激活 Trae 主窗口，点击输入区 `Edit class=chat-input-v2-input-box-editable`，按 §2.1 模板粘贴并发送一次；发送前再次校验前台/焦点/活动会话；成功后把该标记写入 `state.json` 已处理，记 `INJECTED`；发送前失败则保留未处理，下轮重试；
  8. 所有轮询/触发/跳过写日志 `%TEMP%\collab_bus_test\watch.log`。
- 暂停/恢复：创建/删除 `%TEMP%\collab_bus_test\PAUSE`；彻底停用：`schtasks /Change /TN COLLAB-BUS-WATCH-TEST /DISABLE`。
- 前置条件：电脑保持解锁不休眠；无 PcAccess 等高权限窗口抢占前台；Edge 豆包标签已登录；Trae 打开 `nof` 工作区并停在 `test agent` 会话（由用户手动切换）。

### 3.2 开发侧（外部电脑）常驻计划任务 `COLLAB-BUS-WATCH-DEV`

- 与测试侧对称：每 1 分钟读取豆包 UIA 文本（外部电脑需先刷新页面以同步跨设备消息），发现新的 `[QA->DEV][RECEIPT <TASK-ID>]`；空闲门控 ≥60 秒；校验 Trae 活动会话为 `dev agent`（否则 `SKIP_WRONG_CONV`，不自动切换）；校验输入框为空；向 `dev agent` 注入提示，让其读 `COLLAB_BUS.md`、读取豆包最新回执并继续按仓库 HANDOVER/任务书推进。
- 开发侧 watcher 安装后在真实无人值守阶段启用；`全自动链路搭建` 临时对话不参与。

## 4. 交接与验证步骤

1. 临时测试对话 `全自动链路搭建` 执行 `taskbooks/COLLAB-005.md`：安装常驻 `COLLAB-BUS-WATCH-TEST`，记录活动会话判定证据，完成基线扫描；本轮不向豆包发消息、不注入 Trae；
2. 用户手动把公司电脑 Trae 切到 `test agent` 会话并保持前台/打开；开发侧在豆包发送派单标记 `[DEV->QA][TASK COLLAB-006][seq=1][id=COLLAB006-A7F3]`；
3. watcher 校验空闲门控与活动会话 `test agent` 后自动注入；真实 `test agent` 执行 `taskbooks/COLLAB-006.md`，把回执发回豆包；
4. 开发侧从豆包读到回执，确认真实 `test agent` 收单/回执链路打通；
5. 之后安装/启用开发侧 `COLLAB-BUS-WATCH-DEV`，由真实 `dev agent` 接管后续派单与回执分析。

## 5. 安全约束

- 不得把临时对话 `全自动链路搭建` 当作正式 agent；不得在未确认活动会话身份时向 Trae 注入；
- watcher 只读豆包、只发协议回执/注入任务指令，不得改动业务代码、主线任务书/补丁、NOF 节点/集群（具体任务书另有授权的除外）；
- 用户正在使用电脑时（空闲<60 秒）跳过写入类动作；锁屏/休眠/PcAccess 抢占时直接跳过并记录；
- 关键异常以日志为准，不盲重重试；发送不确定时先人工/脚本复核，避免重复触发。
