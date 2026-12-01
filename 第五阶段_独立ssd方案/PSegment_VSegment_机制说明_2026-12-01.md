# PSegment 与 VSegment 机制说明

- 日期：2026-12-01
- 适用：Mooncake NoF VSegment 第四阶段（node2/3/4 双 target）
- 源码基准：`be10be29`（`LeeJace993/Mooncake` @ `mooncake-vesegment`，2026-11-17）
- 本地源码树：`D:\mooncake-spdk-gap\_ref\Mooncake_be10be29`

---

## 0. 一句话

**PSegment 是「有实体、有地址、会坏」的那一层；VSegment 是「没实体、只有一张表、负责把逻辑地址翻译成物理地址」的那一层。**

---

## 1. 四层结构：从盘到逻辑卷

```text
┌──────────────────────────────────────────────────────┐
│ 物理层：11 × 7.68 TB NVMe，一共 76.85 TiB              │
│   系统/SPDK 的事，Mooncake 完全不知道                    │
└──────────────────────────┬───────────────────────────┘
                           │ SPDK bdev RAID0（strip 256 KiB）
                           ▼
┌──────────────────────────────────────────────────────┐
│ target：nvmf_tgt 进程，把盘组暴露成一个 NVMe namespace  │
│   NQN + nsid=1 + traddr:4457                          │
│   ⇒ 「target」是一个服务进程，不是一块空间                │
└──────────────────────────┬───────────────────────────┘
                           │ nof_register 注册
                           ▼
┌──────────────────────────────────────────────────────┐
│ PSegment：Mooncake 侧的一条记账                          │
│   etcd: /cvm/<namespace>/segments/<segment_id>        │
│   容量由注册时传入的 size_bytes 决定（我们传 512 GiB）    │
└──────────────────────────┬───────────────────────────┘
                           │ PartitionQuotaPlanner 按策略切配额
                           ▼
┌──────────────────────────────────────────────────────┐
│ VSegment：逻辑卷，没有物理实体                            │
│   只是一张成员表 VSegmentView（存在 etcd，随元数据下发）  │
│   member_count 个 PSegment 上各取一段，按 stripe 轮转    │
└──────────────────────────────────────────────────────┘
```

---

## 1.1 精确表述：配额与 extent 是**两次**切割

上面 §1 的四层图是粗略的。精确地说，从 PSegment 到 VSegment 中间还有一层「配额」：

```text
PSegment（512 GiB）
   │
   │  ① PartitionQuotaPlanner 按策略切
   ▼
PartitionQuota（配额）—— 比如 512 GiB 全给这个 Partition
   │                     也可能切给多个 Partition 各一段
   │
   │  ② VSegment 创建时 Allocate 再切
   ▼
PSegmentExtent（256 GiB）—— 这才是 member
   │
   │  ③ member_count 个 extent 组合
   ▼
VSegmentView（逻辑 512 GiB）
```

**数据结构上印证这一点**（`vsegment.h:18-27`、`vsegment.h:99-109`）：

```cpp
struct VSegmentView {
    std::vector<PSegmentExtent> members;   // ← 成员是「extent」，不是「PSegment」
};

struct PSegmentExtent {
    std::string segment_id;   // 指向哪个 PSegment
    uint64_t base_offset;     // 在那上面的起点
    uint64_t length;          // 多长（= member_extent_size）
};
```

**⇒ VSegment 记的是「哪个 PSegment 的哪一段」，不是「哪个 PSegment」。**

### 为什么这个区别重要

**一个 PSegment 可以被多个 VSegment 共用** —— 每个 VSegment 只拿走它的一段，互不重叠。

**当前环境实例：**

| | PSegment A | PSegment B |
|---|---|---|
| 总容量 | 512 GiB | 512 GiB |
| 被 VSegment 1 拿走 | **256 GiB（`[0, 256)`）** | **256 GiB（`[0, 256)`）** |
| 剩余（留给 VSegment 2） | 256 GiB | 256 GiB |

**⇒ 如果真是「VSegment 由整个 PSegment 组成」，一个 PSegment 就只能属于一个 VSegment，剩下的 256 GiB 无法利用。**

**所以准确的表述是：多个 `PSegmentExtent` 构成一个 VSegment，每个 extent 是某个 PSegment 上被切出来的一段。**

---

## 2. `nof_register`：注册的确切语义

### 2.1 命令行

`mooncake-store/src/nof_register.cpp`（全文 25 行）的用法：

```text
Usage: nof_register <nqn> <nsid> <traddr> <trsvcid> <trtype> <master_addr> [size_bytes]
```

### 2.2 参数逐个解释

| 参数 | 含义 | 本环境取值 |
|---|---|---|
| `nqn` | NVMe Qualified Name，target 的标识 | `...urma-gpu-test-node3` / `...urma-gpu-test` |
| `nsid` | namespace ID | `1` |
| `traddr` | transport address，target 的 IP | node3 / node4 地址 |
| `trsvcid` | transport service ID，端口 | `4457` |
| `trtype` | transport type | URMA |
| **`master_addr`** | **向谁注册：Mooncake master 地址** | **`node4:50056`** |
| **`size_bytes`** | **注册多少字节：从盘组里取多大一段** | **512 GiB** |

**⇒ 两个关键参数：`master_addr` 决定「向谁注册」，`size_bytes` 决定「注册多少」。**

### 2.3 落到哪里

master 收到注册后，写入 etcd：

```text
/cvm/<namespace>/segments/<segment_id>              ← 段描述
/cvm/<namespace>/snapshot/<master_id>/segments/...  ← master 快照视图
```

（键定义见 `include/cvm/cvm_keys.h:82-100`）

**⇒ Mooncake 只认这条记录，不会去问 SPDK「盘到底多大」。**

### 2.4 ⚠️ `base` 硬编码为 0

`nof_register.cpp` 里：

```cpp
uintptr_t base = 0;
size_t size = (argc >= 8) ? std::stoull(argv[7]) : 0;
```

**⇒ 注册的永远是「盘组从 0 开始的前 `size_bytes` 字节」。**

**坑：同一个 target 注册两次，会得到两个「都从 0 开始」的 PSegment，物理上重叠。**

**⇒ 现在每个 target 只注册一次，没问题。若将来要把一个 target 切成两段做成两个 PSegment，这个工具做不到，需要先把 `base` 变成参数并确认 `NoFRegisterClient::set_register` 的 `base` 用法。**

---

## 3. PSegment 与 VSegment 的本质区别

### 3.1 对照表

| | **PSegment** | **VSegment** |
|---|---|---|
| 有物理实体吗 | **有** —— target 上真占着 512 GiB | **没有**，只是一张成员表 |
| 地址从哪算 | 盘内物理偏移 | 逻辑偏移，靠条带映射 |
| 谁创建 | `nof_register`（运维动作） | master 的 `PartitionQuotaAllocator::Allocate` |
| 数量 | 2 个（A、B） | 1 个（60k 只用一个卷） |
| 生命周期 | 挂载 / 卸载 | PREPARING → ACTIVE → DRAINING → RETIRED |
| 挂了会怎样 | 整个 target 的数据没了 | 只丢一半（另一半在另一个 PSegment） |
| 数据结构 | `PSegmentGeometry` | `VSegmentView` |

### 3.2 VSegment 是什么：一张表

```text
VSegmentView（存在 etcd，随元数据返回给客户端）
├─ vsegment_id       = ...
├─ partition_id      = ...
├─ stripe_size       = 2 MiB
├─ logical_capacity  = 512 GiB
├─ mapping_algorithm = ROUND_ROBIN（目前唯一）
├─ members[0] = { segment_id: A, base_offset: X, length: 256 GiB }
├─ members[1] = { segment_id: B, base_offset: Y, length: 256 GiB }
└─ checksum          = ...
```

**⇒ 这张表随元数据一起返回客户端，客户端拿到后自己算物理地址，不再问 master。**

**⇒ 这就是读路径里多出来那一段 `vsegment_resolve_us` 的来源（见 `打点拆解_总览_2026-11-28.md`）。**

### 3.3 映射公式

`vsegment_runtime.cpp:327` `ResolveTransfer` 里，对每个逻辑位置：

```text
stripe_index    = floor(logical_offset / stripe_size)
member_index    = stripe_index % member_count
member_round    = floor(stripe_index / member_count)
physical_offset = member.base_offset
                + member_round × stripe_size
                + (logical_offset % stripe_size)
```

**⇒ 纯轮转（`MappingAlgorithm::ROUND_ROBIN`），没有哈希、没有加权。**

### 3.4 硬约束：每个 PSegment 最多贡献一个 member

`vsegment.cpp:419` `PartitionQuotaAllocator::Allocate` 里：

```cpp
std::set<std::string> visited_segments;
for (const auto& quota : config->second.quotas) {
    if (!visited_segments.insert(quota.segment_id).second) continue;  // ← 去重
    ...
    candidates.push_back({quota.segment_id, ...});
    if (candidates.size() == profile.member_count) break;
}
```

**⇒ 同一个 `segment_id` 只会被选中一次。**

**这个约束带来三个后果：**

| 后果 | 说明 |
|---|---|
| **故障隔离** | 一台 target 挂了只丢一半数据，不会整卷消失 |
| **天然并行** | 成员天然分属不同 target，读写自动分散，不需要调度技巧 |
| **member_count 上限 = PSegment 数量** | 只有一个 PSegment 时，`member_count` 只能是 1 |

**⇒ 第三条最关键：单 PSegment 时条带退化成「整块放一处」，vsegment 相对普通段的优势完全消失。**

---

## 4. 本环境的实际参数

### 4.1 硬件与注册

| 项 | node3 · target A | node4 · target B |
|---|---|---|
| 盘 | 11 × 7.68 TB NVMe | 同 |
| RAID0 容量 | **76.85 TiB** | 同 |
| RAID0 strip | **256 KiB** | 同 |
| 暴露方式 | nsid1，端口 4457 | 同 |
| **注册为 PSegment** | **512 GiB** | **512 GiB** |

### 4.2 容量换算

| 层 | 容量 |
|---|---|
| PSegment A | 512 GiB |
| PSegment B | 512 GiB |
| VSegment 从 A 取 | 256 GiB（member 0） |
| VSegment 从 B 取 | 256 GiB（member 1） |
| **VSegment 逻辑总量** | **512 GiB**（= extent × member_count） |
| **60k keys 实际占用** | **234.1 GiB**（251,368,833,024 B，约 46%） |

**⇒ 每个 PSegment 还剩 256 GiB 未分配，可以再给别的 VSegment。**

**⚠️ 关于 `extent` 的一个常见误解：`extent` 是「每个 member 在 PSegment 上占多长」，不是节点内存（DRAM）。** 它是从 NoF segment 的物理空间里切出来的一段，落在盘上，不在内存里。

### 4.3 卷满了会怎样（三层）

写入时如果需要更多逻辑空间，会依次撞到三道门：

```text
写请求
  │
  ├─ ① 当前 VSegment 还有空间？
  │     ReservePut → logical_allocator->Reserve(length)
  │     够 ⇒ 分配成功，正常写
  │     不够 ↓
  │
  ├─ ② Partition 配额还够建新卷？
  │     调 RequestCreate(profile)
  │     ├─ 第一次调用返回 VSEGMENT_CREATING + retry_after_ms=25
  │     │   ⇒ 建卷是【异步】的，调用方必须等 25ms 后重试
  │     └─ 重试到建好 ⇒ 在新卷上分配
  │     配额不够 ↓
  │
  └─ ③ 返回 VSEGMENT_STATIC_QUOTA_INSUFFICIENT
        写入彻底失败，必须扩配额或重新注册更大的 PSegment
```

| 层 | 触发条件 | 返回 | 恢复方式 |
|---|---|---|---|
| **① 卷内满** | 卷逻辑空间用完 | Reserve 失败 | 换卷 / 建新卷 |
| **② 建卷中** | 正在异步创建 | **`VSEGMENT_CREATING` + `retry_after_ms=25`** | **等 25ms 重试** |
| **③ 配额满** | 所有 PSegment 的配额都用完 | `VSEGMENT_STATIC_QUOTA_INSUFFICIENT` | 扩配额 / 重新注册 PSegment |

**⇒ 历史那个「每 17 个 key 撞一次 `VSEGMENT_CREATING`」就出在第 ②层：** 当时 extent=64 MiB，每卷只容 16 个 4 MiB key，第 17 个要建新卷；而建卷是异步的，第一批调用必然返回 `VSEGMENT_CREATING`。**bench 的 writer 不处理这个可重试状态，于是那个 key 就丢了，必须补写。**

**⇒ 现在 extent=256 GiB，单卷容 65,536 个 key，60k 一次装下，所以这个坑不再出现。**

**本环境当前的余量：**

| 项 | 数值 |
|---|---|
| VSegment 逻辑容量 | 512 GiB |
| 已用（60k keys） | 234.1 GiB（45.7%） |
| 卷内还能装 | 约 277.9 GiB ≈ 71,000 个 key |
| 卷满后还能再建一卷 | 是（每个 PSegment 还剩 256 GiB） |
| 两卷合计上限 | 1,024 GiB 逻辑 ≈ 262,000 个 key |
| 到上限后 | `VSEGMENT_STATIC_QUOTA_INSUFFICIENT` |
| 但盘还有 | **76.3 TiB 未注册**，可重新注册更大的 PSegment |

### 4.4 新卷落在哪一段：分配器的切法

**结论先说：512 GiB 的 PSegment 切两个 256 GiB 的 extent，第一个占 `[0, 256 GiB)`，第二个占 `[256, 512 GiB)`。**

**分配成功后的扣减代码**（`vsegment.cpp:498-506`）：

```cpp
view.members.push_back({candidate.segment, range.offset, profile.member_extent_size});
range.offset += profile.member_extent_size;   // 起点往后推
range.length -= profile.member_extent_size;   // 剩余减少
if (range.length == 0) ranges.erase(ranges.begin() + candidate.range_index);
```

**⇒ 就是从空闲区间的**头部**切一刀，切完把起点推后。**

**两次分配的实际结果：**

| | 第一次（空闲 = `[{offset:0, length:512GiB}]`） | 第二次（空闲 = `[{offset:256GiB, length:256GiB}]`） |
|---|---|---|
| PSegment A 切出 | `[0, 256 GiB)` | `[256, 512 GiB)` |
| 剩余空闲 | `[256, 512 GiB)` | 空（length 归零，条目删除） |
| PSegment B 切出 | `[0, 256 GiB)` | `[256, 512 GiB)` |
| 剩余空闲 | `[256, 512 GiB)` | 空 |

**⇒ 两个 PSegment 对称推进，第二个卷正好接在后面。**

```text
PSegment A（512 GiB）
[==== VSegment 1 ====][==== VSegment 2 ====]
 0                  256                    512 GiB

PSegment B（512 GiB）
[==== VSegment 1 ====][==== VSegment 2 ====]
 0                  256                    512 GiB
```

**⚠️ 例外：这是 first-fit，不是「永远往后追加」。**

选区间的代码（`vsegment.cpp:433-437`）找的是**第一个长度足够的空闲区间**：

```cpp
auto range = std::find_if(ranges.begin(), ranges.end(), [&](const auto& r) {
    return r.length >= profile.member_extent_size;
});
```

**⇒ 如果中间的卷退役释放了空间，新卷会优先填那个空洞，不排在最后。**

例：卷 1 退役后空闲变成 `[{offset:0, length:256GiB}]`，下一个新卷拿到 `[0, 256)`，**复用卷 1 的位置**。

**⇒ `Release` 会把区间加回空闲表并与相邻区间合并（`InsertAndMerge`），所以不会越切越碎。**

### 4.5 一个 4 MiB key 的下坠

```text
4 MiB key（逻辑）
├─ stripe 0 → member 0 → PSegment A（node3）
│    └─ NoF chunk 128 KiB → 16 个子 IO
│         └─ RAID0 strip 256 KiB → 落 node3 的某块盘
└─ stripe 1 → member 1 → PSegment B（node4）
     └─ NoF chunk 128 KiB → 16 个子 IO
          └─ RAID0 strip 256 KiB → 落 node4 的某块盘
```

详细三层参数见：`../第三阶段 node2&4/条带与分块三层参数说明.md`

---

## 5. 源码位置

| 内容 | 位置（`be10be29`） |
|---|---|
| `nof_register` 命令行入口 | `mooncake-store/src/nof_register.cpp`（全文 25 行） |
| CVM etcd 键定义 | `mooncake-store/include/cvm/cvm_keys.h:82-100` |
| `PSegmentExtent` 定义 | `mooncake-store/include/vsegment/vsegment.h:18-27` |
| `PSegmentGeometry` 定义 | `mooncake-store/include/vsegment/vsegment.h:62-77` |
| `VSegmentView` 定义 | `mooncake-store/include/vsegment/vsegment.h:99-109` |
| 成员分配与去重 | `mooncake-store/src/vsegment/vsegment.cpp:419` 起 |
| 条带映射 `ResolveTransfer` | `mooncake-store/src/vsegment/vsegment_runtime.cpp:327` 起 |
| 配额规划 | `mooncake-store/src/vsegment/partition_quota_planner.cpp` |
| 客户端 resolve 打点 | `mooncake-store/src/client_service.cpp:2256` 附近 |

---

## 6. 常见误解

**误解 1：`nof_register` 注册的是 target。**

不是。target 是那边的 SPDK 进程，不参与注册；注册的是 Mooncake 侧的一条记账，即 PSegment。

**误解 2：PSegment 的容量等于盘组容量。**

不是。盘组 76.85 TiB，但只注册了 512 GiB，余下 76.3 TiB 对 Mooncake 不存在。

**误解 3：`member_count=2` 是两个副本。**

不是。是条带 —— 每个 target 存一半，总占用仍等于 key 大小。副本是 `replica_num`，语义不同。

**误解 4：VSegment 在盘上占空间。**

不是。VSegment 只是一张表；实际占空间的是 PSegment 上被切走的那几段 extent。

**误解 5：只有一个 target 也能享受条带好处。**

不能。`member_count` 受 PSegment 数量限制，单 PSegment 时只能为 1，条带退化成整块放置。
