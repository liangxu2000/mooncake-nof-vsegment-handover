# GDR 项目优化点整理

- 日期：2026-12-07
- 来源：`D:\gds性能` 之前的 GDR / GPU Direct 工作
- 目标：把“怎么做的、改了什么代码/环境、打了什么补丁、达到什么效果”整理成一份可追溯文档
- 结论：**唯一需要提交到代码仓的是 E3-CK（Mooncake，+15 行，PR #3）**；其余是实验、运行时配置或环境操作。

---

## 0. 一句话总结

GDR 项目围绕 **NoF 读直接写 GPU 显存（GDS/GDR 直写）** 做了 bring-up、测试和调优：

- 直写路径本身由 Yida v3 的 NoF GPU Direct 提供，目标分支已有；
- 项目发现 PyTorch/VMM 显存指针在 `NofCudaPin` 注册时 ctx=NULL，导致 `-EIO`，写了 **E3-CK** 修复；
- 另外做了 copy/UB 调优、盘组/NUMA 对齐、HBM 锁频、BAR1 扩容等实验/环境工作；
- 只有 E3-CK 是“目标分支还没有、可直接合并”的生产代码。

---

## 1. 术语

| 术语 | 含义 |
|---|---|
| **GDR / GDS 直写** | NoF 读的数据从 SSD 直接写进 GPU 显存，跳过 host staging 和 `cudaMemcpy H2D`。 |
| **staging** | 远端数据先落到 host buffer，再 `cudaMemcpy` 到 HBM。b/d 场景走这条路。 |
| **VMM 显存** | `cuMemCreate + cuMemMap` 分配的显存（PyTorch caching allocator 等）。指针没有 per-pointer context 簿记。 |
| **E3-CK** | `NofCudaPin` 的 VMM context 回退修复；本任务唯一提交的生产代码。 |
| **基线** | 目标分支 `mooncake-vesegment @ 7010f12` 里已有的代码；GDR 直写路径已在其中。 |

---

## 2. 优化点总表（按时间顺序）

| 时间 | 优化点 | 类型 / 改动 | 效果 | 提交 |
|---|---|---|---|---|
| 2026-10-30 | **Copy 优化（E3-N）** | 代码实验：3 文件 +34 行；`MC_UB_STAGING_POOL_PIN=1` 时对 client buffer 池和 UB staging 池 `cudaHostRegister` | copy 414/415→**336µs**；b 1/1 660→568，d 1/1 773→681；16/16 +19.6%/+25.1% | **否**（实验；client 池缺 unregister） |
| 2026-10-30~31 | **UB 优化** | 运行时参数：`MC_SLICE_SIZE` 64K→1M/4M；1/1 `MC_STORE_UB_POLL_SLEEP_US=0`，16/16 保留 50 | UB 180→**94.7µs**；b 1/1 656→484；16/16 4MB 10.97、8MB 11.37 GiB/s | **否**（参数/配置，不是代码） |
| 2026-11-03 | **异步 staging 原型（E3-AK）** | 代码实验：4 文件；2×2MiB 拆分 + 异步 staging | transport +46%，净 −2.5µs，P90/P99 变差 | **否**（已否决） |
| 2026-11-12 | **盘组/NUMA 对齐 + strip128** | 环境/RAID/target 配置：5 盘全 N0、RAID0 strip128、target 内存/NIC 对齐 | d 1/1 transfer 336.8→**181.9µs**；strip 单独占 42–47µs | **否**（环境） |
| 2026-11-12 | **NoF/GDS 直写 VMM 回退（E3-CK）** | **生产代码：1 文件 +15 行**；`nof_memory_domain.cpp` `NofCudaPin` | 让 c（NoF+GDS）在 VMM 显存上注册成功；703,904 次 GPU I/O、staged_bytes=0、failures=0 | **是 → Mooncake PR #3** |
| 2026-11-12/16 | **HBM 锁频** | 环境命令：`nvidia-smi -pm 1` + `-lmc 10501` | 防 GDR DMA 不走 SM 导致 17s 后 HBM 10251→405MHz；a 1/1 610.81→257.21，c 707.85→317.29 | **否**（环境） |
| 2026-11-16 | **BAR1 32G** | 环境 + 辅助内核模块：`pci_unpreserve.ko`、`resource1_resize` 0/15、重载 nvidia/bridge | BAR1 256M→32G；16/16 的 1088MiB peer 注册才能成功；不做 err 2048 | **否**（环境） |

---

## 3. 逐项说明

### 3.1 Copy 优化（E3-N）

**问题**

b/d 走 staging：`远端数据 → host staging buffer（pageable）→ cudaMemcpy H2D → HBM`。pageable 每次 copy 都要 pin/unpin，copy 段 414/415µs。

**做法**

- `MC_UB_STAGING_POOL_PIN=1` 时，对 2 GiB client buffer 池和 UB staging 池提前 `cudaHostRegister(..., cudaHostRegisterPortable)`；
- 让 `cudaMemcpy H2D` 走 pinned 路径，不再每次 pin/unpin；
- 3 文件 +34 行：
  - `mooncake-store/src/real_client.cpp` +18
  - `mooncake-transfer-engine/include/transport/kunpeng_transport/ub_transport.h` +1
  - `mooncake-transfer-engine/src/transport/kunpeng_transport/ub_transport.cpp` +15

**效果**

| 点 | 未 pin | pin 2 GiB | 变化 |
|---|---:|---:|---:|
| b copy 段 | 411µs | **336µs** | −18.3% |
| d copy 段 | 415µs | **336µs** | −19.0% |
| b 1/1 | 660.2µs | **567.9µs** | −14.0% |
| d 1/1 | 773.2µs | **681.3µs** | −11.9% |
| b 16/16 | 8.355 GiB/s | **9.990** | +19.6% |
| d 16/16 | 9.095 GiB/s | **11.380** | +25.1% |

**为什么没提交**

- 实验补丁，默认关闭；正式交付表未改；
- client buffer 池做了 `cudaHostRegister`，但**没有配对的 `cudaHostUnregister`**，上生产会泄漏 pinned memory；
- 2 GiB 常驻 pin 的生产影响未评估；
- 基于 `d371e22`，目标 `mooncake-vesegment` 代码不同，需要 port + 回归。

**产品化需要**

补 client 池 unregister、决定默认开关、port 到目标分支、回归 b/d 1/1 与 16/16，再单独开 PR。

---

### 3.2 UB 优化

**问题**

UB 段 180µs = submit 27 + wait 153；完成等待默认 `spin50/sleep50`，完成发现被睡眠量化掉约 67µs。

**做法（运行时参数，不是代码）**

- `MC_SLICE_SIZE` 64K→1M/4M；
- 1/1 用 `MC_STORE_UB_POLL_SLEEP_US=0`；16/16 保留默认 50；
- 最终方案 A：1/1 1M+sleep0；1/16、16/1、16/16 1M+sleep50。

**效果**

- UB 180→**94.7µs**；
- b 1/1 656→**484µs**；
- b 16/16 4MB 8.62→**10.97 GiB/s**；8MB 9.43→**11.37 GiB/s**；
- 16/16 busy poll 吞吐不变、CPU 6.5→16.8/18.9 核，所以高并发保留 sleep50；
- d 不受 slice 影响（NoF 路径不消费 `MC_SLICE_SIZE`）。

**为什么没提交**

- 是运行时环境变量/配置，不是源码补丁；
- 按并发取值，没有一个默认值同时适合 1/1 和 16/16；
- 要产品化需改默认值或加自动调优逻辑，并做全表回归。

---

### 3.3 异步 staging 原型（E3-AK）

**做法**

- 2×2 MiB 拆分 + 异步 staging，4 文件改动。

**效果**

- transport 296.7→434.6µs（+46%）；
- 净 −2.5µs，P90/P99 变差；
- 命中停止判据，测试侧已回退。

**结论**

已否决，不进入生产。

---

### 3.4 盘组 / NUMA 对齐 + strip128

**做法**

- node3 target：5 盘全 N0、RAID0 strip128、target 内存/NIC 对齐；
- 目标是把 c/d 的 transfer 段拆开：盘 socket、target 内存 NUMA、NIC IODie、reactor NUMA、strip。

**效果**

- d 1/1 transfer 336.8→**181.9µs**；
- strip 单独占 **42–47µs**；
- 盘/NUMA/strip 未完全拆开；“相对位置测试”E3-DJ 只是设计，未见结果目录。

**结论**

环境/RAID/target 配置，不是源码；`NUMA 盘组单独解决 transfer gap` 的说法应改成“全 N0 盘组 + strip128 的组合结果”。

---

### 3.5 NoF/GDS 直写 VMM 回退（E3-CK）

**问题**

c（NoF + GDS 直写）在 VMM 显存上注册失败：

- `cuPointerGetAttribute(CU_POINTER_ATTRIBUTE_CONTEXT)` 返回 `CUDA_SUCCESS`，但 `ctx == NULL`；
- 原代码返回 `-EIO`，GDR 直写走不通。

**做法**

- `NofCudaPin` 在 `rc == CUDA_SUCCESS && ctx == nullptr` 时回退 `cuCtxGetCurrent(&ctx)`；
- 拿到当前 context 后继续 `cuMemGetAddressRange` 和 peermem 注册；
- 普通 `cuMemAlloc` 指针 ctx 非空，不走这个分支；
- 1 文件 +15 行：`mooncake-store/src/spdk/nof_memory_domain.cpp`。

**效果**

- c 场景 703,904 次 GPU I/O；
- `staged_bytes=0`、`peer_memory=1`、`failures=0`；
- 真正 GDS 直写；
- c 1/1 从注册失败变为可用；最新干净批次 c 317.29µs，d 448.79µs（直写少约 131µs）。

**归因边界**

- c 的时延改善是 **E3-CK + HBM 锁频**共同结果；
- E3-CK 只负责“让直写能注册成功”；
- 不要把 c 的全部时延收益都归给 E3-CK。

**提交**

- PR #3：https://github.com/LeeJace993/Mooncake/pull/3
- 目标：`mooncake-vesegment`
- 状态：OPEN / MERGEABLE，+15/−0，1 file。

---

### 3.6 HBM 锁频

**问题**

GDR DMA 不经过 SM，`nvidia-smi` 的 `utilization.gpu` 恒 0%，驱动误判 GPU 空闲，约 17s 后把 HBM 从 10251 MHz 降到 405 MHz，单次 4MB 写 260→1294µs。

**做法**

```bash
sudo nvidia-smi -pm 1
sudo nvidia-smi -lmc 10501
```

- 注意：这是 **HBM 锁频**，不是锁 GPU 核心/SM；
- 文档明确“不锁 SM”；只锁显存时吞吐略高。

**效果**

- a 1/1 610.81→**257.21µs**；
- c 1/1 707.85→**317.29µs**；
- 环境命令，不提交代码。

---

### 3.7 BAR1 32G

**问题**

GPU peer 注册上限 220 MiB；16/16 的 1088 MiB buffer 注册失败 err 2048。

**做法**

- `pci_unpreserve.ko` 清 `preserve_config`；
- `resource1_resize` 写 0 再写 15；
- 重载 nvidia + `udma_nv_p2p_bridge`；
- BAR1 256M→32G。

**效果**

- 16/16 GDR 可测；
- per-boot，重启后必须重新执行；
- 环境操作 + 辅助内核模块，不是 Mooncake/SPDK 产品源码。

---

## 4. 关键结果

### 4.1 四场景（4MB，avg µs，E3-CR 加锁值）

| 场景 | 1/1 | 1/16 | 16/1 | 16/16 |
|---|---:|---:|---:|---:|
| a GDR + memory | **257.21** | **2713.41** | 2462.36 | 不可测 ⚠ |
| b staging + memory | **359.31** | **3111.35** | 2829.08 | 44430.26（排队） |
| c GDR + NoF | **317.29** | **3000.69** | 5728.14 ⚠ | 不可测 ⚠ |
| d staging + NoF | **448.79** | **4969.66** | 2823.87 | 44290.79（排队） |

- 1/1 排序：**a 257.21 < c 317.29 < b 359.31 < d 448.79**；
- GDR 相对 staging：a−b = **102.10µs**；c−d = **131.50µs**；
- 1/16 同样 a < c < b < d；
- 16/16 的 b/d 44ms 是 256 请求在飞排队时长，不是有效单请求时延，不可对外；
- a/c 的 16/16 被 GPU peer 注册 220MiB 上限卡住（err 2048），BAR1 32G 后才可测；
- c 的 16/1 5728µs 是异常点，未重新定性；
- 4090D 1/1 比第一组 V100 快 29–40%（PCIe 4.0 vs 3.0）。

### 4.2 Copy 优化结果

| 点 | 未 pin | pin 2 GiB | 变化 |
|---|---:|---:|---:|
| b copy 段 | 411µs | **336µs** | −18.3% |
| d copy 段 | 415µs | **336µs** | −19.0% |
| b 1/1 | 660.2µs | **567.9µs** | −14.0% |
| d 1/1 | 773.2µs | **681.3µs** | −11.9% |
| b 16/16 | 8.355 GiB/s | **9.990** | +19.6% |
| d 16/16 | 9.095 GiB/s | **11.380** | +25.1% |

- copy 336µs 已贴住 pinned 单 copy 下限 334.8µs；
- 理论线速 266µs 不可达（PCIe 效率 79.6%）；
- 想再低只能 GDR 直写取消 copy。

### 4.3 UB 优化结果

- UB 段 180→**94.7µs**（1/1，1M slice + sleep0）；
- b 1/1 656→**484µs**；
- b 16/16 4MB 8.62→**10.97 GiB/s**；8MB 9.43→**11.37 GiB/s**；
- 4M slice 16/16 11.41 GiB/s = PCIe pinned 上限 96.4%；1M 是 96.1%，3/3 稳定；
- 16/16 busy poll 吞吐不变、CPU 6.5→16.8/18.9 核，所以高并发保留 sleep50。

### 4.4 E3-CK / GDS 直写结果

- c 场景 **703,904 次 GPU I/O**；
- `staged_bytes=0`、`peer_memory=1`、`failures=0`，是真 GDS 直写；
- c 1/1 **317.29µs**，d 1/1 **448.79µs**，直写少约 **131µs**；
- 归因边界：c 的改善是 **E3-CK + HBM 锁频**共同结果；E3-CK 只负责让 VMM 显存注册成功。

### 4.5 HBM 锁频结果

- 不锁：GDR DMA 不走 SM，驱动误判空闲，约 17s 后 HBM 10251→405MHz；
- a 1/1：610.81→**257.21µs**；
- c 1/1：707.85→**317.29µs**；
- 锁频后 24 轮保持 10251MHz / P2；
- 是 **HBM 锁频**，不是锁 GPU 核心/SM。

### 4.6 BAR1 32G 结果

- BAR1 256M 时 GPU peer 注册上限 220MiB；
- 16/16 的 1088MiB buffer 注册失败 err 2048；
- BAR1 32G 后 16/16 可测；
- per-boot：重启后必须重新执行 `pci_unpreserve` + resize + 重载 nvidia/bridge。

### 4.7 GDR vs host 的边界

- host 模式（memory 源，不写 GPU）：**194.19µs / 20.11 GiB/s**；
- GDR 直写：**257.21µs**；
- 4090D 上 GDR 直写比 host 多约 **63µs** 固定开销；
- 但 host 模式不写 GPU，不能直接替代 GPU 目标；GDR 的价值是 **相对 staging（b/d）更快**，不是所有场景绝对最快。

### 4.8 环境前置

- GDR 需要自定义 kernel + umdk：
  - kernel：`openEuler-24.03-LTS-SP4-gdr`，含 `ummu_sva_matt_map_phys_sg`、`udma_nv_p2p_bridge.ko`；
  - umdk：`gdr` 分支，`urma_perftest`/liburma；
  - nvidia peermem；
- HBM 锁、BAR1 32G 都是 per-boot；
- 这些是环境/驱动，不是 Mooncake/SPDK 产品代码。

---

**一句话：四场景 1/1 排序 a < c < b < d；GDR 比 staging 少 102–131µs；c 的可用性依赖 E3-CK + HBM 锁频；16/16 需要 BAR1 32G；GDR 不是所有场景绝对最快。**

---

## 5. 代码 / 补丁 / 环境清单

| 类别 | 内容 | 是否提交 |
|---|---|---|
| 生产代码 | E3-CK：`nof_memory_domain.cpp` +15 | **是，PR #3** |
| 实验代码 | E3-N：pin client/UB staging 池，3 文件 +34 | 否 |
| 已否决代码 | E3-AK：异步 staging，4 文件 | 否 |
| 测量代码 | E3-AJ、staging timing | 否 |
| 环境 | 5 盘全 N0 + RAID0 strip128 | 否 |
| 环境 | HBM 锁频 `-lmc 10501` | 否 |
| 环境 | BAR1 32G + `pci_unpreserve.ko` | 否 |
| 外部仓库 | kernel/umdk GDR 编译部署 | 不属于 Mooncake/SPDK PR |

---

## 6. 提交结论

- **代码只提交 E3-CK，Mooncake-only，+15 行。**
- Copy/UB 是实验或运行时参数；NUMA/HBM/BAR1 是环境操作；异步 staging 已否决。
- GDR 直写路径本身已在目标分支，不需要重复提交。
- 若要把 Copy/UB 产品化，另开任务：补 unregister、定默认配置、port + 回归。

---

## 7. 已排除 / 负面试点

- NoF chunk 128K vs 512K：无收益；
- RAID stripe 256K：变差，已回滚；
- CQ moderation：Mooncake 不适用；
- UB 并发 1/2/4/16：不是杠杆；
- 16/16 busy poll：零收益、CPU 2.6×；
- copy 266µs 是理论线速，336µs 才是 pinned 下限；想再低只能 GDR 直写取消 copy。

---

## 8. 参考文档

- `D:\gds性能\第三次测试前_优化结果汇报_20261031.md`
- `D:\gds性能\copy优化\copy优化说明_20261030.md`
- `D:\gds性能\ub优化\UB时延优化_变量与结论_20261030.md`
- `D:\gds性能\关键结果\README.md`
- `D:\gds性能\node1&3测试\第二组测试工作总结_20261112.md`
- `D:\gds性能\node1&3测试\盘位置与target对齐实验_node1_3版_20261116.md`
- `D:\gds性能\node1&3测试\node1重启后必做_BAR1_32G与HBM锁_20261116.md`
- `D:\gds性能\node1&3测试\GDR编译部署_自维护仓库_20261111.md`
- `D:\gds性能\patches\E3-CK\nofcudapin_ctx_fallback.patch`
- `D:\gds性能\patches\E3-N\e3n_min.patch`
- `D:\gds性能\patches\E3-AK\README.md`
