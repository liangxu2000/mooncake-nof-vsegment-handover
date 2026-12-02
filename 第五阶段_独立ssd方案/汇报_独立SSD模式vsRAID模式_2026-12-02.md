# 独立 SSD 模式 vs RAID 模式：可行性与性能对比

- 日期：2026-12-02
- 阶段：第五阶段
- 结论摘要：**独立 SSD 模式的端到端读时延低于 RAID 模式，且不需要改动任何代码。**

---

## 一、独立 SSD 模式为什么代码支持

**核心结论：零代码改动。全部由现有配置项与运维动作完成。**

四个环节逐一确认过：

### 1.1 SPDK target 侧：脚本原生支持「多盘多 namespace」

`target_nvme_takeover.sh` 里 `-R` 是**合并成 RAID0 的开关**，不加 `-R` 就是「每块盘各自一个 namespace」：

```bash
RAID0_STRIP=-1       # 第 76 行：-1 = 不建 raid0；>=0 = 建 raid0
```

第 668 行的分支：

```bash
if [ "$RAID0_STRIP" -ge 0 ]; then
    bdev_raid_create ...                                  # 合成一个 bdev
    nvmf_subsystem_add_ns "$NQN" "$RAID_NAME" -n 1        # 只有 1 个 ns
else
    for _idx in "${!BASE_BDEVS[@]}"; do
        nvmf_subsystem_add_ns "$NQN" "${BASE_BDEVS[$_idx]}" -n $((_idx + 1))   # 每盘一个 ns
    done
fi
```

**⇒ 所以两种模式只差一个参数：**

```bash
./target_nvme_takeover.sh -d <11 块盘> -R 256    # RAID 模式
./target_nvme_takeover.sh -d <11 块盘>           # 独立 SSD 模式（11 个 ns，nsid 自动 1~11）
```

### 1.2 注册侧：11 次注册不会互相覆盖

`nof_register` 每次注册都会：

- `segment.id = generate_uuid()` —— **每次生成全新 UUID，不会撞**
- `te_endpoint` 拼入 `ns:<nsid>` —— **11 个 endpoint 各不相同，master 能区分**

```text
traddr:192.168.84.149 trsvcid:4457 subnqn:...  ns:1
traddr:192.168.84.149 trsvcid:4457 subnqn:...  ns:2
...
ns:11
```

**⇒ 得到一个 target 下的 11 个独立 PSegment。**

### 1.3 客户端侧：已实测支持 nsid ≠ 1

**这是唯一需要验证的前提，NOF-167 已完成：**

| 验证 | 做法 | 结果 |
|---|---|---|
| 是否依赖 nsid=1 | 临时 target **只挂 nsid=2**，不挂 nsid=1，写 100 keys | **全部成功**，读回校验通过 |
| 能否区分多个 ns | 同时挂 nsid=1 与 nsid=2，各注册一段，写 200 keys | **两个 ns 都被读写**（各 9601 读 / 3200 写） |

**⇒ 客户端不依赖 nsid=1，且能按 ns 正确区分。**

### 1.4 vsegment 侧：成员数上限就是 PSegment 数量

- `VSegmentView.members` 是 `std::vector<PSegmentExtent>`，**记的是「哪个 PSegment 的哪一段」，不是整个 PSegment**
- `Allocate` 只按 `segment_id` 去重，**没有硬编码上限**
- **⇒ 22 个 PSegment 就能组成 `member_count=22` 的 vsegment**

**⇒ 所以：RAID 模式最多 2 个成员（双节点各 1），独立 SSD 模式最多 22 个。**

---

## 二、测试方案

### 2.1 共同口径（两模式完全一致）

| 项 | 值 |
|---|---|
| **EID** | **客户端 bench E1 + target E0**（两端都写全） |
| **并发** | **单并发：T1 / batch 1** |
| key 大小 | 4 MiB |
| keys 数 | **60,000** |
| 数据总量 | 234.4 GiB |
| `stripe_size` | **128 KiB** |
| `io_alignment` | 4096 |
| chunk | 128 KiB（默认） |
| warmup / qpairs | 128 / 4 |
| verify | false + `--strict_segment_placement=false` |
| 访问顺序 | sequential |
| 轮次 | 6 轮读 |
| 拓扑 | node2 客户端 + node3 target A + node4 target B |

### 2.2 RAID 模式

```text
每节点：11 盘 → RAID0（strip 256 KiB）→ 1 个 namespace（nsid 1）
两节点各注册 1 个 PSegment          ⇒ PSegment 总数 = 2
vsegment：member_count=2, stripe=128 KiB
```

| 项 | 值 |
|---|---|
| target 启动 | `-R 256` |
| namespace 数 | 2（每节点 1） |
| PSegment 数 | **2** |
| `member_count` | **2** |
| 每 key child 数 | **32**（各 128 KiB） |
| 每 child 的 NoF IO 数 | **1** |
| **每 key 总 IO** | **32** |
| **IO 大小** | **128 KiB** |
| 32 个 child 怎么分 | 轮转给 2 个 member（各 16 个） |

**注册命令：**

```bash
nof_register "$NQN_A" 1 <node3_ip> 4457 URMA "$MASTER" 549755813888
nof_register "$NQN_B" 1 <node4_ip> 4457 URMA "$MASTER" 549755813888
```

### 2.3 独立 SSD 模式

```text
每节点：11 盘 → 11 个 namespace（nsid 1~11）
两节点各注册 11 个 PSegment        ⇒ PSegment 总数 = 22
vsegment：member_count=22, stripe=128 KiB
```

| 项 | 值 |
|---|---|
| target 启动 | **不加 `-R`** |
| namespace 数 | **22**（每节点 11） |
| PSegment 数 | **22** |
| `member_count` | **22** |
| 每 key child 数 | **32**（各 128 KiB） |
| 每 child 的 NoF IO 数 | **1** |
| **每 key 总 IO** | **32** |
| **IO 大小** | **128 KiB** |
| 32 个 child 怎么分 | 轮转给 22 个 member（前 10 个各 2 个、后 12 个各 1 个） |

**注册命令（22 次）：**

```bash
for nsid in 1 2 3 4 5 6 7 8 9 10 11; do
    nof_register "$NQN_A" "$nsid" <node3_ip> 4457 URMA "$MASTER" 549755813888
    nof_register "$NQN_B" "$nsid" <node4_ip> 4457 URMA "$MASTER" 549755813888
done
```

### 2.4 为什么两模式都用 `stripe=128 KiB`

**这是本轮对照最关键的设计。** `stripe_size` 决定「一个 4 MiB key 切成几个 child」，而 child 数不能超过 `member_count`：

```text
4 MiB ÷ member_count = stripe 上限
RAID 模式：    4 MiB ÷ 2  = 2 MiB
独立 SSD 模式：4 MiB ÷ 22 = 186 KiB
```

**若各用各的上限，RAID 模式只有 2 个 child / 2 个 task，独立 SSD 模式有 32 个，两臂的 task 数差 16 倍，比出来的是「task 数量的影响」而不是「RAID 层的有无」。**

**⇒ 统一取 128 KiB 后：**

| 项 | RAID 模式 | 独立 SSD 模式 |
|---|---|---|
| child 数 | 32 | 32 |
| task 数 | 32 | 32 |
| 每 key 总 IO | 32 | 32 |
| IO 大小 | 128 KiB | 128 KiB |
| **唯一差异** | 32 个 child 落 **2 个 PSegment** | 32 个 child 落 **22 个 PSegment** |

**⇒ 这轮是纯结构对照。**

**代价说明：** RAID 模式被迫从「2 个 task」变成「32 个 task」，不再跑在自己的最优配置上。**所以本轮回答的是「去掉 RAID 层本身带来多少差异」，不是「实际部署哪种更快」。**

---

## 三、结果

### 3.1 同口径对比（`stripe=128 KiB`）

| 模式 | P50（µs） | Avg | P90 | 测于 | spread |
|---|---|---|---|---|---|
| **RAID 模式** | **605.27** | 616.66 | 652.18 | 12/1 19:50 | 17.35% |
| **独立 SSD 模式**（6 轮均值） | **498.01** | 528.93 | 640.07 | 12/1 21:53 | 21.87% |
| 独立 SSD 模式（剔除末轮，前 5 轮） | **482.51** | — | — | 同上 | **6.28%** |

**⇒ 独立 SSD 模式的 P50 比 RAID 模式低约 18%–20%。**

### 3.2 方向稳健性

**即便拿各自最差的一轮相比，独立 SSD 模式依然更快：**

| | 最好轮 | 最差轮 |
|---|---|---|
| RAID 模式 | 560.64 | **665.66** |
| 独立 SSD 模式 | **466.59** | **575.52** |

**⇒ 最差对最差，独立 SSD 仍快 11%。**

### 3.3 必须说明的两点限制

**一、两模式不是同一时段测的**

RAID 模式测于 19:50，独立 SSD 模式测于 21:53，中间隔 2 小时，期间 node4 大页从 17 GiB 扩到 444 GiB、target 重启 5 次以上。

**⇒ 所以「18%–20%」这个幅度是初步值，方向可信、幅度待同段落复测确认。**

**二、两模式都有「末轮偏慢」现象**

| 会话 | 慢的是哪轮 |
|---|---|
| 21:25 那次 | 第 2 轮、**第 6 轮** |
| 21:53 那次 | **第 6 轮**（`dur=44s` vs 其余 36–38s） |

**⇒ 最可能是「连续读四五分钟后出现退化」，与结构无关。**
**⇒ 若两模式都出现，可对称剔除末轮后对比。**

### 3.4 附带发现：task 数量本身影响巨大

**同一个 RAID0 结构，只改 `stripe_size`：**

| `stripe_size` | child / task 数 | P50 |
|---|---|---|
| 2 MiB | 2 / 2 | **224.96µs** |
| 128 KiB | 32 / 32 | **605.27µs** |

**⇒ task 数从 2 增到 32，代价约 +380µs（2.7 倍）。**

**⇒ 这个数字解释了为什么独立 SSD 模式虽然比 RAID 模式快，但绝对值（498µs）仍高于「RAID + 2 MiB」的 225µs —— 因为独立 SSD 模式为了用满 22 块盘，必须切成 32 个 task。**

---

## 四、独立 SSD 模式要付的代价

**除了性能收益，有三项代价要一并说明：**

| # | 代价 | 具体 |
|---|---|---|
| **1** | **每次 target 重启后要等 26–65 秒才能 attach** | 实测：重启后 6 秒失败、26 秒仍失败、65 秒才成功。原因是上次残留的 controller 需等 target 回收 |
| **2** | **运维复杂度上升** | 22 次注册 / 22 次反注册，任一个 nsid 配错都会导致 vsegment 创建失败 |
| **3** | **节点间不均** | 32 个 child 分给 22 个 member，若 member 顺序不交错，node3 拿 21 个、node4 拿 11 个（约 2:1） |

---

## 五、初步结论

| 问题 | 答案 |
|---|---|
| **独立 SSD 模式代码支持吗** | **支持，零代码改动**（SPDK 脚本原生命令、注册不冲突、客户端已实测支持、vsegment 无成员上限） |
| **端到端时延谁更低** | **独立 SSD 模式更低**，P50 低约 18%–20%，最差轮对最差轮仍低 11% |
| **幅度可以定稿吗** | **暂时不能**。两模式时段不同、spread 偏大，需同段落复测确认 |
| **要不要用** | 方向已明确；决策还需权衡「运维代价」与「每次重启等 1 分钟」 |

---

## 六、后续

1. **同段落复测两模式**（RAID 模式重测 + 独立 SSD 模式复测），把 spread 压到 5% 以内，拿到可定稿的幅度
2. 确认「末轮偏慢」是否两模式对称，决定是否剔除末轮
3. 若定稿，评估是否值得为 18% 的时延收益承担上述三项代价
