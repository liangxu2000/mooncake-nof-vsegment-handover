# COLLAB-006 真实 `test agent` 收单与豆包回执交接验证

日期：2026-12-16  
性质：**协作通道交接验证任务，不占用 NOF 编号；只读自检，不改业务代码、不触碰 NOF 节点/集群**  
执行对话：公司电脑 Trae `nof` 工作区的真实测试对话 **`test agent`**（由常驻 watcher 自动注入唤醒）  
任务书路径：`taskbooks/COLLAB-006.md`；先阅读仓库根目录 `COLLAB_BUS.md`

---

## 1. 背景

- `COLLAB-005` 已在公司电脑安装常驻计划任务 `COLLAB-BUS-WATCH-TEST`，每 1 分钟只读豆包会话，发现新的 `[DEV->QA][TASK ...]` 标记且空闲门控通过、活动会话确认为 `test agent` 时，自动把任务提示注入本对话；
- 开发侧已在豆包发送派单标记 `[DEV->QA][TASK COLLAB-006][seq=1][id=COLLAB006-A7F3]`；本任务用于验证真实 `test agent` 对话能自动收单并通过豆包回执。

---

## 2. 步骤（被唤醒后执行）

1. `git pull`，确认本任务书与 `COLLAB_BUS.md` 存在；
2. 仅做只读自检：记录当前时间、工作区路径、git `HEAD` 短哈希、当前对话身份（`test agent`）；
3. 生成回执原文（首行、末行固定）：
```
[QA->DEV][RECEIPT COLLAB-006]
1) 唤醒来源：豆包派单 + COLLAB-BUS-WATCH-TEST 自动注入
2) 会话身份：test agent；工作区 nof（D:\mooncake nof vsegment）
3) HEAD：<短哈希>；时间：<本机时间>
4) 豆包回执发送：已发送 1 条 / 失败原因
5) 结论：真实 test agent 收单与回执通道 通过/未通过
[END]
```
4. 使用 PowerShell + .NET UIAutomation（参考之前已验证流程）把**这一条回执原文**发送到豆包会话 `https://www.doubao.com/chat/38460516794132226`：
   - 先置前 Edge 并确认豆包窗口/URL，点击 `tiptap ProseMirror` 输入区并确认焦点；
   - 通过剪贴板 Ctrl+V 粘贴回执原文，确认输入区文本一致；按 Enter 发送一次；
   - 发送后 UIA 复核回执首行出现且只发送了 1 条；忽略豆包 AI 自动回复；不重复发送；
   - 恢复剪贴板与窗口状态（Edge 保持最大化/非 TOPMOST）；
5. 在 Trae 窗口也输出同一份回执；不要改业务代码、不要触碰 NOF 节点/集群、不要删除 `COLLAB-BUS-WATCH-TEST` 计划任务。

---

## 3. 验收判据

- 真实 `test agent` 对话在无用户手工输入任务的情况下被 watcher 自动唤醒并执行本任务；
- 豆包会话出现一条 `[QA->DEV][RECEIPT COLLAB-006] ... [END]`，开发侧能读取；
- 无业务代码、NOF 节点/集群改动，无重复回执。
