# COLLAB-007 移除测试侧 watcher 空闲门控并修复回执中文编码

日期：2026-12-16  
性质：**协作通道维护任务，不占用 NOF 编号；不改业务代码、不触碰任何 NOF 节点/集群**  
执行对话：公司电脑 Trae `nof` 工作区的真实测试对话 **`test agent`**（由常驻 watcher 自动注入唤醒）  
任务书路径：`taskbooks/COLLAB-007.md`；先阅读仓库根目录 `COLLAB_BUS.md`

---

## 1. 背景

- COLLAB-006 已验证真实 `test agent` 收单与豆包回执通道打通，但遗留两项缺陷：
  1. 用户明确要求**去掉 watcher 的键鼠空闲 ≥60 秒门控**（`GetLastInputInfo` / `SKIP_BUSY`），接受偶发抢前台几秒；
  2. 15:50:34 的回执中文出现乱码，需按 `COLLAB_BUS.md` §2.2 中文编码规范修复。
- 本任务同时修正 `COLLAB_BUS.md` §3.1/§3.2 协议说明与两端工作区路径。

---

## 2. 步骤（被唤醒后执行）

### 2.1 拉取与备份

1. `git pull`，阅读 `COLLAB_BUS.md`（重点 §2.2 中文编码规范、§3.1）与本任务书；
2. 备份现有脚本：复制 `%TEMP%\collab_bus_test\watch.ps1` 为 `%TEMP%\collab_bus_test\watch.ps1.bak-collab007`，备份 `state.json` 为 `state.json.bak-collab007`。

### 2.2 修改测试侧常驻 watcher

编辑 `%TEMP%\collab_bus_test\watch.ps1`：

1. **彻底移除空闲门控**：删除 `GetLastInputInfo` 调用、空闲秒数计算与 `SKIP_BUSY` / 空闲跳过分支，不得保留 0 秒占位或等价逻辑；
2. **保留原有安全机制**：`PAUSE` 文件、UIA 只读读取 Edge 豆包页面、`state.json` 去重与基线、活动会话必须为 `test agent`（否则 `SKIP_WRONG_CONV active=<name>` 下轮重试，不自动切换会话）、输入框为空保护（`SKIP_DRAFT_NOT_EMPTY`）、注入前再次校验前台/焦点/活动会话、注入模板与 `%TEMP%\collab_bus_test\watch.log` 日志；
3. **编码**：确保修改后的 `watch.ps1` 以 **UTF-8 with BOM** 保存（`[System.IO.File]::WriteAllText($path,$text,[System.Text.UTF8Encoding]::new($true))` 或等效方式），中文模板/日志不得乱码；
4. 语法/行为自检：
   - PowerShell 语法解析无错（`[System.Management.Automation.Language.Parser]::ParseFile(...)` 或手动运行）；
   - 手动运行一次 watcher，确认日志出现正常轮询记录、`active=test agent`、无 `SKIP_BUSY`、无异常报错；若当前已有新任务被处理则据实记录，不要人为造任务；
   - 确认 `COLLAB-BUS-WATCH-TEST` 计划任务仍为启用、NextRunTime 正常、LastTaskResult=0（`schtasks /query /tn COLLAB-BUS-WATCH-TEST /fo LIST /v`）。

### 2.3 修复回执发送中文编码

按 `COLLAB_BUS.md` §2.2 中文编码规范发送本轮回执：

1. 把回执原文写入独立 UTF-8 文本文件（如 `%TEMP%\collab_bus_test\receipt_collab007.txt`，UTF-8 with BOM）；
2. 发送脚本保存为 **UTF-8 with BOM**，脚本内用 `Get-Content -LiteralPath <file> -Raw -Encoding UTF8` 读取原文，**不得**把中文放进命令行参数/here-string/管道；
3. 用 `Set-Clipboard -Value $text`（Unicode 字符串）设置剪贴板，Ctrl+V 粘贴到豆包 `tiptap ProseMirror` 输入区，粘贴后用 UIA 读回输入区文本，逐项确认首行 `[QA->DEV][RECEIPT COLLAB-007]` 与中文正文与原文一致、无乱码，再按 Enter 发送一次；
4. 发送后 UIA 复核页面出现 `[QA->DEV][RECEIPT COLLAB-007]` 且中文正常、仅 1 条；忽略豆包 AI 自动回复引用；不盲目重试，发送不确定时先复核计数；
5. 恢复剪贴板与窗口状态（Edge 保持最大化、撤 TOPMOST）；不要删除 `%TEMP%\collab_bus_test\` 目录或 `COLLAB-BUS-WATCH-TEST` 计划任务。

### 2.4 回执内容（豆包与 Trae 对话各输出同一份）

```
[QA->DEV][RECEIPT COLLAB-007]
1) 空闲门控：已彻底移除 GetLastInputInfo/SKIP_BUSY（watch.ps1 无残留）
2) 编码修复：watch.ps1 与发送脚本已保存 UTF-8 BOM；回执经 UTF-8 文件+Unicode 剪贴板发送，粘贴后校验中文一致
3) 自检：<手动运行日志摘要：时间/active 值/无 SKIP_BUSY/无报错；计划任务状态 NextRunTime/LastTaskResult>
4) 回执发送：已发送 1 条；中文校验结果（正常/异常说明）
5) 结论：通过/未通过（含未完成项与原因）
[END]
```

---

## 3. 边界

- 不修改任何业务代码、主线任务书/补丁；不触碰任何 NOF 节点/集群；不关闭/重启 Edge 或 Trae；
- 只允许改动 `%TEMP%\collab_bus_test\` 下的 watcher 及其临时回执文件；
- 不主动向豆包发送除本轮回执外的任何消息。

## 4. 验收判据

- `watch.ps1` 中不再存在 `GetLastInputInfo`、空闲秒数门控或 `SKIP_BUSY`；
- watcher 仍保留 PAUSE、去重、`test agent` 活动会话门控、空输入保护，UTF-8 BOM 保存，手动运行日志正常且计划任务正常；
- 豆包会话出现且仅出现 1 条中文无乱码的 `[QA->DEV][RECEIPT COLLAB-007] ... [END]`，Trae 对话输出同一份回执；
- 无业务代码/NOF 改动。
