# 测试方案：RAID 模式 vs 独立 SSD 模式

- 日期：2026-12-01
- 阶段：第五阶段（独立 SSD 方案）
- **测试条件标识：E1 · 单并发（T1/batch1）· 双节点双 target · 60k × 4 MiB**

---

## 一、测试目的

**对比「去掉 RAID0 层、让 Mooncake 直接调度 22 块盘」与「11 盘组 RAID0、每节点 1 个 PSegment」两种结构的端到端读性能，判断去 RAID 化整体是更快、持平还是更慢。**

**本轮不做单变量归因。** 分布不均匀、IO 拆细、RAID 层开销这几件事在本轮是混在一起的，一次测不出各自的贡献。**先确定整体好坏，再决定值不值得往下拆。**

---

## 二、测试条件

### 2.1 硬件与拓扑

| 项 | 值 |
|---|---|
| 节点 | node2（reader）+ node3（target A）+ node4（target B、master、etcd） |
| 每节点盘 | 11 × 7.68 TB NVMe，RAID0 时 strip **256 KiB** |
| 总盘数 | **22** |
| target 端口 | 4457 |
| master | node4:50056 |
| 网络 | URMA，`capsule=urma` |

### 2.2 两种模式的结构差异

| 项 | **RAID 模式**（对照） | **独立 SSD 模式**（被测） |
|---|---|---|
| target 启动 | `-R 256`（合并成 RAID0） | **不加 `-R`**（每盘一 ns） |
| namespace 数 | 2（每节点 1） | **22（每节点 11）** |
| PSegment 数 | 2 | **22** |
| `member_count` | 2 | **22** |
| **`stripe_size`** | **128 KiB** | **128 KiB** |
| **每 key child 数** | **32（各 128 KiB）** | **32（各 128 KiB）** |
| **每 child 的 NoF IO 数** | **1** | **1** |
| **task 数** | **32** | **32** |
| **每 key 总 IO** | **32** | **32** |
| **IO 大小** | **128 KiB** | **128 KiB** |
| **唯一差异** | 32 个 child 落 **2 个 PSegment**（各 16 个） | 32 个 child 落 **22 个 PSegment** |
| IO 分到盘的方式 | RAID0 内部按 256 KiB 窗口轮转 | vsegment 按 22 个 member 轮转 |

**⇒ 关键：child 数、task 数、IO 数、IO 大小四项全同（32 × 128 KiB），唯一差异是「32 个 child 落在几个 PSegment 上」。**

**⇒ 为什么 RAID 臂也设 128 KiB：** 若用 2 MiB，RAID 臂只有 2 个 child / 2 个 task，与独立臂的 32 个不对齐，会把「task 数量的影响」混进对比。**统一 128 KiB 后是纯结构对照。**
**⇒ 代价：** RAID 臂的 `nof_prepare` 会因 task 变多而上升（历史实测 prepare ≈10.5µs/key 是按 task 累加），这是为对照干净付出的代价。
**⇒ 不测 `stripe=2 MiB` 的 RAID 臂**（用户 2026-12-01 19:44 决定）。

### 2.3 测试参数（**两臂完全一致**）

| 项 | 值 |
|---|---|
| **EID（两端都要写全）** | **客户端 bench（node2）= `SPDK_URMA_EID_INDEX=1`（E1）**；**target（node3/node4）= `SPDK_URMA_EID_INDEX=0`（E0，不设即默认）** |
| **并发** | **单并发：T1 / batch 1**（threads=1、batch_size=1） |
| key 大小 | 4 MiB |
| keys 数 | **60,000 total**。⚠️ **vsegment 下 `--num_keys` 是「每段」计数**，2 段时须给 **`--num_keys=30000`**（README §4.4 已写明）；写完必须核 `master_key_count=60000`，不是 60000 就重写 |
| 每轮读一遍 | 约 20 s |
| 数据总量 | 234.1 GiB 逻辑 |
| warmup | 128 |
| qpairs | 4 |
| verify | false（若临时开启校验，必须同时加下一条） |
| **segment placement 校验** | **必须 `--strict_segment_placement=false`** —— 源码 `stress_cluster_bench.cpp:1500` 调 `VerifySegments(read_segments)` 时未传 `use_vsegment`（恒 false），`:3139/3143` 会把 vsegment 副本判成 `wrong-type`；关掉 strict 后 rc=0、零错误。**这是基准自身的缺陷，不是数据问题，不要再排查** |
| 诊断开关 | 关 |
| 访问顺序 | sequential |
| NoF chunk | `MC_NOF_SUBMIT_CHUNK_BYTES=131072` |
| URMA IO 上限 | `SPDK_URMA_MAX_IO_SIZE=131072` |
| 轮次 | **每臂 ≥6 轮，至少 2 个交替周期**（RAID→独立→RAID→独立） |
| 聚合 | 按 `测试结果聚合方法_20261112.md`：Avg=各轮均值，P50/P90/P99=各轮同分位中位 |
| 不报 | 吞吐 |

#### EID 是什么（为什么这里要写死）

**EID = Entity ID，是 UB / URMA 网络里的地址标识，地位相当于 IP 地址。**

**一个 URMA 设备可以同时配置多个 EID（多归属），就像一块网卡绑多个 IP。**

SPDK 的选择逻辑（`_ref_spdk/lib/nvme/nvme_urma_common.c:1814`）：

```c
eids = urma_get_eid_list(selected, &eid_count);        // 取该设备的 EID 列表
for (i = 0; i < eid_count; i++) {
    if (eids[i].eid_index == opts->eid_index) {        // 按索引挑第几个
        device->eid = eids[i].eid;
        break;
    }
}
device->context = urma_create_context(selected, device->eid_index);
```

**⇒ `SPDK_URMA_EID_INDEX=1` 表示「用该设备的第 2 个 EID」（索引从 0 起）；不设则默认 0（`:592`）。**

**为什么本轮固定用 E1：**

历史上同一套环境、同样参数下，**E1 比 E0 的 P50 低约 8%**（详见 §3.2），而差异已定位在 **target 侧的 `URMA completion push`（push JFC wait）**：E0 的 target 段约 88.6µs，E1 约 33.4µs。

**⇒ 但「为什么不同 EID 的完成通知效率不同」尚未查到根因（需要厂商文档），本方案不作推测，只把 EID 固定下来。**

**⇒ 硬要求：两臂必须用同一个 EID（都用 E1），否则结果不可比。**

### 2.4 关键参数推导

**stripe 只能是 128 KiB。** 约束是「能整除 4 MiB」且「不大于 4 MiB ÷ member_count」：

```text
4 MiB ÷ 22 = 190,650 字节 ≈ 186.2 KiB
```

| stripe | child 数 | 22 个 member 用得满吗 |
|---|---|---|
| 256 KiB | 16 | ❌ 只用 16 个，6 个闲置 |
| **128 KiB** | **32** | ✅ 22 个全部用上 |
| 64 KiB | 64 | ✅ 但 IO 变 64 KiB，与对照臂不可比 |

**⇒ 选 128 KiB。附带好处：child 大小正好等于 NoF chunk（131072），每个 child 只切 1 个 IO，不会二次拆细。**

**extent 取值：**

| 模式 | member_count | extent | 逻辑容量 | 余量（对 234.1 GiB） |
|---|---|---|---|---|
| RAID | 2 | 256 GiB | 512 GiB | 2.2× |
| 独立 SSD | **22** | **64 GiB** | **1,408 GiB** | 6.0× |

**⇒ extent 不同不影响 IO 行为，只影响容量上限。**

### 2.5 ⚠️ 已知的不均匀（本方案固有，不是误差）

`member` 的顺序由配额列表决定，不保证交错。若 node3 的 11 个在前、node4 的在后：

```text
32 个 child 按 stripe_index % 22 轮转：
  child 0~10   → node3（11 个）
  child 11~21  → node4（11 个）
  child 22~31  → node3（10 个）
  ─────────────────────────────
  node3 收 21 个，node4 收 11 个  ⇒ 节点层 21:11
```

**对比 RAID 模式：32 个 child 轮转分给 2 个 member ⇒ node3/node4 各 16 个，**完全均匀（16:16）**，且每 key 32 个 child 对半分。

**⇒ 这个偏差会影响结果，但它属于「独立 SSD 模式在这个 stripe 下的固有特性」。** 已确认可接受，照测，在结论里标注。

---

## 三、测试结果

### 3.1 本轮结果（**待填**）

**⚠️ 两臂的 EID 配置（必须写全，缺一不可）：**

| 臂 | **客户端 bench（node2）** | **target（node3 + node4）** |
|---|---|---|
| **RAID 模式** | `SPDK_URMA_EID_INDEX=1`（E1） | `SPDK_URMA_EID_INDEX=0`（E0，默认不设） |
| **独立 SSD 模式** | `SPDK_URMA_EID_INDEX=1`（E1） | `SPDK_URMA_EID_INDEX=0`（E0，默认不设） |

**⇒ 两臂都固定「客户端 E1 + target E0」，与 NOF-172 的 A 臂同配置。**
**⇒ 只写「target E0」或只写「客户端 E1」都不完整，本方案一律两端同时标注。**

**两臂各跑 6 轮，下表只给聚合值。逐轮原始值落盘到 `run/` 备查，不在此列表。**

| 指标（µs） | RAID 模式 | 独立 SSD 模式 |
|---|---|---|
| **Avg** | | |
| **P50** | | |
| **P90** | | |
| **P99** | | |
| **Max** | | |
| 轮数 | 6 | 6 |
| spread（Avg） | | |
| spread（P50） | | |

**配套指标（用于解释，不用于判结论）**

| 指标 | RAID 模式 | 独立 SSD 模式 |
|---|---|---|
| 每 key 子 IO 数（实测） | | |
| target W9（每 IO，µs） | | |
| `outside_us` | | |
| node3 / node4 的 IO 数 | | |
| 22 个 ns 各自的 IO 数 | | |
| etcd 增量（MiB） | | |

### 3.2 历史参照（**已降级：仅量级参考，不得用于算差异**）

> ⚠️ **2026-12-01 更新（NOF-172 实测）：** 同配置、当前环境下 A 臂 P50 = **218.48µs**，比下面的历史 230.31 快约 5% ⇒ **历史值已不成立**。
> **⇒ RAID 臂必须在本次重测，不得引用 228.61 / 230.31 作为对照。**
> **⇒ 当前有效基线（NOF-172 A 臂，60k、E1、T1、target E0、4 遍聚合）：Avg 225.80 / P50 218.48 / P90 231.24 / P99 410.69。**

**来源：`第四阶段_node234/E0_E1_关键结果_2026-11-27.md`（NOF-143）**

**条件**：60k × 4 MiB、一整块 vsegment（256 GiB/member）、**2 target**、**开 vsegment**、**E1**、**T1/batch1**、warmup 128、qpairs 4、verify false、diag 关、各 3 遍（E0/E1 交替）。

| 指标（µs） | **vsegment** | plain |
|---|---|---|
| **Avg** | **228.61** | 232.98 |
| **P50** | **230.31** | 232.93 |
| P90 | 241.61 | 240.77 |
| P99 | 368.20 | 256.10 |

**同臂 E0 / E1 对照（说明 E1 的影响）**

| 数据集 | E0 P50 | E1 P50 |
|---|---|---|
| vsegment | 250.91 | **230.31** |
| plain | 248.49 | **232.93** |

**⇒ 历史上 E1 比 E0 快约 8%（两臂一致）。所以本次用 E1，RAID 模式这一臂的 P50 大致应在 230µs 量级；若实测显著偏离，先查环境是否与 NOF-143 时不同（target 重建、UUID 变、master 重起）。**

**⇒ 历史值 spread 较大（vsegment P50 spread 9.11%、P99 spread 42.68%），当时标为「仅诊断，不进正式表」。本轮若要进正式表，轮次要够、spread 要压。**

### 3.3 判读标准（**只判整体，不归因**）

| P50 比值（独立 SSD ÷ RAID） | 结论 |
|---|---|
| **≤ 0.95×** | 去 RAID 化明显更快，有价值，后续再拆原因 |
| **0.95× ~ 1.05×** | 持平。没收益也没代价，是否采用看其他因素（故障域、调度灵活性） |
| **≥ 1.05×** | 明显更慢。先报结果，不深挖；第一嫌疑人是 §2.5 的节点不均 |

---

## 四、测试具体步骤

### 4.0 两条硬约束（2026-12-01 NOF-172 踩出来的）

| # | 约束 | 后果 |
|---|---|---|
| **1** | **master 必须在 target 之后启动** | target 重启后对运行中的 master 重跑 `nof_register` 虽返回 succeeded，但 `nof_segment_total_capacity_bytes` 恒为 **0**，客户端报 `NoF replicas requested but no NoF segments were found`。**正确顺序：停 master → 重启/重配 target → 起 master → `nof_register`** |
| **2** | **判"写完成"只看日志 `Processed N/N`，不看 metrics** | metrics 有滞后，会误判未完成并触发第二轮覆盖写 ⇒ `evicted_key_count > 0`、数据布局被改变。NOF-172 的 A 臂就因此产生 4,716 个 evicted key |

### 4.1 前置

| # | 前置 | 状态 |
|---|---|---|
| 1 | 客户端支持 nsid ≠ 1 | ✅ NOF-167 已验证 |
| 2 | target 脚本支持多 ns | ✅ 不加 `-R` 即可 |
| 3 | master + etcd + target 链路可用 | ✅ NOF-168 已恢复（etcd 健康、两 target 在线） |
| 4 | **数据量正好 60,000** | ⚠️ **NOF-168 写成了 78,240**（`--num_keys` 给了 60000 但它是每段计数，2 段×39,120 轮）⇒ **必须重写**，78,240 不得用于任何对比 |
| 5 | **vsegment 同簇重启恢复** | ⚠️ **不可用**：checkpoint 22.1 MiB > `kMaxOpLogPayloadSize=10 MiB` ⇒ `SLOT_MIGRATING`。**每次恢复只能新建 cluster**，cluster 名会累积，属正常现象 |

**⇒ 前置 3 已满足；前置 4 未满足前，不得开始本方案。**

### 4.2 RAID 模式（对照）

| 步 | 操作 | 注意 |
|---|---|---|
| 1 | 停当前 target | 会丢 RAID0 UUID，两臂都要重新注册，不混用旧 UUID |
| 2 | `./target_nvme_takeover.sh -d <11 块盘> -R 256` | strip 256 KiB |
| 3 | 核验 `nvmf_get_subsystems` 应只有 nsid 1 | |
| 4 | 注册 2 个 PSegment（node3 一个、node4 一个，各 512 GiB） | 用 master 实际绑定 IP，不用 127.0.0.1 |
| 5 | 起 master：`--vsegment_member_count=2 --vsegment_stripe_size=131072 --vsegment_member_extent_size=274877906944 --vsegment_io_alignment=4096 --vsegment_required_medium=nof`，`oplog` 关 | 必带 `MC_STORE_PARTITION_SLOT_COUNT=1`。**`stripe=131072`（128 KiB）是关键**：与独立 SSD 臂对齐，使两臂 task 数都是 32 |
| 6 | 写 60,000 keys，验 `Keys=60000` | 写前查 etcd dbSize 余量 |
| 7 | 读 6 轮，逐轮记录 | 客户端设 `SPDK_URMA_EID_INDEX=1` |

**注册命令：**

```bash
nof_register "$NQN_A" 1 <node3_ip> 4457 URMA "$MASTER" 549755813888
nof_register "$NQN_B" 1 <node4_ip> 4457 URMA "$MASTER" 549755813888
```

### 4.3 独立 SSD 模式（被测）

| 步 | 操作 | 注意 |
|---|---|---|
| 1 | 停当前 target | 同上 |
| 2 | `./target_nvme_takeover.sh -d <11 块盘>`（**不加 `-R`**） | 每盘一 ns |
| 3 | 核验 `nvmf_get_subsystems` 应看到 **nsid 1~11** | 少了说明某块盘没 attach 上 |
| 4 | 注册 **22** 个 PSegment（每节点 11 个，各 512 GiB） | 逐次打印 rc，任一失败即停 |
| 5 | 起 master：`--vsegment_member_count=22 --vsegment_stripe_size=131072 --vsegment_member_extent_size=68719476736 --vsegment_io_alignment=4096 --vsegment_required_medium=nof`，`oplog` 关 | 必带 `MC_STORE_PARTITION_SLOT_COUNT=1`；22 个 member 的 view 更大，注意 etcd 增量 |
| 6 | 核验 vsegment：`member_count=22`、`logical_capacity=1408 GiB` | 若 `Allocate` 报 `VSEGMENT_STATIC_QUOTA_INSUFFICIENT`，说明有 ns 没注册成功 |
| 7 | 写 60,000 keys，验 `Keys=60000` | `VSEGMENT_CREATING` 步长 17，需多轮补写 |
| 8 | 读 6 轮，逐轮记录 | 客户端同样 `SPDK_URMA_EID_INDEX=1` |

**注册命令（22 次）：**

```bash
for nsid in 1 2 3 4 5 6 7 8 9 10 11; do
    nof_register "$NQN_A" "$nsid" <node3_ip> 4457 URMA "$MASTER" 549755813888
done
for nsid in 1 2 3 4 5 6 7 8 9 10 11; do
    nof_register "$NQN_B" "$nsid" <node4_ip> 4457 URMA "$MASTER" 549755813888
done
```

### 4.4 执行清单

```text
[ ] 前置：恢复 master + etcd + target，读 100 keys verify 通过
[ ] RAID 模式：target -R 256 → 注册 2 段 → master(m=2, stripe=2M) → 写 60k → 读 6 轮
[ ] 独立 SSD 模式：target 不加 -R → 核验 nsid 1~11 → 注册 22 段
                   → master(m=22, stripe=128K) → 写 60k → 读 6 轮
[ ] 两臂交替至少 2 个周期
[ ] 六项配套指标全部采集
[ ] 聚合出表，spread 标注（>3% 写原因，>10% 不进表）
[ ] 结论只写「快 / 平 / 慢」，不写归因
```

---

## 五、风险与注意事项

| # | 风险 | 影响 | 应对 |
|---|---|---|---|
| 1 | **节点不均 21:11** | 独立 SSD 模式可能被 node3 拖慢 | 已确认可接受，结论里标注；若明显偏慢可后续试 `stripe=64 KiB`（64 child，node3 收 32、node4 收 32，均匀） |
| 2 | 22 个 member 的 `VSegmentView` 更大 | etcd 增量上升 | 写前查 dbSize，写后比对增量 |
| 3 | 22 次注册 / 22 次反注册 | 运维出错概率高 | 用循环，逐次检查 rc，任一失败即停 |
| 4 | 停 target 丢 RAID0 UUID | 两臂不可混用旧注册 | 每臂都重新注册 |
| 5 | 历史参照 spread 大 | 不宜直接当基线 | 只作量级参考；RAID 臂仍需实测 |
