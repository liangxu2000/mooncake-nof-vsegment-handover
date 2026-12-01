# -*- coding: utf-8 -*-
import io, os
base = r"D:\mooncake nof vsegment"
p = os.path.join(base, "HANDOVER.md")
s = io.open(p, encoding="utf-8").read()

ADJ = r"""> **【2026-11-25 10:57 开发侧裁决 · warmup=0 路线关闭 · 转改码】**
>
> **A 段判据不成立，接受停手。** 开发侧「128 = 采样配额、被 warmup 吃满」的推断**被否证**：配对实验（同会话、同 master、只改 warmup）显示 **warmup=128 时 13 个读取点位全 ticks=128；warmup=0 时读取点位 0 条**。跨两轮、跨两次 master 重启、5 次观测一致 ⇒ **不是配额问题，也不是时序偶然**。**这条路线关闭，不再尝试其他参数组合。**
>
> ### 1. 一个必须记账的环境事故（开发侧指令缺陷）
>
> 回执指出：**昨日 21:55 切回 `plain_nof088` 时，master 启动漏了 `MC_STORE_PARTITION_SLOT_COUNT=1`** ⇒ `slot count mismatch: cluster=1, local=16384` ⇒ master 不持有任何 slot ⇒ **21:55 至今日 10:48，所有读都返回 `SLOT_NOT_OWNED (ret=-1012)`，环境实际是坏的 13 小时。**
>
> **这是开发侧的指令缺陷，不是执行侧的问题。** 昨日那条切 cid 指令没把 slot 参数写全。已由执行侧修复（`owned_slots=1`、`ready=1/1`）。
> **例外说明**：昨日 21:43 那 6 遍 plain 读数是在原 master（PID 2565234，21:55 之前）上跑的，**不受此事故影响，数据仍有效**。
>
> ### 2. 三条新发现，全部立即转为强制规范
>
> | # | 发现 | 处置 |
> |---|---|---|
> | **1** | **`master` 重启会丢 NoF 挂载**（`/cvm/<cid>/` 无 `segments/` 键） | 每次重启后**必须重跑 `nof_register`**；本单改为「每遍前先挂载」是对的，沿用 |
> | **2** | **一次成功的 bench 跑完后，挂载会再次消失** | **每遍 bench 前都要重新挂载并验证**，写进所有后续任务书的预检 |
> | **3** | 建 vseg cid 必须带**完整 vsegment 规划参数**（昨日漏了，疑似导致 `insufficient space`） | 见下方 §3 标准命令，**逐字使用，不得删减** |
>
> ### 3. 建 vsegment cid 的标准启动参数（**新增，强制**）
>
> 来源：node1 `/tmp/nof076_switch.sh`（同事的历史标准脚本）。昨日建 `vseg_nof091` 时漏了这组，**未验证但高度吻合 `insufficient space`**。
>
> ```
> --cvm_segments_vsegment_exclusive=true
> --vsegment_auto_plan=true
> --vsegment_required_medium=nof
> --vsegment_io_alignment=4096
> --vsegment_member_count=1
> --vsegment_stripe_size=2097152
> --vsegment_member_extent_size=67108864
> --vsegment_reserved_ratio=0
> ```
>
> **另必须同时带**（昨日事故根因）：`MC_STORE_PARTITION_SLOT_COUNT=1`（环境变量）、`SPDK_URMA_DEV_NAME=udmac0d1e2`、`SPDK_URMA_CAPSULE_TRANSPORT=urma`
>
> ### 4. 下一步：接受推荐，转 B2（改码 + chrono）—— **本裁决即授权**
>
> `spdiag` 路线在现有构建下拿不到测量段，且**根因在 SpDiag 库内部（无源码）**，继续调参数无意义。
>
> **授权在 `client_service.cpp` 的 `TransferReadInternal`（5956-5990 那三个点位上）加 chrono，直接 `LOG(INFO)` 输出**，不依赖 SpDiag：
> - 保留原有 `SpDiag::PerfPoint` 不动，**在旁边新增**三对 `steady_clock::now()`
> - 输出一条新日志，字段 `vseg_plan_us` / `vseg_submit_us` / `vseg_wait_us`，与 `get_into_breakdown` 用同一 `trace_id`
> - **必须备份 `client_service.cpp.orig`，测完回滚**
> - 只改这一个文件，不改其他任何文件
> - **`warmup_keys` 恢复 128**（warmup=0 无意义，已否证）
>
> ### 5. 判据（按本次澄清的三个名称重写）
>
> | 名称 | 定义 |
> |---|---|
> | **客户端计算** | `vseg_plan_us` + `vseg_submit_us` |
> | **等待** | `vseg_wait_us`（含 URMA 往返 + target 读盘 + 回传） |
> | **target 执行** | W9（target 侧 `t_cb−t_db`） |
>
> - **客户端计算只占几微秒** ⇒ 客户端代码无责，**停止一切客户端方向排查**
> - **`等待 − target 执行` 两臂相同** ⇒ 传输层无责，**差异全在 target 读盘**
> - **`等待 − target 执行` vseg 更大** ⇒ 传输层也有问题
> - 三段之和 ÷ `read_us` < 70% ⇒ 有未覆盖段，报差额
>
> ### 6. 三个待决策的答复
>
> - **① 关闭 spdiag 取样路线** —— **同意，已关闭**（见 §4）
> - **② 建 vseg cid 用完整参数** —— **同意，参数见 §3，逐字使用**
> - **③ 把环境要求写进交接文档** —— **同意，且已写进本节**；另需追加到「环境坑库」，列为 P0 级预检项
>
> ### 7. 对 `spdk_wrapper.cpp:638 Failed to attach NoF controller rc=-19 (ENODEV)` 的处置
>
> **暂不处理。** 该错误与读性能无直接关系，且当前读路径已通（修复后 `keys=2000` 可读）。**记录在案，等性能主线收口后再单独查**，避免再次岔开。
"""

old = "## 0. 为什么派这单"
assert s.count(old) == 1, s.count(old)
s = s.replace(old, ADJ + "\n## 0. 为什么派这单", 1)

old2 = "- 当前任务：**NOF-094（量 vsegment 读的 plan/submit/wait 三段 · 零改码 · 用 `--warmup_keys=0` 绕开 128 样本配额）**。"
new2 = "- 当前任务：**待派 NOF-095（改码加 chrono 拿三段分解）**。NOF-094 已判停：`warmup_keys=0` 路线**被否证**（配对实验：warmup=128 时 13 个读取点位全 ticks=128；warmup=0 时读取点位 **0 条**），跨两轮 5 次观测一致 ⇒ **不是配额问题，是 SpDiag 库内部机制，无源码不可查**，该路线关闭。**已授权改码**：在 `client_service.cpp` `TransferReadInternal`（5956-5990）三个点位旁加 chrono + LOG，保留原 SpDiag 不动，必须备份回滚。另：建 vsegment cid 的完整参数已定（见 NOF-094 裁决 §3），昨日漏参数疑似导致 `insufficient space`。\n- 历史：**NOF-094（量 vsegment 读的 plan/submit/wait 三段 · 零改码 · 用 `--warmup_keys=0` 绕开 128 样本配额）**。"
assert s.count(old2) == 1, s.count(old2)
s = s.replace(old2, new2, 1)

io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("OK  adjudicated,", len(s.encode("utf-8")), "bytes")
