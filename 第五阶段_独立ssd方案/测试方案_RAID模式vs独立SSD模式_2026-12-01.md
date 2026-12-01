# 测试方案：RAID 模式 vs 独立 SSD 模式

- 日期：2026-12-01
- 阶段：第五阶段（独立 SSD 方案）
- **目的：只对比整体性能好坏，不做单变量归因。**
- 口径：4 MiB key、60,000 keys、双节点双 target

---

## 0. 为什么要比、比什么

**比的是「去掉 RAID0 层、让 Mooncake 直接调度 22 块盘」这件事，端到端到底更快还是更慢。**

**不比「哪个子项快」** —— 分布不均匀、IO 拆细、RAID 层开销这几件事混在一起，一次测不出单独的贡献。**先要知道整体是好是坏，再决定值不值得往下拆。**

---

## 1. 两种模式的完整配置

### 1.1 相同的部分

| 项 | 值 |
|---|---|
| 节点 | node3（target A）+ node4（target B） |
| 每节点盘数 | 11 × 7.68 TB NVMe |
| 总盘数 | **22** |
| RAID0 strip（仅 RAID 模式用到） | 256 KiB |
| target 端口 | 4457 |
| master | node4:50056 |
| key 大小 | **4 MiB** |
| keys 数 | **60,000** |
| 数据总量 | 234.1 GiB 逻辑 |

### 1.2 RAID 模式（对照）

```text
每节点：11 盘 → RAID0（strip 256 KiB）→ 1 个 namespace（nsid 1）
两节点各注册 1 个 PSegment        ⇒ PSegment 总数 = 2
vsegment：member_count=2, stripe=2 MiB
4 MiB key → 2 child（各 2 MiB）→ 每 child 16 × 128 KiB ⇒ 32 IO
```

**target 启动：**

```bash
./target_nvme_takeover.sh -d nvme3n1,nvme4n1,... -R 256
```

**注册（2 次）：**

```bash
nof_register "$NQN_A" 1 <node3_ip> 4457 URMA "$MASTER" 549755813888
nof_register "$NQN_B" 1 <node4_ip> 4457 URMA "$MASTER" 549755813888
```

**master 参数：**

```bash
--vsegment_member_count=2
--vsegment_stripe_size=2097152          # 2 MiB
--vsegment_member_extent_size=?          # 见 §2.3
--vsegment_io_alignment=4096
--vsegment_required_medium=nof
```

### 1.3 独立 SSD 模式（被测）

```text
每节点：11 盘 → 11 个 namespace（nsid 1~11）
两节点各注册 11 个 PSegment      ⇒ PSegment 总数 = 22
vsegment：member_count=22, stripe=128 KiB
4 MiB key → 32 child（各 128 KiB）→ 每 child 1 × 128 KiB ⇒ 32 IO
```

**target 启动（**不加 `-R`**）：**

```bash
./target_nvme_takeover.sh -d nvme3n1,nvme4n1,...
```

**注册（22 次，每节点 11 次）：**

```bash
for nsid in 1 2 3 4 5 6 7 8 9 10 11; do
    nof_register "$NQN_A" "$nsid" <node3_ip> 4457 URMA "$MASTER" 549755813888
done
for nsid in 1 2 3 4 5 6 7 8 9 10 11; do
    nof_register "$NQN_B" "$nsid" <node4_ip> 4457 URMA "$MASTER" 549755813888
done
```

**master 参数：**

```bash
--vsegment_member_count=22
--vsegment_stripe_size=131072           # 128 KiB ← 见 §2.1 的推导
--vsegment_member_extent_size=?          # 见 §2.3
--vsegment_io_alignment=4096
--vsegment_required_medium=nof
```

### 1.4 对照表

| 项 | RAID 模式 | 独立 SSD 模式 |
|---|---|---|
| target 数 | 2 | 2 |
| 盘数 | 22 | 22 |
| namespace 数 | 2（每节点 1） | **22（每节点 11）** |
| PSegment 数 | 2 | **22** |
| `member_count` | 2 | **22** |
| `stripe_size` | 2 MiB | **128 KiB** |
| 每 key child 数 | 2 | **32** |
| 每 child 大小 | 2 MiB | **128 KiB** |
| 每 child 的 IO 数 | 16 | **1** |
| **每 key 总 IO 数** | **32** | **32** |
| **IO 大小** | **128 KiB** | **128 KiB** |
| IO 分到盘的方式 | RAID0 内部按 256 KiB 窗口轮转 | vsegment 按 22 个 member 轮转 |

**⇒ 关键：两种模式最终发到盘上的 IO 数量和大小完全相同（32 × 128 KiB），差别只在「怎么分到盘」。**

---

## 2. 关键参数推导

### 2.1 stripe 为什么必须是 128 KiB

**约束：`stripe_size` 必须能整除 4 MiB，且不大于 `4 MiB / member_count`（否则用不满 22 个 member）。**

```text
4 MiB / 22 = 190,650 字节 ≈ 186.2 KiB
```

**能整除 4 MiB 且 ≤ 186 KiB 的最大 2 的幂：128 KiB。**

| stripe | child 数 | 22 个 member 用得满吗 |
|---|---|---|
| 256 KiB | 16 | ❌ **只用 16 个，6 个闲置** |
| **128 KiB** | **32** | ✅ **22 个都用上** |
| 64 KiB | 64 | ✅ 但 IO 变成 64 KiB，与对照臂不可比 |

**⇒ 选 128 KiB。**

**⇒ 附带好处：child = 128 KiB 正好等于 NoF chunk `131072`，所以每个 child 只切 1 个 IO，不会二次拆细。**

### 2.2 为什么两边 IO 数相同

| | RAID | 独立 SSD |
|---|---|---|
| key | 4 MiB | 4 MiB |
| stripe 切分 | 2 × 2 MiB | 32 × 128 KiB |
| chunk 再切 | 2 MiB / 128 KiB = 16 | 128 KiB / 128 KiB = 1 |
| **合计** | **2 × 16 = 32** | **32 × 1 = 32** |

**⇒ 这是本轮对比最干净的地方：盘看到的 IO 完全相同，只有分布不同。**

### 2.3 extent 怎么给

**60k keys × 4 MiB = 234.1 GiB 逻辑，要能装进一个 vsegment。**

```text
逻辑容量 = member_extent_size × member_count
```

| 模式 | member_count | 建议 extent | 逻辑容量 | 余量 |
|---|---|---|---|---|
| RAID | 2 | 256 GiB | 512 GiB | 2.2× |
| 独立 SSD | **22** | **64 GiB** | **1,408 GiB** | 6.0× |

**⇒ 独立 SSD 模式给 64 GiB/member 足够（每个 PSegment 注册了 512 GiB，只用 64）。**

**⇒ 两臂 extent 不同不影响 IO 行为，只影响容量上限。**

### 2.4 ⚠️ 一个必须知道的不均匀风险

**`member` 的顺序由 quota 列表决定，不一定交错。** 假设 node3 的 11 个在前、node4 的 11 个在后：

```text
32 个 child 按 stripe_index % 22 轮转：

child 0~10   → member 0~10  → node3  （11 个）
child 11~21  → member 11~21 → node4  （11 个）
child 22~31  → member 0~9   → node3  （10 个）
                                    ─────────
                        node3 收 21 个，node4 收 11 个
```

**⇒ 节点层面 21 : 11，几乎 2:1，node3 会先成为瓶颈。**

**对比 RAID 模式：2 个 child 各 2 MiB，node3/node4 各 16 个 IO，完全均匀。**

**⇒ 这个不均匀会影响结果，但它属于「独立 SSD 模式在这个 stripe 下的固有特性」，不是测试误差。**

**⇒ 处理方式：**
1. **照测，把这个偏差写进结论**（用户已确认分布不均匀可接受）
2. 若结果明显偏慢，可在后续单里试 `stripe=64 KiB`（64 child / 22 member，node3 收 32、node4 收 32，均匀但要重算 IO 可比性）

**⇒ 本轮不做第 2 项，避免引入新变量。**

---

## 3. 测试口径

### 3.1 固定参数

| 项 | 值 |
|---|---|
| key 大小 | 4 MiB |
| keys 数 | **60,000**（每轮读一遍约 20 s） |
| 线程 / batch | **T1 / 1** |
| warmup | 128 |
| qpairs | 4 |
| verify | false |
| 诊断开关 | 关 |
| 访问顺序 | sequential |
| chunk | `MC_NOF_SUBMIT_CHUNK_BYTES=131072` |
| URMA IO 上限 | `SPDK_URMA_MAX_IO_SIZE=131072` |

### 3.2 轮次与聚合

- **每臂 ≥6 轮读，至少 2 个交替周期**（RAID→独立→RAID→独立）
- 按 `测试结果聚合方法_20261112.md`：Avg = 各轮均值，P50/P90/P99 = 各轮同分位中位
- 逐轮原始值落盘，正文只给聚合值 + spread
- spread > 3% 标注原因，> 10% 不进表
- **不报吞吐**

### 3.3 每臂的执行步骤

**RAID 模式：**

| 步 | 操作 |
|---|---|
| 1 | 停当前 target，用 `-R 256` 重启 |
| 2 | 注册 2 个 PSegment（每节点 1 个） |
| 3 | 起 master（`member_count=2`、`stripe=2 MiB`、`oplog` 关） |
| 4 | 写 60,000 keys，验 `Keys=60000` |
| 5 | 读 6 轮，逐轮记录 |

**独立 SSD 模式：**

| 步 | 操作 |
|---|---|
| 1 | 停当前 target，**不加 `-R`** 重启 |
| 2 | `nvmf_get_subsystems` 核验 nsid 1~11 |
| 3 | 注册 22 个 PSegment（每节点 11 个） |
| 4 | 起 master（`member_count=22`、`stripe=128 KiB`、`oplog` 关） |
| 5 | 写 60,000 keys，验 `Keys=60000` |
| 6 | 读 6 轮，逐轮记录 |

---

## 4. 要收的指标

| 指标 | 从哪取 | 为什么 |
|---|---|---|
| **P50 / Avg / P90 / P99 / Max** | bench | 主结论 |
| **每 key 子 IO 数** | target trace / bench | 核验是否真为 32（不是理论值） |
| **target W9（每 IO）** | target trace | 去掉 RAID 层后单 IO 是否更快 |
| **`outside_us`** | SPDK trace | 客户端+网络侧代价 |
| **两个 target 的 IO 数** | target trace | 验证是否 21:11（§2.4 的预测） |
| **22 个 ns 各自的 IO 数** | target trace | 看是否真有盘闲着 |

---

## 5. 怎么判读（不做归因）

**只看三件事：**

| 结果 | 结论 |
|---|---|
| **独立 SSD 模式 P50 明显更快（≤0.95×）** | 去 RAID 化有价值，继续拆原因 |
| **两臂相当（0.95×~1.05×）** | 去 RAID 化没收益，但也没代价；要不要做得看别的因素（故障域、调度灵活性） |
| **独立 SSD 模式明显更慢（≥1.05×）** | 看 §2.4：是节点不均导致的，还是 IO 拆细导致的。**先给结果，不深挖** |

**⇒ 无论哪个结果，都要同时报 §4 的六项指标，否则后面无法解释。**

---

## 6. 前置与风险

### 6.1 前置

| # | 前置 | 状态 |
|---|---|---|
| 1 | 客户端支持 nsid ≠ 1 | ✅ NOF-167 已验证 |
| 2 | target 脚本支持多 ns | ✅ `-R` 不加即可，脚本原生支持 |
| 3 | **master + etcd + target 链路可用** | ⚠️ **node4 的 master 已不在，需先恢复（NOF-168）** |

### 6.2 风险

| # | 风险 | 影响 | 应对 |
|---|---|---|---|
| 1 | **节点不均 21:11** | 独立 SSD 模式可能被 node3 拖慢 | 已确认可接受；结果里标注 |
| 2 | 22 个 member 的 `VSegmentView` 更大 | etcd 增量可能上升 | 写前查 dbSize，写后比对增量 |
| 3 | 22 次注册 + 22 次反注册 | 运维出错概率高 | 用循环，逐次打印 rc |
| 4 | 停 target 会丢 RAID0 UUID | RAID 模式要重新注册 | 两臂都重新注册，不混用旧 UUID |

---

## 7. 执行清单

```text
[ ] 恢复 master + etcd + target 链路，读 100 keys 验证通过
[ ] RAID 模式：target 加 -R 256 启动 → 注册 2 段 → master(member=2,stripe=2M) → 写 60k → 读 6 轮
[ ] 独立 SSD 模式：target 不加 -R 启动 → 核验 nsid 1~11 → 注册 22 段 → master(member=22,stripe=128K) → 写 60k → 读 6 轮
[ ] 两臂交替至少 2 个周期
[ ] 六项指标全部采集
[ ] 聚合出表，spread 标注
[ ] 结论只写「快/平/慢」，不写归因
```
