# COLLAB-005 安装常驻豆包总线 watcher（目标会话 `test agent`）

日期：2026-12-16  
性质：**协作通道任务，不占用 NOF 编号；不改业务代码、不触碰任何 NOF 节点/集群**  
执行对话：公司电脑 Trae `nof` 工作区的临时搭建对话 `全自动链路搭建`（不是 `test agent`）  
任务书路径：`taskbooks/COLLAB-005.md`，先读仓库根目录 `COLLAB_BUS.md`

---

## 1. 目标与边界

- 在公司电脑安装**常驻** Windows 计划任务 `COLLAB-BUS-WATCH-TEST`（本任务后不删除），用于持续监听豆包派单并自动注入真实 `test agent` 对话；
- **不自动切换 Trae 会话**：用户会手动把 Trae 切到 `test agent`；watcher 必须校验当前活动会话身份，不是 `test agent` 就跳过；
- 用户已授权常驻计划任务、空闲门控（≥60 秒）与暂停开关；本任务不得向豆包发送任何消息、不得向 Trae 注入任何输入；
- 不改业务代码、主线任务书/补丁；不触碰 node2/3/4 和任何 NOF 进程/集群；不关闭/重启 Edge 或 Trae。

---

## 2. 步骤

### 2.1 只读探测 Trae 会话结构（不切换会话）

当前活动会话应为临时对话 `全自动链路搭建`。用 PowerShell + UIAutomation 只读检查 Trae CN 主窗口（之前 pid=48168/hwnd=8791208，以当前为准）：

1. 定位左侧项目 `nof` 下的会话列表项：确认能否通过 UIA 读到名称 `test agent` 与 `全自动链路搭建`；
2. 找出可靠的“当前活动会话名称”判据（例如选中项的 SelectionItemPattern.IsSelected、aria-current/selected 属性、或对话头部标题元素），记录判据元素/属性/实测值；
3. 当前实测应能判定 `active=全自动链路搭建`、`active==test agent => False`；
4. **不要点击会话项、不要切换会话、不要输入任何文字**；若找不到可靠判据，停止并回执说明，不得猜测式注入。

### 2.2 创建常驻 watcher（目录 `%TEMP%\collab_bus_test\`）

创建 `watch.ps1`、状态文件 `state.json`、日志 `watch.log`，行为严格按 `COLLAB_BUS.md` §3.1：

- 暂停文件 `%TEMP%\collab_bus_test\PAUSE` 存在时只记 `PAUSED` 退出；
- UIA TextPattern 只读读取 Edge 豆包会话 `https://www.doubao.com/chat/38460516794132226` 页面文本（保持 Edge 打开已登录；不切标签/不置前/不修改页面；读不到记 `SKIP_EDGE_UNREADABLE`）；
- 首次运行做基线：把所有已存在的 `[DEV->QA][TASK ...][seq=...][id=...]` 标记写入 `state.json` 已处理集合，不触发；以后只处理**新出现**的标记，按 `id`（或 `TASK-ID+seq`）去重；忽略历史 `SELFTEST/WAKE` 标记与 `[QA->DEV]` 标记以及豆包 AI 回复引用；
- 对新标记动作前依次校验：
  1. 空闲门控：`GetLastInputInfo` 键鼠空闲 ≥60 秒，否则记 `SKIP_BUSY` 并保留未处理（下轮重试）；
  2. 活动会话：按 §2.1 判据必须为 `test agent`，否则记 `SKIP_WRONG_CONV active=<name>` 并保留未处理（下轮重试）；
  3. Trae 输入框 `Edit class=chat-input-v2-input-box-editable` 文本为空，否则记 `SKIP_DRAFT_NOT_EMPTY`；
- 校验全部通过后执行注入：激活 Trae 主窗口，点击输入框，写入 `COLLAB_BUS.md` §2.1 规定的模板（替换 `<TASK-ID>`、`<seq>`），验证输入区文本一致，按 Enter/发送一次；发送前再次确认前台/焦点/活动会话仍为 `test agent`；发送后验证输入区已清空或消息已发出；成功记 `INJECTED` 并将标记置为已处理；若发送前失败则保留未处理，若 Enter 已按下则标记已处理防重复；
- 所有轮询与动作写入 `watch.log`（时间戳、markers 命中数、active 会话名、action/result/error）。

注册计划任务 `COLLAB-BUS-WATCH-TEST`：`Register-ScheduledTask`（Interactive、Limited、当前用户、每 1 分钟重复），执行 `powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "%TEMP%\collab_bus_test\watch.ps1"`；记录 `schtasks /query /tn COLLAB-BUS-WATCH-TEST /fo LIST /v` 关键字段。

### 2.3 安装自检（不得注入、不得向豆包发消息）

1. 先确保 `state.json` 基线已建立（当前豆包页面已有的旧 TASK 标记全部标为已处理，避免误触发历史标记）；
2. 手动运行一次 watcher（或 `-DryRun`）并确认日志显示：`active=全自动链路搭建`、`target=test agent`、`match=False`，不产生任何注入；计划任务已注册且 NextRunTime 正常；
3. 清理探测用临时文件和 workspace 临时脚本；保留 `%TEMP%\collab_bus_test\` 常驻目录和计划任务；
4. 不向豆包发送任何消息。

---

## 3. 本轮回执格式（直接在 Trae 对话输出，不发送到豆包）

```
[COLLAB-005] 常驻 watcher 安装回执
1) 会话判据：如何判定活动会话；当前实测 active 值；test agent/全自动链路搭建 列表项是否可识别
2) watcher/任务：脚本与状态目录；COLLAB-BUS-WATCH-TEST 注册结果（NextRunTime/LastTaskResult）
3) 基线扫描：已有 TASK 标记数量/ID 列表（全部标记已处理，未触发）
4) 自检结果：空转日志摘要（SKIP_WRONG_CONV/SKIP_BUSY 等）；确认无注入、无豆包消息
5) 待用户操作：请手动切换到 `test agent` 会话并保持打开；等待开发侧派发 `[DEV->QA][TASK COLLAB-006][seq=1][id=COLLAB006-A7F3]`
[END]
```

## 4. 验收判据

- 常驻任务 `COLLAB-BUS-WATCH-TEST` 已注册且每 1 分钟触发；日志有轮询记录；
- 活动会话判据在当前 `全自动链路搭建` 环境下实测为 False，watcher 空转不注入；
- 已有旧 TASK 标记全部基线化，无注入历史任务；本轮无豆包消息发送、无业务代码/NOF 改动。
