# NoF VSegment 项目优化点整理

- 日期：2026-12-07
- 来源：第二阶段至第六阶段的任务书、回执与报告（`HANDOVER.md`、`工作汇总.md`、`接手以来重要结果.md`、各阶段 README）
- 目标：把“怎么做的、改了什么代码/环境、打了什么补丁、达到什么效果”整理成一份可追溯文档
- 结论：**代码只提交了客户端完成等待优化（PR #2，Mooncake，+101/−9）**；其余主要是环境/拓扑/配置优化和实验，SPDK 基础改动属于独立任务。

---

## 0. 一句话总结

NoF VSegment 从“单 target 比 plain 慢约 2.03×”做到“双 target 下 P50/Avg/P90 达到 parity”：

- 核心优化是 **双 target（member_count=2）**，把两个 child 分摊到 node3/node4；
- 写入侧靠 **etcd 64MiB + 一整块 256GiB/member extent** 解决 60k 写入墙；
- 传输侧确认 **capsule 必须 URMA**；
- 客户端侧做了 **完成等待 v2.2**，省 6.49µs，已提 PR #2；
- P99 仍是 1.371×，未解决；独立 SSD 方向性 −14.4%，未提交。

---

## 1. 目标与正式口径

| 项 | 内容 |
|---|---|
| 原目标 | 单 key（4–8MiB）读时延 750µs → 300µs |
| 用户硬约束 | 开 vsegment 不能比 plain 慢；验收 parity：vseg P50 ≤ plain × 1.05 |
| 正式口径 | 60,000 keys × 4MiB；T1（threads=1/batch=1）；warmup=128；qpairs=4；verify=false；DIAG 关；顺序读；每臂 ≥6 轮，V3→P3→V3→P3 交替 |
| 聚合 | Avg=各轮均值；P50/P90/P99=各轮同分位中位；不报吞吐；spread>3% 标原因、>10% 不进表 |
| 拓扑 | reader node2；master+etcd node4；target A node3 + target B node4；plain 只用 node4 |
| vsegment | member_count=2；stripe=2MiB；extent=256GiB/member（逻辑 512GiB）；required_medium=nof；partitions=1 |

---

## 2. 优化点总表

| 阶段 / 时间 | 优化点 | 类型 | 做了什么 | 效果 | 提交 |
|---|---|---|---|---|---|
| Phase 4 / 2026-11-26 | **双 target（member_count=2）** | 环境/拓扑 | node3 A + node4 B 两个远端 target；4MiB key 拆 2×2MiB child 跨两个 target | 单 target 2.03× → NOF-116 1.215/1.109/1.058× → NOF-117 1.077/1.10× → NOF-124/126 达 parity | **否**（环境） |
| Phase 4 / 2026-11-26 | **一整块 extent=256GiB/member** | 配置 | 60k 全部装进 1 个 vsegment，逻辑 512GiB | 写入 60,000/0 failed；vsegments 全程 1；无 13–31MB full-state；读 extent 无显著影响 | **否**（配置） |
| Phase 4 / 2026-11-26 | **etcd `--max-request-bytes=64MiB`** | 环境 | 解决 13.3MB full-state 超过默认 2MiB 的 ResourceExhausted | `ResourceExhausted` 12,588→0；后续 60k 写入 60,000/0 | **否**（环境） |
| Phase 4 / 2026-11-30 | **capsule 必须 URMA** | 传输配置 | 对比 urma/tcp；tcp 在 128K 下显著劣化 | tcp 全面劣于 urma，且随拆细放大；正式环境固定 URMA | **否**（配置） |
| Phase 5 / 2026-12-01~02 | **独立 SSD / 去 RAID 化** | 环境/拓扑 | 22 个 PSegment、独立 SSD 模式 vs RAID 模式 | 同口径 482.51 vs 563.63µs，**−14.4%**（方向性，跨 11.5h） | **否**（环境；未定案） |
| Phase 6 / 2026-12-02~03 | **客户端完成等待 v2.2** | **Mooncake 代码** | `cv_.wait + notify_all` → `completion_ready_` release/acquire 忙等；timing 内联；`alignas(64)` | 关 DIAG 配对中位 **6.49µs**（5/5）；trace roundtrip 不变（−0.14µs） | **是 → PR #2** |
| Phase 4~6 | v3/v4 打点 | 测量 | 九段时间戳、`MC_NOF_WAIT_BREAKDOWN` | 定位收益、说明 worker/get_result 不是瓶颈 | **否**（测量） |
| Phase 2~4 | E0/E1、capsule、chunk/stripe/qpair 诊断 | 诊断 | 单 target 根因、chunk 64K/128K、q1/q4、stripe 2/4MiB | 确认 chunk/stripe/qpair 不是杠杆；capsule 必须 URMA；4MB target 主体是 data push | **否**（诊断） |

---

## 3. 逐项说明

### 3.1 双 target（member_count=2）

**问题**

单 target 下 vsegment 仍比 plain 慢约 **2.03×**；target W9 vseg ~250µs vs plain ~120µs，差距在 target 执行段/数据推送。

**做法**

- node3 起 target A，node4 起 target B；
- 4MiB key 拆成 2×2MiB child，跨两个 target；
- vsegment `member_count=2`、`stripe=2MiB`；
- plain 只用 node4 target B，保持对照。

**效果**

| 阶段 | 结果 |
|---|---|
| NOF-116 双 target 初测 | vseg 1.215× / 1.109× / 1.058×（均值/中位/最好），未达 parity |
| NOF-117 chunk 64K 对照 | P50 1.077×、中位约 1.10×，chunk 不是主因 |
| NOF-124 | vseg P50 246.32 vs plain 255.06µs（0.966×），Avg/P90 也 ≤1.05；parity 达成；P99 1.317× |
| NOF-127 正式 | P50 1.034×、Avg 1.040×、P90 1.046×、P99 1.371× |

**结论**

双 target 是 parity 的关键；它分摊了两个 child 的 target push/数据推送，不是客户端代码优化。

---

### 3.2 一整块 extent=256GiB/member

**问题**

50G/3vseg 写入 60k 时创建第 2 个 vsegment，full-state 13–31MB，etcd 事务超限；写侧不稳定。

**做法**

- 60k × 4MiB = 234.375GiB；
- 用 extent=256GiB/member（逻辑 512GiB），一个 vsegment 装下全部；
- 不改码、不重启 target/etcd。

**效果**

- 写入 60,000/0 failed；
- vsegments 全程 1，`VSegment created`=1；
- value_max 9,087B，无 13–31MB full-state；
- 读侧 extent 256G vs 50G 无显著差异（NOF-126），读默认仍可用 50G/3vseg 历史配置。

**结论**

写侧优化，配置项，不是代码。

---

### 3.3 etcd `--max-request-bytes=64MiB`

**问题**

vsegment full-state 约 13.3MB，超过 etcd 默认 2,097,152B，`ResourceExhausted`；批大小 1024→64 无效，因为 full-state 是一条 OpLogEntry。

**做法**

- 重启 etcd，加 `--max-request-bytes=67108864`（64MiB）；
- 不动 target；新 cluster 重写 60k。

**效果**

- ResourceExhausted 12,588→0；
- 13.3MB full-state 落盘；
- vsegments 1→3（NOF-123），后续一整块配置下 vsegments=1；
- 60k 写入最终 60,000/0。

**结论**

环境/配置，不是代码。

---

### 3.4 capsule 必须 URMA

**问题**

NOF-163 的 60k 全梯度异常；NOF-164 判定为 capsule urma；对比 tcp 臂。

**效果**

- tcp 全面劣于 urma，且随拆细放大：
  - 4M roundtrip E0 135.85 vs 94.16；
  - 128K E0 403.32 vs 129.28；
  - target parse capsule 3.66 vs 0.16µs，send rsp 6.18 vs 0.13µs；
- NOF-165/166 96 遍复测，tcp 劣化稳定复现；
- 正式环境固定 URMA。

**结论**

传输选择/配置，不是代码；正式 NOF-127 不变。

---

### 3.5 独立 SSD / 去 RAID 化

**做法**

- 22 个 PSegment，每个一盘，独立 SSD 模式；
- 对比 RAID 模式（同 stripe=128K 口径）。

**效果**

- 独立 SSD 482.51µs vs RAID 563.63µs，低 **14.4%**；
- 两次会话方向一致，但两臂相隔 11.5h，属方向性结论；
- 代价：重启等待 26–65s、22 次注册、节点不均 21:11；
- 未定案，未提交。

**结论**

环境/拓扑优化，不是代码；要定稿需同时段双臂复测。

---

### 3.6 客户端完成等待 v2.2

**问题**

4MiB plain 读的 `completion_wait` 里，`cv_.wait + notify_all` 的 futex/调度唤醒约 5µs；worker 侧还有 `make_unique` 堆分配。

**做法**

- 文件：`mooncake-store/include/transfer_task.h`，+101/−9；
- worker：`completion_ready_.store(release)` 发布；
- caller：`completion_ready_.load(acquire)` 忙等；
- timing 改内联 POD；`alignas(64)` 防 false sharing；
- `MC_NOF_POLL_USE_CV=1` 回退旧路径。

**效果**

- 关 DIAG 配对中位 **6.49µs**（5/5）；
- DIAG-only：`completion_wait` −6.30/−6.34µs，`read_us` 净 −5.50/−5.57µs；
- trace：多等 −2.96~−4.56µs，roundtrip 不变（−0.14µs）；
- v4 九段：收益 100% 在 caller 侧 `publish_to_observe`；worker 两段、`get_result` 均 ~0。

**提交**

- PR #2：https://github.com/LeeJace993/Mooncake/pull/2
- 目标：`mooncake-vesegment`
- 状态：OPEN / MERGEABLE，+101/−9，1 file。
- v3/v4 打点不提交。

---

### 3.7 诊断结论（不是优化，但决定了优化方向）

- 单 target 下 vsegment 2.03×，target W9 vseg 明显高于 plain；
- 4MB 单包 target TOTAL 主体是 **data push / C2H**，不是 bdev；
- E0/E1 的 18% 差额 100% 在 target push JFC；
- chunk 64K/128K、stripe 2/4MiB、qpair q1/q4、extent 50G/256G 都不是能消除差距的杠杆；
- 因此选择 **双 target** 分摊 target push，而不是继续改 vsegment 逻辑代码。

---

## 4. 最终正式结果（NOF-127）

环境：vsegment 一整块 256GiB/member、双 target A/B；plain 单 target B；60k × 4MiB；T1；warmup128；qpairs4；verify=false；DIAG 关；每臂 6 轮。

| 指标 | vsegment | plain | 比值 |
|---|---:|---:|---:|
| P50 | 257.01µs | 248.51µs | **1.034×** |
| Avg | 264.39µs | 254.14µs | **1.040×** |
| P90 | 268.55µs | 256.80µs | **1.046×** |
| P99 | 376.69µs | 274.85µs | **1.371×** |

- P50/Avg/P90 ≤1.05 ⇒ **parity 达成**；
- P99 1.371× 未达，长尾未解决；
- 写入 60,000/0 failed；12/12 读 failed=0；
- target W9：vseg 39.19/39.22µs vs plain 44.17–44.22µs（vseg 单 IO 更快），剩余在客户端聚合/两跳。

---

## 5. 代码 / 环境 / 补丁清单

| 类别 | 内容 | 是否提交 |
|---|---|---|
| 生产代码 | v2.2 客户端完成等待，`transfer_task.h` +101/−9 | **是，PR #2** |
| 测量代码 | v3/v4 九段打点、`MC_NOF_WAIT_BREAKDOWN` | 否 |
| 环境 | 双 target node3+node4、member_count=2 | 否 |
| 配置 | extent=256GiB/member、stripe=2MiB、partitions=1 | 否 |
| 环境 | etcd `--max-request-bytes=67108864` | 否 |
| 配置 | capsule URMA | 否 |
| 实验 | 独立 SSD/去 RAID（22 PSegment） | 否（未定案） |
| SPDK | 测试机 SPDK 3 文件 +285/−1（NoF/URMA 基础） | 独立任务，未提交 |

---

## 6. 未提交 / 实验 / 负面试点

- 单 target：2.03×，已放弃；
- chunk 64K/128K：不能消除差距；
- stripe 2/4MiB：不能消除差距；
- qpair q1 vs q4：q1 只快 0.7–1.2%，不显著，保持 q4；
- extent 256G vs 50G：读无显著影响；256G 作为写侧可选；
- 400/2000-key 口径：历史对照，不再使用；
- P99/Max 长尾：未解决；
- 独立 SSD：−14.4% 方向性，未定案；
- SPDK 基础改动：独立任务，不在 PR #2。

---

## 7. 参考文档

- `HANDOVER.md`（NOF-001~213 任务书/回执）
- `工作汇总.md`（结论登记表、阶段收口）
- `接手以来重要结果.md`
- `第四阶段_node234/README.md`、`第四阶段关键结果汇报_2026-11-27.md`
- `第四阶段_node234/NOF161_4M_trace20_2026-11-28.md`
- `第四阶段_node234/NOF162_roundtrip_us_4M_2026-11-30.md`
- `第四阶段_node234/NOF164_capsule_urma_tcp_2026-11-30.md`
- `第四阶段_node234/NOF166_nof165_outside_2026-11-30.md`
- `第五阶段_独立ssd方案/汇报_独立SSD模式vsRAID模式_2026-12-02.md`
- `第六阶段_客户端开销优化/汇报_客户端开销优化进展_2026-12-04.md`
- `第六阶段_客户端开销优化/分析_4MiB客户端残差完全拆解_2026-12-02.md`
- `第六阶段_客户端开销优化/说明_从key到IO的切分链路与线程模型_2026-12-03.md`
