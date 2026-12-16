# COLLAB-010 测试侧 watcher 增加夜间自动静默（21:00 后一直暂停）

日期：2026-12-16  
性质：仅修改测试侧本地 watcher 脚本；不改业务代码、不碰任何节点/集群  
目标：与开发侧对齐——每天 21:00 起自动暂停豆包轮询并保持暂停（跨 00:00 不自动恢复），直到人工双击 `测试轮询开关.cmd` 或删除 PAUSE 才恢复

---

## 0. 优先顺序

- 如果你此刻正在执行 NOF-249：**先完成 NOF-249 并发送其回执**，再执行本任务；本任务不需要等待 NOF-249 结果。
- 本任务只改测试侧本机 `%TEMP%\collab_bus_test\watch.ps1`，不要修改仓库代码；完成后按 COLLAB_BUS.md 发送 `[QA->DEV][RECEIPT COLLAB-010]`。

## 1. 修改内容（测试侧 `%TEMP%\collab_bus_test\watch.ps1`）

1. 备份：`Copy-Item "$env:TEMP\collab_bus_test\watch.ps1" "$env:TEMP\collab_bus_test\watch.ps1.bak_before_collab010" -Force`；
2. 在脚本中新增辅助函数（与开发侧一致）：
```powershell
function Get-QuietNowHour {
  $override = $env:COLLAB_BUS_TEST_NOW_HOUR
  if ($override -match '^\d{1,2}$') { return [int]$override }
  return (Get-Date).Hour
}
```
3. 在主循环/`Main`（或等价入口）**紧接在 `if (Test-Path $PauseFile) { Log 'PAUSED'; return }` 之后、读取豆包/刷新 Edge 之前**插入：
```powershell
  if ((Get-QuietNowHour) -ge 21) {
    try { New-Item -ItemType File -Path $PauseFile -Force | Out-Null } catch {}
    Log 'AUTO_PAUSE reason=after_21 (PAUSE created; manual toggle required to resume)'
    return
  }
```
   - 若脚本用 `-Once` 单轮模式也复用同一入口，确保 `-Once` 同样触发静默判断；
   - 语义要求：21:00 起自动创建 `%TEMP%\collab_bus_test\PAUSE` 并立即返回，**不刷新 Edge、不扫描、不注入**；因 PAUSE 文件保留，跨 00:00 也不会自动恢复；次日人工双击 `测试轮询开关.cmd`（或删除 PAUSE）后，若当前小时 < 21 则恢复轮询；21:00 后即使手动删除 PAUSE，下一轮也会重新自动暂停；
   - 若 `$PauseFile` 变量名不同，用脚本中实际的 PAUSE 路径变量，不要新建另一个开关文件；
   - 不要改动本任务之外的门控/注入逻辑。
4. 保存为 **UTF-8 with BOM**，用 PowerShell 解析器校验语法 0 错误（贴出结果）。

## 2. 重启测试侧 watcher（使新脚本生效）

- watcher 是常驻循环，改文件后必须重启进程：用 `Get-CimInstance Win32_Process` 找到 `Name` 为 powershell 且 `CommandLine` 同时含 `collab_bus_test` 与 `watch.ps1` 的进程（**不要匹配/停止当前 Trae 自身或本命令 shell**），停止旧 watcher；计划任务 `COLLAB-BUS-WATCH-TEST` 会在 1 分钟内自动拉起（也可手动 `Start-ScheduledTask -TaskName COLLAB-BUS-WATCH-TEST`）；
- 确认只剩 **1 个**常驻 watcher 进程、PAUSE 文件不存在、watch.log 在 2 分钟内出现正常 `POLL ...` 行（当前时间早于 21:00）。

## 3. 自检（使用测试钩子，不改系统时间）

1. 记录当前 `%TEMP%\collab_bus_test\PAUSE` 是否存在（预期不存在；若存在先记录，测试后按原状态恢复）；
2. 临时停止常驻 watcher（同上筛选），执行单轮钩子测试：
```powershell
$env:COLLAB_BUS_TEST_NOW_HOUR = '21'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$env:TEMP\collab_bus_test\watch.ps1" -Once
Remove-Item Env:COLLAB_BUS_TEST_NOW_HOUR
```
   - 断言：watch.log 新增 `AUTO_PAUSE reason=after_21`；`Test-Path "%TEMP%\collab_bus_test\PAUSE"` 为 `True`；该轮无 Edge 刷新/无注入（日志无 `POLL`/`INJECTED` 新行）；
3. 删除测试产生的 PAUSE（若进入前已存在则保留原状态；正常应为删除），重启常驻 watcher（等待计划任务拉起或手动 Start-ScheduledTask），确认 2 分钟内日志恢复 `POLL ... result=IDLE`（或正常无新任务轮询），且无未预期的 `AUTO_PAUSE`（实际小时 < 21）；
4. 将上述命令输出与 watch.log 关键行贴入回执。

## 4. 回执

- `[QA->DEV][RECEIPT COLLAB-010] ... [END]`，包含：脚本改动点（grep 行号）、BOM/语法校验、进程重启前后 PID、自检 `AUTO_PAUSE` 日志原文、PAUSE 状态、恢复轮询日志、最终进程数=1。
- 不要求改节点、不要求改仓库；不要发送 NOF-249 之外的其他任务完成声明。
