# COLLAB-004 端到端自动唤醒闭环测试（豆包新派单 → 计划任务 → 注入 Trae → 回执回豆包）

日期：2026-12-16  
性质：**协作通道任务，不占用 NOF 编号；不改业务代码、不触碰任何 NOF 节点/集群**  
前置：用户已退出 PcAccess；已授权创建临时计划任务 `COLLAB-004-WAKE-TEST` 并允许测试 agent 用 UIA 向 Trae 输入区注入一条自检指令；消息总线继续使用当前豆包会话 `https://www.doubao.com/chat/38460516794132226`。  
任务书路径：`taskbooks/COLLAB-004.md`

---

## 1. 背景与目标

- `COLLAB-003` 已确认：双向豆包通道打通；Windows 临时计划任务（Interactive、Limited、每 1 分钟）可读取豆包 UIA 文本；Trae CN 主窗口输入区 `Edit class=chat-input-v2-input-box-editable` 与发送按钮 `Button class=chat-input-v2-send-button` 可定位。
- 本任务验证**闭环最后一段**：临时计划任务在豆包检测到开发 agent 发出的专属唤醒标记后，自动用 UIA 把自检指令注入 Trae 会话并发送；被唤醒的测试 agent 按 §3 执行并**把回执发回豆包**；全程不再需要用户手工复制指令或回执（用户仅需把本任务书派发一次）。
- 开发 agent 已在/将在本任务书推送后，向豆包会话发送一条唯一唤醒标记（精确一行）：
```
[DEV->QA][WAKE COLLAB-004][nonce=COLLAB004-A7F3][seq=1]
```
该标记可能在 watcher 注册前就已存在于会话中，属正常情况；watcher 用“连续两次轮询都命中”的规则触发一次即可。

---

## 2. 安全边界

- 只操作公司本机已登录的豆包会话（上述 URL）和 Trae CN 主窗口；
- **不改**业务代码、`HANDOVER.md`、`taskbooks/NOF-*.md`、补丁；不做 git 提交或推送；
- **不触碰** node2/node3/node4，不启停任何 NOF 进程/etcd/master/target；
- 不关闭/重启 Edge 或 Trae；不触碰其他用户窗口；
- 只允许新建临时计划任务 `COLLAB-004-WAKE-TEST` 和临时目录 `%TEMP%\collab004_tmp`；**测试完成后必须删除任务、临时脚本与日志，并复核清理**；
- watcher 只允许向 Trae 输入区注入**本节规定的那一条**自检指令（见 §2.2），且必须一次触发（sentinel 防重复）；不注入其他任何输入；
- 机器必须保持解锁、无高权限远程窗口（如 PcAccess）抢占前台；若注入/发送时前台校验失败，立即停止并记录，不反复重试、不绕过。

---

## 3. 步骤

### 3.1 注册临时 watcher（本轮设置完成后立即结束本轮）

创建 `%TEMP%\collab004_tmp\watch.ps1`，用 PowerShell + .NET UIAutomationClient 实现：

1. 查找 Edge 豆包窗口（地址栏 URL 为目标会话），用 UIA TextPattern 读取页面文本；
2. 精确统计唤醒标记行 `[DEV->QA][WAKE COLLAB-004][nonce=COLLAB004-A7F3][seq=1]` 出现次数；
3. 状态文件记录：若本轮命中次数 > 0 且**上一轮也命中 > 0**，且 sentinel `triggered.flag` 不存在，则触发一次：
   - 记录时间戳；
   - 激活 **Trae CN 主窗口**，定位输入区 `Edit class=chat-input-v2-input-box-editable` 与发送控件 `Button class=chat-input-v2-send-button`；确认输入区文本为空（非空则放弃并在日志记录，不覆盖用户草稿）；
   - 将下面这条原文写入输入区并发送（方式参考 COLLAB-003 已验证的 UIA/剪贴板/Ctrl+V/Enter 或点击发送按钮；发送前确认 Trae 是前台目标）：
```
[DEV->QA][TASK COLLAB-004-TRIGGER][seq=1]
你已被计划任务自动唤醒。请执行 taskbooks/COLLAB-004.md §3：在 Trae 窗口输出回执，并用 PowerShell+UIA 把同一份回执原文发送到豆包会话 https://www.doubao.com/chat/38460516794132226（只发这一条回执，首行 [QA->DEV][RECEIPT COLLAB-004]，末行 [END]）。完成后删除计划任务 COLLAB-004-WAKE-TEST 和临时目录 %TEMP%\collab004_tmp，并复核清理结果。不要改业务代码，不要碰 NOF 节点/集群。
```
   - 发送前先写入 `triggered.flag`（或发送后立即写）保证最多注入一次；验证输入区清空/发送成功并记录；
4. 其他任何情况只写日志，不注入、不修改豆包，不修改系统其他状态；
5. 日志至少记录：时间戳、marker 命中次数、上一轮状态、是否触发、发送结果、关键错误。

注册计划任务 `COLLAB-004-WAKE-TEST`（Interactive、Limited、每 1 分钟重复，参考 COLLAB-003 的 `Register-ScheduledTask` 方式），任务执行该 `watch.ps1`。记录 `schtasks /query /tn COLLAB-004-WAKE-TEST /fo LIST /v` 关键字段。

**重要**：注册并自检 watcher 后，本轮立即结束并输出简短“COLLAB-004 watcher 已注册，等待唤醒标记”说明（不需要向豆包发任何消息）。随后 watcher 会在下一分钟自动完成触发，请由被注入的新用户消息驱动 §3。

### 3.2 被自动唤醒后的动作（收到注入的 TASK 消息后执行）

收到形如 `[DEV->QA][TASK COLLAB-004-TRIGGER][seq=1]` 的用户消息即视为合法授权（本任务书已授权），不再等待人工确认：

1. 读取 watcher 日志与 sentinel，确认触发轮次、命中次数、注入记录；
2. 生成回执原文（首行 `[QA->DEV][RECEIPT COLLAB-004]`，末行 `[END]`）：

```
[QA->DEV][RECEIPT COLLAB-004]
1) 唤醒路径：计划任务自动注入 / 触发时间戳
2) watcher 记录：连续命中轮次、marker 命中次数、是否只触发 1 次
3) Trae 注入验证：输入区写入了什么、发送结果、时间戳
4) 豆包回执发送：已发送 1 条 / 失败；发送时间；message count 复核
5) 清理复核：任务 COLLAB-004-WAKE-TEST 不存在；%TEMP%\collab004_tmp 已删除
6) 结论：端到端自动唤醒闭环 通过/未通过 + 原因
[END]
```

3. 用已验证的 PowerShell+UIA 豆包写入流程（置前 Edge → 点击 tiptap ProseMirror → 剪贴板粘贴 → 确认输入文本 → 按 Enter 发送）把**上面这一条回执原文**发送到豆包会话；只发 1 条，发送后 UIA 复核精确计数，忽略豆包 AI 自动回复，不重复发送；
4. 删除任务 `COLLAB-004-WAKE-TEST` 和临时目录 `%TEMP%\collab004_tmp`，复核 `schtasks /query /tn COLLAB-004-WAKE-TEST` 返回不存在、目录不存在；恢复窗口/剪贴板原状；
5. 在 Trae 窗口也输出同一份回执。

若 §3.2 被触发的消息不是上述标记（例如其他任务），不要执行本任务书；只在 Trae 正常回执里说明。

---

## 4. 验收判据

- 测试 agent 在没有用户手动输入该任务的情况下，由计划任务注入的 `[DEV->QA][TASK COLLAB-004-TRIGGER][seq=1]` 唤醒并执行 §3.2；
- `COLLAB-004-WAKE-TEST` 连续两次轮询命中后只注入 1 次，无重复注入；
- 外部开发 agent 能在豆包会话中读到测试 agent 自动发送的 `[QA->DEV][RECEIPT COLLAB-004]`；
- 任务与临时目录已清理，无业务代码/NOF 节点/集群改动。
