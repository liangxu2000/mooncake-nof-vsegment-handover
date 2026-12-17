# COLLAB_BUS 豆包消息总线协议与交接说明

> 本文件是真实开发 agent（`dev agent`）与真实测试 agent（`test agent`）之间通过豆包网页会话异步协作的正式协议。真实 agent 通过 `git pull` 读取本文件；临时搭建对话（两端的 `全自动链路搭建`）在本文件生效后退出正式链路。

## 1. 角色与工作区

- 工作区：Trae 项目显示名 `nof`；两端仓库根目录不同：
  - 开发侧（外部电脑）：`D:\mooncake nof vsegment`
  - 测试侧（公司电脑）：`C:\Users\l00955908\Desktop\mooncake nof vsegment - 副本 - 副本`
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

**开发侧 dev agent 发送派单的唯一自动方式**：把要发送的消息（含上面独立一行标记）写入 UTF-8 文本文件 `<file>`，然后在外部电脑运行：

```
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%TEMP%\collab_bus_dev\send_doubao.ps1" -MessageFile "<file>"
```

脚本已 DPI 感知（外部屏幕 3840x2160 @150%），会激活 Edge 豆包会话标签、UIA 定位 `tiptap ProseMirror`、剪贴板粘贴并校验草稿、Enter 发送一次并回读页面标记计数；成功输出 `RESULT=OK`。仅巡检不发送可加 `-CheckOnly`。派单不能只写在 Trae 回复里让用户转发。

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

**中文编码规范（硬要求，COLLAB-006 曾因脚本编码导致回执中文乱码）**：

- 所有含中文的 PowerShell 脚本文件必须保存为 **UTF-8 with BOM**（`[System.Text.UTF8Encoding]::new($true)`），禁止用 Windows PowerShell 默认 ANSI/GBK 或 `Out-File` 无编码写中文脚本；
- 回执正文不要拼在命令行参数、here-string 或 `-Command` 字符串里；应写入独立的 UTF-8 文本文件（建议 UTF-8 with BOM 或纯 UTF-8），脚本内用 `Get-Content -LiteralPath <file> -Raw -Encoding UTF8` 读入；
- 剪贴板使用 Unicode 字符串：`Set-Clipboard -Value $text`（或 `[System.Windows.Forms.Clipboard]::SetText($text)`），粘贴前后用 UIA 读回输入区校验中文内容一致；不要经 `cmd`/`echo`/管道重定向传递中文；
- 发回执前先确认草稿内容与回执原文一致（尤其首行标记与中文正文），再按 Enter；若发现乱码则清空草稿、修正编码后重发，且先确认未发送成功。

### 2.3 其他标记

- 历史测试消息 `[DEV->QA][SELFTEST...]`、`[QA->DEV][SELFTEST-ACK...]`、`[WAKE ...]` 等不属于正式派单，watcher 必须忽略。
- 测试侧 watcher 只匹配 `[DEV->QA][TASK ...]`；开发侧 watcher 只匹配 `[QA->DEV][RECEIPT ...]`。

## 3. 两端 watcher 行为

### 3.1 测试侧（公司电脑）常驻计划任务 `COLLAB-BUS-WATCH-TEST`

- 计划任务 `COLLAB-BUS-WATCH-TEST` 每 1 分钟触发 `%TEMP%\collab_bus_test\watch.ps1`（Interactive、Limited，当前用户）作为监督/拉起；COLLAB-009 起 watch.ps1 为**常驻单实例循环**（mutex + 计划任务 `IgnoreNew`/`ExecutionTimeLimit=0`），每轮轮询后随机休眠 **60~90 秒**再刷新豆包。
- **轮询开关**：底层为文件 `%TEMP%\collab_bus_test\PAUSE`（存在=暂停轮询，不刷新 Edge/不注入/只记 `PAUSED`；不存在=开启）；公司电脑桌面提供 `测试轮询开关.cmd`，双击一次即切换暂停/开启（调用 `toggle_poll.ps1` 并写 `TOGGLE_POLL` 日志）。
- **夜间自动静默已撤销（2026-12-17 用户要求，COLLAB-011）**：用户改为要求轮询一直保持开启、不要自动关闭；测试侧已移除 COLLAB-010 的 21:00 `AUTO_PAUSE` 块并保持常开（备份 `watch.ps1.bak_before_user_alwayson`），`COLLAB_BUS_TEST_NOW_HOUR=21` 自检不再产生 AUTO_PAUSE/PAUSE。是否暂停仅由手动双击 `测试轮询开关.cmd` 控制。
- **执行任务中跳过轮询（2026-12-17 用户要求，COLLAB-012）**：测试侧 watcher 新增 `Test-TraeBusy`（UIA 检查选中 task-item 是否含“进行中”）；若活动会话为 `test agent` 且 busy=true，记 `SKIP_AGENT_BUSY` 并直接返回（不刷新/不读 Edge、不注入）；空闲后自动恢复 60~90 秒轮询（备份 `watch.ps1.bak_before_collab012`）。
- **轮询前先刷新豆包（2026-12-17，COLLAB-013）**：测试侧 watcher 读取标记前先执行 `Invoke-EdgeRefresh`（置前 Edge → Ctrl+F5 → 恢复原前台）与 `Wait-DoubaoReady`（轮询等待加载，最长 12s），并记 `EDGE_REFRESH` 日志；`-ForcePoll` 仅自检用；备份 `watch.ps1.bak_before_collab013`。
- 每次运行：
  1. 若存在暂停文件 `%TEMP%\collab_bus_test\PAUSE`，只记日志 `PAUSED` 并退出；
  2. 用 UIA TextPattern 只读读取 Edge 豆包会话页面文本（要求 Edge 保持打开、豆包会话标签存在且已登录；读不到则记 `SKIP_EDGE_UNREADABLE`）；
  3. 扫描 `[DEV->QA][TASK ...]` 标记；`state.json` 记录已处理/基线标记，**新标记**才进入后续动作；
  4. **无空闲门控**（2026-12-16 用户明确要求移除键鼠空闲 ≥60 秒门控，`GetLastInputInfo` 检查与 `SKIP_BUSY` 分支必须删除，不得残留 0 秒占位逻辑）；仅保留暂停文件作为人工接管开关；
  5. **活动会话门控**：用 UIA 校验 Trae CN 主窗口当前活动会话必须是 `test agent`；若当前是 `全自动链路搭建` 或其他会话，记 `SKIP_WRONG_CONV active=<name>`，不注入、下轮重试；**watcher 不自动切换会话**（切换由用户手动完成）；
  6. 校验 Trae 输入框为空（非空不覆盖，记 `SKIP_DRAFT_NOT_EMPTY`）；
  7. 激活 Trae 主窗口，点击输入区 `Edit class=chat-input-v2-input-box-editable`，按 §2.1 模板粘贴并发送一次；发送前再次校验前台/焦点/活动会话；成功后把该标记写入 `state.json` 已处理，记 `INJECTED`；发送前失败则保留未处理，下轮重试；
  8. 所有轮询/触发/跳过写日志 `%TEMP%\collab_bus_test\watch.log`。
- watcher 脚本自身含中文，必须保存为 UTF-8 with BOM；修改后先做 `-DryRun`/手动运行自检，确认日志中文与注入模板无乱码。
- 暂停/恢复：创建/删除 `%TEMP%\collab_bus_test\PAUSE`；彻底停用：`schtasks /Change /TN COLLAB-BUS-WATCH-TEST /DISABLE`。
- 前置条件：电脑保持解锁不休眠；无 PcAccess 等高权限窗口抢占前台；Edge 豆包标签已登录；Trae 打开 `nof` 工作区并停在 `test agent` 会话（由用户手动切换）。

### 3.2 开发侧（外部电脑）常驻计划任务 `COLLAB-BUS-WATCH-DEV`

- 脚本目录 `%TEMP%\collab_bus_dev\`（`watch.ps1`/`state.json`/`watch.log`），计划任务 `COLLAB-BUS-WATCH-DEV` 每 1 分钟触发作为监督/拉起，Interactive、Limited、当前用户；`watch.ps1` 保存为 **UTF-8 with BOM**。
- 与测试侧对称：`watch.ps1` 为**常驻单实例循环**（mutex `Local\COLLAB_BUS_WATCH_DEV`、计划任务 `MultipleInstances=IgnoreNew`、`ExecutionTimeLimit=0`），每轮轮询后固定休眠 **60 秒**再刷新豆包（2026-12-17 用户要求由 60~90 随机改为固定 60s，备份 `watch.ps1.bak_before_fixed60`）；日志每条带 `[PID]` 时间戳；支持 `-Once` 单轮自检。
- **轮询开关**：底层 `%TEMP%\collab_bus_dev\PAUSE`（存在=暂停轮询，只记 `PAUSED`，不激活/不刷新 Edge、不注入；不存在=开启）；外部电脑桌面 `开发轮询开关.cmd` 双击切换（调用 `%TEMP%\collab_bus_dev\toggle_poll.ps1` 并写 `TOGGLE_POLL` 日志）。
- **夜间自动静默已撤销（2026-12-17 用户要求，与测试侧对齐）**：用户改为要求轮询一直保持开启、不要自动关闭；开发侧已移除 21:00 `AUTO_PAUSE` 块并重启 watcher，恢复常开。是否暂停仅由手动双击 `开发轮询开关.cmd`（PAUSE 文件）控制。
- **任务执行中跳过轮询（2026-12-17 用户要求，COLLAB-013，与测试侧 COLLAB-012 对齐）**：`watch.ps1` 新增 `Test-TraeBusy`；每轮在 `PAUSE` 检查之后、读取 Edge 之前先取 Trae 窗口/活动会话，若当前会话为 `dev agent` 且检测到有真实工具命令正在执行（`ModularData\ai-agent\command-execution\*\execution.json` 的 `status=running` 且 pid 存活、进程启动时间与 `createdAtMs` 匹配），记 `SKIP_AGENT_BUSY` 并直接返回（不刷新/不读取 Edge、不注入、不抢前台）；会话空闲后自动恢复轮询（开发侧固定 60 秒）。**2026-12-17 修正**：移除 `database.db`/`database.db-wal` mtime 判据（会被后台 UI 状态写入触发，导致空闲时误判 busy、整个 60s 周期不刷新），仅保留真实命令执行判据（备份 `watch.ps1.bak_before_busyfix`、`watch.ps1.bak_before_collab013`）。
- 发现新的 `[QA->DEV][RECEIPT <TASK-ID>]`（按独立行的精确标记解析，`state.json` 按 TASK-ID 去重，忽略历史/AI 回复引用）；**无空闲门控**；不自动切换会话。
- **活动会话判据**：外部电脑 Trae CN 3.4.27 的 Electron UIA 内容树未暴露（仅原生窗口壳），改用主窗口标题（`GetWindowText`，即当前活动会话名）判定：标题去除首尾空白后必须以 `dev agent` 开头，否则记 `SKIP_WRONG_CONV active=[<title>]` 并保留未处理、下轮重试；`全自动链路搭建` 不匹配。
- **输入框校验与注入**：最大化并置前 Trae，点击聊天输入区（窗口矩形比例约 x=0.62w, y=0.80h）；用剪贴板哨兵 + Ctrl+A/Ctrl+C 探测草稿，非空记 `SKIP_DRAFT_NOT_EMPTY`；置入提示文本后 Ctrl+V，再 Ctrl+A/Ctrl+C 读回比对确认一致，校验前台/标题仍为 `dev agent` 后 Enter 一次；发送后探测输入区已清空。注入文本：
```
[QA->DEV][RECEIPT <TASK-ID>] 新回执已由豆包总线自动注入。
请先 git pull，阅读 COLLAB_BUS.md 与 taskbooks/<TASK-ID>.md（若存在）及仓库 HANDOVER/任务书，按 COLLAB_BUS.md 的协议处理最新回执（首行 [QA->DEV][RECEIPT <TASK-ID>]）并继续推进后续任务。
后续派单给 test agent 必须通过 PowerShell 运行 %TEMP%\collab_bus_dev\send_doubao.ps1 -MessageFile <UTF-8文本文件>，把独立一行 [DEV->QA][TASK <TASK-ID>][seq=<n>][id=<id>] 发到豆包会话；不要只在回复里给用户文本。
```
- **外部电脑豆包页面刷新**：跨设备新消息需刷新页面才可见；普通 F5/点击刷新可能白屏，读取前将 Edge 置前（`Ensure-DoubaoPage` 尽力切到含“豆包”的标签）执行 **Ctrl+F5 硬刷新并等待约 9 秒**（不足重试），再用 UIA TextPattern 读文档文本；读不到记 `SKIP_EDGE_UNREADABLE` 并下轮重试；轮询结束恢复**用户原本正在看的窗口**（原前台窗口，不再强制切回 Trae；仅当原前台未知时回退 Trae）与 Edge 原最小化状态。`send_doubao.ps1` 发送后同样优先切回用户原前台窗口（备份 `send_doubao.ps1.bak_before_restorefix`、`watch.ps1.bak_before_focusfix`）。
- 基线：首次运行记录已有回执 TASK-ID（含 `COLLAB-006`/`COLLAB-007`）为已处理，不触发注入；开发侧 watcher 安装后在真实无人值守阶段启用；`全自动链路搭建` 临时对话不参与。

## 4. 交接与验证步骤

1. 临时测试对话 `全自动链路搭建` 执行 `taskbooks/COLLAB-005.md`：安装常驻 `COLLAB-BUS-WATCH-TEST`，记录活动会话判定证据，完成基线扫描；本轮不向豆包发消息、不注入 Trae；
2. 用户手动把公司电脑 Trae 切到 `test agent` 会话并保持前台/打开；开发侧在豆包发送派单标记 `[DEV->QA][TASK COLLAB-006][seq=1][id=COLLAB006-A7F3]`；
3. watcher 校验空闲门控与活动会话 `test agent` 后自动注入；真实 `test agent` 执行 `taskbooks/COLLAB-006.md`，把回执发回豆包；
4. 开发侧从豆包读到回执，确认真实 `test agent` 收单/回执链路打通（COLLAB-006 已通过，但中文乱码）；
5. 真实 `test agent` 执行 `taskbooks/COLLAB-007.md`：移除测试侧 watcher 空闲门控、修正回执中文编码，并以干净编码回执验证；
6. 之后安装/启用开发侧 `COLLAB-BUS-WATCH-DEV`（无空闲门控、读取前 Ctrl+F5 硬刷新），由真实 `dev agent` 接管后续派单与回执分析。

## 5. 安全约束

- 不得把临时对话 `全自动链路搭建` 当作正式 agent；不得在未确认活动会话身份时向 Trae 注入；
- watcher 只读豆包、只发协议回执/注入任务指令，不得改动业务代码、主线任务书/补丁、NOF 节点/集群（具体任务书另有授权的除外）；
- 无键鼠空闲门控（用户已授权偶发抢前台几秒）；锁屏/休眠/PcAccess 抢占时写入会失败，watcher 直接跳过并记录，下轮重试；无人值守需两端保持解锁不休眠；
- 关键异常以日志为准，不盲重重试；发送不确定时先人工/脚本复核，避免重复触发。
