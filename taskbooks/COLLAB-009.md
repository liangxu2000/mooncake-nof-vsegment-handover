# COLLAB-009 测试侧 watcher 增加轮询开关与 60~90s 随机间隔

日期：2026-12-16  
性质：**协作通道维护任务，不占用 NOF 编号；不改业务代码、不触碰任何 NOF 节点/集群**  
执行对话：公司电脑 Trae `nof` 工作区的真实测试对话 **`test agent`**（由常驻 watcher 自动注入唤醒；若正在执行主线任务则排队后执行）  
任务书路径：`taskbooks/COLLAB-009.md`；先阅读仓库根目录 `COLLAB_BUS.md`

---

## 1. 目标

1. 给测试侧轮询加一个用户可一键操作的**轮询开关**：暂停时不刷新豆包、不读取 UIA、不注入；恢复后继续正常轮询；
2. 轮询间隔从固定 1 分钟改为 **60~90 秒随机**刷新（每次实际刷新间隔在 60~90s 内随机）；
3. 其余安全机制保持不变：PAUSE 语义、`state.json` 去重与基线、活动会话必须为 `test agent`（否则 `SKIP_WRONG_CONV`）、输入框为空保护、注入模板与日志；UTF-8 BOM 编码；不自动切换会话。

---

## 2. 步骤

### 2.1 拉取、备份与现状确认

1. `git pull`，阅读 `COLLAB_BUS.md` 与本任务书；
2. 备份 `%TEMP%\collab_bus_test\watch.ps1` 为 `watch.ps1.bak-collab009`，备份 `state.json`；记录当前是否已存在 `%TEMP%\collab_bus_test\PAUSE`（最终要恢复为“开启轮询”，即无 PAUSE；若原存在则按实际保留并用回执说明）；
3. 记录 `COLLAB-BUS-WATCH-TEST` 计划任务当前定义（`schtasks /query /tn COLLAB-BUS-WATCH-TEST /fo LIST /v`）。

### 2.2 轮询开关（保留 PAUSE 文件作为底层开关）

- 继续使用 `%TEMP%\collab_bus_test\PAUSE` 作为唯一开关状态：存在=轮询暂停，不存在=开启；
- 新增 `%TEMP%\collab_bus_test\toggle_poll.ps1`（UTF-8 BOM）：双击/运行一次即切换 PAUSE 存在状态，并输出清晰中文状态（如“轮询已暂停/已开启”），同时写一行 `TOGGLE_POLL` 到 `%TEMP%\collab_bus_test\watch.log`；
- 在桌面创建 `%USERPROFILE%\Desktop\测试轮询开关.cmd`（窗口执行 `chcp 65001 >nul` 后调用上述 ps1，并 `timeout /t 3` 保留提示；文件 UTF-8 编码正确），用户双击即可切换；同时保留手动创建/删除 PAUSE 的兼容方式；
- 实测：初始无 PAUSE → 双击/运行开关一次生成 PAUSE → 下一轮 watcher 日志出现 `PAUSED` 且期间不刷新 Edge/不注入；再切换一次删除 PAUSE → watcher 恢复正常轮询；最后保持“开启轮询”（无 PAUSE，除非初始已暂停则恢复初始状态并在回执注明）。

### 2.3 随机 60~90s 间隔（常驻单实例循环）

修改 `%TEMP%\collab_bus_test\watch.ps1`：

1. 支持参数 `[switch]$Once`：仅执行一轮轮询后退出（用于自检），默认不传则进入常驻循环；
2. 启动时获取单实例互斥锁（如 `Local\COLLAB_BUS_WATCH_TEST`）：拿不到锁立即静默退出，避免计划任务每分钟触发或多开造成并发刷新/重复注入；
3. 主循环：每轮先记录本轮开始时间并取 `targetSec = Get-Random -Minimum 60 -Maximum 91`；按现有逻辑处理一次（若 PAUSE 存在则只记 `PAUSED` 并**不得**激活 Edge、不得刷新、不得 UIA 读取/注入）；完成后计算本轮已耗时 `elapsed`，再 `Start-Sleep -Seconds ([Math]::Max(1, [int][Math]::Round($targetSec - $elapsed)))`，保证相邻两轮开始（日志时间戳）的实际间隔落在 **60~90 秒**内；**禁止**在轮询后直接固定 sleep 60~90 秒（会使实际刷新间隔变成 70~100 秒，超出要求）；循环内捕获单轮异常写日志 `ERROR` 并继续下一轮，不得因单次异常退出循环；
4. 日志每条带时间戳与进程 PID；保留现有日志字段与去重/基线/活动会话/空草稿保护；发送注入前校验、成功 `INJECTED`、失败重试等逻辑不变；
5. 脚本保存为 UTF-8 with BOM，PowerShell 语法解析 0 错；
6. 计划任务 `COLLAB-BUS-WATCH-TEST` 仍保留并启用、每 1 分钟触发作为“监督/拉起”（不删除、不改变 Interactive/Limited 当前用户），更新设置：
   - `MultipleInstances = IgnoreNew`
   - `ExecutionTimeLimit = 0`（无限制，避免常驻进程被超时杀掉）
   - 允许电池供电启动/不因切换电池停止
   实际由单实例 mutex 保证只有一个常驻循环；任务触发时若已有实例在跑，新进程快速退出；
7. 重启生效：停止计划任务旧实例并结束旧的 `watch.ps1` 进程，再 `Start-ScheduledTask` 启动新版；确认只有 1 个常驻 powershell 进程在跑（记录 PID）。

### 2.4 自检与验收

1. 语法/编码检查：`watch.ps1`、`toggle_poll.ps1` 均 UTF-8 BOM、解析 0 错；
2. 间隔实测：让新版运行至少 3 轮，读取 `watch.log` 的连续轮询时间戳，计算 2 个以上间隔，必须全部落在 60~90 秒之间（含边界误差 ±2s 内）；期间无重叠实例、无 `ERROR`、无重复注入；计划任务状态正常；
3. PAUSE 实测：切换暂停后下一轮日志 `PAUSED` 且无 Edge 刷新/无注入；恢复后下一轮恢复 `POLL`/`IDLE` 或按新标记处理；最终保持开启轮询（无 PAUSE，除非初始为暂停则保持原状并说明）；
4. `state.json` 去重未被破坏（旧 processed 标记不重复触发）；
5. 不修改任何业务代码、不触碰 NOF 节点/集群；仅改动 `%TEMP%\collab_bus_test\`、桌面 `测试轮询开关.cmd` 及计划任务 `COLLAB-BUS-WATCH-TEST` 设置。

### 2.5 回执（豆包发送 1 条 + Trae 输出同一份）

按 `COLLAB_BUS.md` §2.2 中文编码规范发送：

```
[QA->DEV][RECEIPT COLLAB-009]
1) 轮询开关：PAUSE 为底层开关；桌面“测试轮询开关.cmd”双击切换；实测暂停 -> 日志 PAUSED 且无刷新/注入；恢复 -> 正常轮询
2) 随机间隔：watch.ps1 常驻单实例循环（mutex），每轮目标间隔 Get-Random 60~90s 并扣除本轮轮询耗时后休眠，使相邻轮询时间戳间隔落在 60~90s；计划任务每 1 分钟监督 + IgnoreNew + ExecutionTimeLimit=0；实测间隔：<gap1>s/<gap2>s/<gap3>s（均 60~90s）
3) 自检：语法 0 错/UTF-8 BOM/单实例 PID=<pid>/计划任务正常/无重复注入/无 ERROR
4) 当前开关状态：已开启轮询（无 PAUSE）；原 PAUSE 状态：<无/有，已保留>
5) 结论：通过/未通过（未完成项与原因）
[END]
```

---

## 3. 边界

- 不修改业务代码、主线任务书/补丁；不触碰任何 NOF 节点/集群；不关闭/重启 Edge 或 Trae；
- 不删除计划任务 `COLLAB-BUS-WATCH-TEST`；不向豆包发送除本轮回执外的消息；
- 轮询暂停时不执行任何 Edge 前台/刷新/剪贴板/注入动作。

## 4. 验收判据

- 桌面开关可一键暂停/恢复轮询，底层 PAUSE 兼容；暂停时无 Edge 刷新/无注入；
- 新版 watcher 常驻单实例运行，实测轮询间隔随机且都在 60~90 秒内；
- 原去重、活动会话 `test agent` 门控、空草稿保护、UTF-8 BOM、日志均保留；
- 豆包出现且仅出现 1 条中文无乱码 `[QA->DEV][RECEIPT COLLAB-009] ... [END]`，Trae 输出同一份回执；无业务代码/NOF 改动。
