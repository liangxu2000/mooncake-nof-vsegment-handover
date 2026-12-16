# COLLAB-003 豆包反向 ACK 复测 + 临时计划任务轮询可行性测试

日期：2026-12-16  
性质：**协作通道任务，不占用 NOF 编号；不改业务代码、不触碰任何 NOF 节点/集群**  
前置：用户已退出/关闭 PcAccess（Jumper 远程接入）释放公司电脑前台与输入捕获；用户已**授权**创建临时 Windows 计划任务做轮询测试，测试后必须删除清理。  
任务书路径：`taskbooks/COLLAB-003.md`

---

## 1. 安全边界

- 只操作公司本机已登录的豆包会话 `https://www.doubao.com/chat/38460516794132226`；
- 最多只允许向豆包会话发送 **1 条** ACK 消息（`[QA->DEV][SELFTEST-ACK][COLLAB-001] 测试 agent 豆包回执通道自检`），严禁重复或追加其他消息；
- **不改**业务代码、`HANDOVER.md`、`taskbooks/NOF-*.md`、补丁；不做 git 提交或推送；
- **不触碰** node2/node3/node4，不启停任何 NOF 进程/etcd/master/target；
- 不关闭/重启 Edge 或 Trae；不关闭用户其他窗口；
- 只有 §2.3 允许新建一个临时计划任务（名称固定 `COLLAB-003-POLL-TEST`），其余系统任务只读；测试完成后必须删除任务与临时脚本，并清理/恢复窗口与剪贴板；
- 若前台仍被 PcAccess/其他高权限窗口占用、或锁屏，立即停止写入类操作并如实回执，不绕过。

---

## 2. 步骤

### 2.1 前台状态确认（只读）

- 检查当前前台窗口/进程、LockApp/LogonUI 状态；确认 PcAccess（pid 之前为 42468）是否已退出或不再占用前台；
- 确认 Edge 豆包窗口存在且地址栏 URL 为上述会话，最大化状态；
- 用 UIA TextPattern 复核：`[QA->DEV][SELFTEST-ACK][COLLAB-001]` 精确计数应为 0，且 11:47 的 `[DEV->QA][SELFTEST 2026-12-16]` 原文仍在。

### 2.2 反向 ACK 发送（核心，一次性原子流程）

目标：在单次快速序列内完成，避免中途被抢前台；**发送前必须验证前台窗口确实是 Edge**：

1. 将 Edge 恢复/激活到前台（必要时临时 `SetWindowPos(HWND_TOPMOST)`，结束必须撤销 TOPMOST 并保持最大化）；
2. 点击/聚焦输入区（`Group class=[tiptap ProseMirror]`），确认前台 HWND 为 Edge 且 FocusedElement 是该输入区（`ProseMirror-focused`）；
3. 写入并发送这一行原文（仅一次）：
   `[QA->DEV][SELFTEST-ACK][COLLAB-001] 测试 agent 豆包回执通道自检`
4. 任一步失败（前台不是 Edge、聚焦不在 ProseMirror、粘贴后输入区文本不符）→ 立即停止，不重试、不发送；如果已经粘贴但不确定是否发送，回执如实记录；
5. 发送后用 UIA TextPattern 核对：该 ACK 精确出现次数必须为 1；记录本机时间；
6. 恢复：撤销 TOPMOST、保持 Edge 最大化、恢复剪贴板原内容。

### 2.3 临时 Windows 计划任务轮询测试（用户已授权，测试后清理）

目的：验证“无人触发时，宿主 Windows 计划任务能否周期性读取豆包 UIA 文本”，为自动轮询做可行性判据；**本轮只做只读轮询，不向 Trae/豆包注入任何输入**。

1. 创建临时任务，名称固定 `COLLAB-003-POLL-TEST`：
   - 脚本仅用 PowerShell + UIAutomationClient，读取豆包会话页面文本，记录时间戳以及 `[DEV->QA]`、`[QA->DEV]` 标记的出现次数/最新命中摘要，追加到临时日志（例如 `%TEMP%\collab003_poll.log`）；
   - 触发：每 1 分钟一次，验证至少触发 2 次；使用当前用户交互会话（需要能访问桌面 UIA；具体 `schtasks` 或 `Register-ScheduledTask` 由你实现）；
   - 脚本不得发送/输入任何键鼠、不得修改豆包或 Trae、不得写仓库；
2. 等待并确认任务至少执行 2 次：逐次记录 `schtasks /query /tn COLLAB-003-POLL-TEST /fo LIST /v` 关键字段（上次运行时间/上次结果/下次运行时间）与日志时间戳；
3. 若任务因权限/会话隔离无法访问桌面 UIA，记录确切错误与 `LastTaskResult`，不绕过安全策略；
4. 测试后**立即清理**：删除任务 `COLLAB-003-POLL-TEST`、删除临时脚本与临时日志（或把日志关键内容写进回执后删除），复核 `schtasks /query /tn ...` 不存在。

### 2.4 Trae 主窗口 UIA 可触发性只读探测

只读，不注入输入：

- 枚举 Trae CN 主窗口（之前 pid 48168 / hwnd 8791208），确认 UIA 树能否访问其主界面与会话输入区；
- 记录输入区元素类型/类名/可聚焦性/是否有可识别的“发送”控件；
- 只输出定位结果与结论（可定位/不可定位），不要输出整棵 UIA 树，不要尝试发送任何消息。

---

## 3. 回执格式（在 Trae 窗口直接输出，简短、结论前置）

```
[QA->DEV][RECEIPT COLLAB-003]
1) 前台状态：PcAccess 是否已释放；当前前台窗口；Edge 是否可置前
2) ACK 发送结果：已发送 1 条 / 未发送；生效的写入发送方式；本机时间
3) 会话内复核：ACK 精确出现次数；11:47 SELFTEST 是否仍在
4) 窗口/剪贴板恢复：Edge 是否最大化且非 TOPMOST；剪贴板是否恢复；副作用
5) 计划任务轮询：是否创建/触发次数/时间戳/LastTaskResult/UIA 读取是否成功/清理复核
6) Trae UIA 探测：窗口与输入区是否可定位；有无发送控件（只读结论）
7) 结论：反向写入是否打通；定时轮询是否可行；无人值守还差什么
[END]
```

---

## 4. 验收判据

- 豆包会话中出现且仅出现 1 条 ACK 原文，开发 agent 能在外部电脑豆包会话中读到同一条；
- `COLLAB-003-POLL-TEST` 验证后已删除，临时脚本/日志已清理，回执给出清理复核结果；
- 未修改业务代码、主线任务书/补丁、NOF 节点与集群；Edge/剪贴板状态恢复原样。
