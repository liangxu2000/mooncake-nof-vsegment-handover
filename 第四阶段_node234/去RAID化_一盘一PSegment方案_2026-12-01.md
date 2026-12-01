# 去 RAID 化方案：一盤一 PSegment，member_count=11

- 日期：2026-12-01
- 性质：方案设计（待验证），不是已执行结论
- 目标：去掉 RAID0 层，让每个节点的 11 块盘各自成为独立 PSegment，由 vsegment 条带统一调度

---

## 0. 一句话

**把「RAID0 在盘内做条带」换成「vsegment 在 PSegment 间做条带」，让 Mooncake 直接看到 11 块盘。**

---

## 1. 现状与目标

### 1.1 现状

```text
node3
11 × 7.68 TB NVMe
   │ SPDK bdev_raid（strip 256 KiB）
   ▼
RAID0 bdev（76.85 TiB）
   │ nvmf_tgt 暴露
   ▼
NVMe namespace（nsid=1，端口 4457）
   │ nof_register，size_bytes=512 GiB
   ▼
PSegment A（512 GiB）—— Mooncake 只看到 1 个
   │
   │ 与 node4 的 PSegment B 各取 256 GiB
   ▼
VSegment（member_count=2，stripe 2 MiB，逻辑 512 GiB）
```

### 1.2 目标

```text
node3
11 × 7.68 TB NVMe
   │ 各自独立，不组 RAID
   ▼
11 个 bdev（每块盘一个）
   │ nvmf_tgt 同一 subsystem 挂 11 个 namespace
   ▼
11 个 NVMe namespace（nsid 1~11）
   │ nof_register × 11（每次换 nsid）
   ▼
11 个 PSegment
   │ 每个取一段 extent
   ▼
VSegment（member_count=11，stripe 需调小）
```

---

## 2. 是否需要改代码

**逐环节判断结论：大概率不需要改代码，但有 1 个关键假设需要先验证。**

| # | 环节 | 需要改代码吗 | 依据 |
|---|---|---|---|
| 1 | 去掉 RAID0，每盘一个 bdev | **不用** | 纯 SPDK 配置：`bdev_nvme` 替代 `bdev_raid` |
| 2 | 一个 subsystem 挂 11 个 namespace | **不用** | `nvmf_subsystem_add_ns` 调 11 次，每次不同 nsid |
| 3 | 注册 11 个 PSegment | **不用** | `nof_register` 调 11 次，换 `nsid` 参数 |
| 4 | `segment_id` 会不会撞 | **不会** | `set_register` 里 `segment.id = generate_uuid()`，每次都是新 UUID |
| 5 | `te_endpoint` 能否区分 11 个 ns | **能** | `BuildTeEndpoint` 拼入 `ns:<nsid>` |
| 6 | `member_count=11` | **不用** | master 启动参数 `--vsegment_member_count=11` |
| 7 | `stripe_size` / `extent` 调整 | **不用** | master 启动参数 |
| 8 | `base` 硬编码 0 | **不构成障碍** | 每个 namespace 是独立地址空间，各自 base=0 成立 |
| **9** | **客户端能否读写 nsid ≠ 1** | **⚠️ 待验证** | 见 §2.1 |

### 2.1 唯一的关键未知项

`te_endpoint` 里带了 `ns:<nsid>`，但**客户端拿到这个字符串后，是否真的用它去 attach 对应的 namespace，还是固定用 nsid=1？**

**已知的正面证据：**

- SPDK 的 `bdev_nvme` 完整支持多 ns：`nvme_ctrlr_get_ns(ctrlr, ctx->nsid)`（`bdev_nvme.c:1629`）、`desc->nsid[]` 是数组（`:5477`）、`cmd->nsid = spdk_nvme_ns_get_id(ns)`（`:9069`）
- Mooncake 侧不解析 nsid（只在 `nof_register` 出现），说明 nsid 由 SPDK 侧从 endpoint 处理

**验证方法（最小成本，不用改代码）：**

1. 在一个 target 上挂 2 个 namespace（nsid 1、2）
2. 各注册一个 PSegment（`size_bytes` 给不同值，便于区分）
3. 写一批 key，看是否**两个 PSegment 都被写入**
4. 若只有 nsid=1 有数据 ⇒ **客户端固定用 nsid=1**，需要改代码
5. 若两个都有 ⇒ **不用改代码，方案可行**

**⇒ 这一步必须先做，否则后面全白搭。**

---

## 3. 一个必须先解决的数学约束

**4 MiB ÷ 11 = 381,300.36 字节，不是整数。**

`stripe_size` 只能取 4096（`io_alignment`）的倍数，且要让 child 数合理，因此**无法让 11 个 member 完全均分一个 4 MiB key**。

| `stripe_size` | child 数 | 11 个 member 的分配 | 后果 |
|---|---|---|---|
| 2 MiB（现状） | 2 | 只用 2 个 | **9 块盘闲置，最差** |
| 512 KiB | 8 | 8 个各 1，3 个拿 0 | 3 块闲置 |
| **256 KiB** | **16** | **5 个各 2，6 个各 1** | **不均，5 个成瓶颈** |
| 128 KiB | 32 | 10 个各 3，1 个各 2 | 较均，但 IO 极碎 |

**⇒ 结论：`member_count=11` 必然带来不均匀。** 要完全均分，`member_count` 应为 8 或 16（2 的幂）。

---

## 4. 收益与代价

### 4.1 收益

| # | 收益 | 说明 |
|---|---|---|
| 1 | **消除 RAID0 层瓶颈** | 现在所有 IO 过 `raid0.c` 的队列；独立后每块盘各走各的 |
| 2 | **故障域更细** | RAID0 坏一块全丢；独立后坏一块只丢 1/11 |
| 3 | **Mooncake 可做盘级调度** | 能看到每个 PSegment 落在哪块盘 |
| 4 | **`member_count` 上限从 2 提到 11** | 单节点内也能做条带并行 |
| 5 | **容量利用更灵活** | 每块盘可独立注册不同大小 |

### 4.2 代价（按严重度）

**① 拆细会引入额外固定开销 —— 有实测数据**

`outside_us`（网络往返 + URMA 栈 + poll）随每 key 的 IO 数上升：

| key 大小 | 每 key IO 数 | outside_us |
|---|---|---|
| 4 MiB | 1 | **7µs** |
| 128 KiB | **32** | **99µs** |

**⇒ 为了用上 11 块盘把 stripe 降到 256 KiB，子 IO 从 32 涨到 128，`outside_us` 大概率显著上升。这条与"多用几块盘"的收益直接对冲。**

**② 不均匀导致木桶效应**

16 child / 11 member ⇒ 5 个 member 各扛 2 个，6 个只扛 1 个。整体延迟由最慢的那几个决定。

**③ 单 target 进程服务 11 个 namespace 的并发开销**

11 个 ns 共享同一个 `nvmf_tgt` 的线程池/轮询组。**⇒ 之前怀疑过的"锁竞争 / 队列摊薄"可能在这里真的出现。**

**④ 失去 RAID0 的带宽聚合**

现在一个 4 MiB 读靠 11 块盘一起供；独立后单个 namespace 的带宽只有一块盘。

**⑤ 管理成本**

注册 11 次、卸载 11 次；任一 nsid 配错就会让 vsegment 创建失败（`Allocate` 找不到足够候选，报 `VSEGMENT_STATIC_QUOTA_INSUFFICIENT`）。

**⑥ oplog 可能膨胀（待确认）**

`VSegmentView.members` 从 2 个变 11 个，序列化体积约 5 倍。**⇒ 之前 2000 keys 已产生 942 MB oplog，这个不能想当然。**

---

## 5. 测试方案

### 5.1 控制变量的关键

**必须在同一节点上对比**，否则"跨节点"这个变量会掺进来。

| 臂 | 结构 | member_count | stripe | 说明 |
|---|---|---|---|---|
| **基线 P** | 单节点 11 盘 RAID0，1 个 PSegment | 1 | — | 等价于现在的 plain 臂 |
| **基线 V0** | 单节点 11 盘 RAID0，1 个 PSegment | 1 | 2 MiB | 整块放置，无条带 |
| **方案 A** | 单节点 11 盘独立，11 个 PSegment | **8** | 512 KiB | 8 child 正好均分，避开不均匀 |
| **方案 B** | 单节点 11 盘独立，11 个 PSegment | **11** | 256 KiB | 目标形态，但有不均匀 |
| **参照** | 现状双 target RAID0 | 2 | 2 MiB | NOF-127 的 vsegment 臂 |

**⇒ 先跑基线 P / V0 / 方案 A，再决定要不要上方案 B。**

### 5.2 固定口径（沿用第四阶段正式口径）

| 项 | 值 |
|---|---|
| key 大小 | 4 MiB |
| keys 数 | 60,000（每轮读一遍约 20 s） |
| 线程 / batch | T1 / 1 |
| warmup | 128 |
| qpairs | 4 |
| verify | false |
| 诊断 | 关 |
| 顺序 | sequential |
| 稳定性 | 每臂 ≥6 轮，≥2 个交替周期；按 `测试结果聚合方法_20261112.md` 聚合 |
| 不报 | 吞吐 |

### 5.3 必测指标

| 指标 | 从哪取 |
|---|---|
| P50 / Avg / P90 / P99 / Max | bench |
| target W9（每 IO） | target trace |
| `outside_us` | SPDK `nvme_urma.c` 的 `outside_us` 定义 |
| **每 key 子 IO 数** | 预期：方案 A = 8 child × 16 = **128**；基线 = 1 task × 32 = **32** |
| **11 个 PSegment 的写入分布** | 是否均匀落在 11 块盘 |

---

## 6. 分阶段实施建议

| 阶段 | 做什么 | 成本 | 目的 |
|---|---|---|---|
| **0** | **双 ns 验证**（一个 target 挂 nsid 1/2，各注册一个 PSegment，看能否都写入） | 低，纯配置 | **决定方案是否可行** |
| **1** | 基线 P / V0（单节点 RAID0，member_count=1） | 低 | 建立"去 RAID 前"的单节点基线 |
| **2** | 方案 A（8 块盘参与，stripe 512 KiB） | 中 | 验证多盘并行收益，避开不均匀 |
| **3** | 方案 B（11 块盘，stripe 256 KiB） | 中 | 看木桶效应的代价 |
| **4** | 与双 target 现状对照 | 低 | 回答"单节点多盘"能否替代"双节点少盘" |

**⇒ 阶段 0 不通过，后面全部取消。**

---

## 7. 待确认清单

| # | 问题 | 怎么确认 |
|---|---|---|
| 1 | 客户端是否支持 nsid ≠ 1 | 阶段 0 双 ns 验证 |
| 2 | 一个 `nvmf_tgt` 挂 11 个 ns 的配置写法 | SPDK 文档 + `nvmf_subsystem_add_ns` 语法 |
| 3 | 11 个 PSegment 全在同一节点，`Allocate` 是否限制 | 已查：`failure_domain` 在 `vsegment.cpp` 里未被使用，只按 `segment_id` 去重 ⇒ **不限制** |
| 4 | oplog 体积是否随 `member_count` 线性增长 | 先做一个 100 keys 的小实验量 oplog 增量 |
| 5 | 单 target 服务 11 ns 的并发开销 | 阶段 2/3 实测 |
| 6 | `--vsegment_member_count` 是否有上限校验 | 查 `ValidateProfile` |

---

## 8. 源码位置

| 内容 | 位置 |
|---|---|
| `segment_id` 生成 | `mooncake-store/src/ssd_register_client.cpp:74`（`generate_uuid()`） |
| `te_endpoint` 拼接（含 ns） | `mooncake-store/src/ssd_register_client.cpp:33-39` |
| `nof_register` 入口 | `mooncake-store/src/nof_register.cpp` |
| 成员选择与去重 | `mooncake-store/src/vsegment/vsegment.cpp:419` 起 |
| 条带映射 | `mooncake-store/src/vsegment/vsegment_runtime.cpp:327` 起 |
| SPDK 多 ns 支持 | `_ref_spdk/module/bdev/nvme/bdev_nvme.c:1629 / 5477 / 9069` |
| `outside_us` 定义 | `_ref_spdk/lib/nvme/nvme_urma.c:1388` |
