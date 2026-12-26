# GDR/GDS 项目完整交接（供 NDR/NDS · NPU 新项目参考）

> 日期：2026-12-26
> 用途：把我们已经做完的 GDR/GDS（GPU 直写 / GPU 中转）项目的**全部东西**交接给 NDR/NDS（NPU）项目：代码在哪、文档在哪、机器硬件是什么、GDR 内核怎么来的、测试怎么做、结果是什么、踩过哪些坑。
> 目标项目：node3 + node5（node5 新增 Ascend 950PR），做 NPU 版 NDR/NDS，思路与我们 GDR/GDS 高度类似，但**不要直接照搬假设**：下面把“哪些是可复用的方法/检查项、哪些是 NVIDIA 特有、哪些还没确认”都标出来。

---

## 0. 一句话背景

- **GDR/GDS 是什么**：在 Mooncake + SPDK/URMA NoF 栈上，让数据从远端内存（memory 段）或远端 SSD（NoF/NoF-over-URMA）**直接写进 4090D 的 GPU 显存**（不经过 host staging / H2D copy）。
  - GDR ≈ 远端内存 → GPU（memory 源直写）
  - GDS ≈ 远端 SSD → GPU（NoF 源直写）
- **四场景口径（贯穿全部工作）**：
  - `a` = GDR + memory 源（直写）
  - `b` = CPU staging + memory 源（先落 host，再 H2D）
  - `c` = GDS + NoF/SSD 源（直写）
  - `d` = CPU staging + NoF/SSD 源（先落 host，再 H2D）
- **两个阶段**：
  1. **旧 GDR 项目（2026-10 ~ 2026-11，任务号 E3-*）**：基于 LeeJace `mooncake-vesegment` 基线，5 盘 RAID0、master 在 node3；产出 E3-CK（唯一提交的生产修复）、E3-N（pin 实验，当时未提交）、HBM 锁频、BAR1 32G、GDR 内核/UMDK/GeForce hook 部署等。
  2. **当前阶段（2026-12，第十阶段 / NOF-268 + NOF-269）**：基于 yy 1113 `supercache-snapshot-nof` 基线，node3 11 盘 RAID0、master 在 node2；把 a/c（NOF-268）和 b/d（NOF-269）都扩到 9 档 IO size、顺序+随机读，9 档结果已收口；中转方案代码已整理为 PR #16（待验证，暂缓）。
- **当前节点占用提醒**：`node3` 目前被用户其他项目临时占用；在 NDR/NDS 或 PR #16 验证要用 node3 之前，先和用户确认释放。

---

## 1. 仓库 / 分支 / 代码在哪里

### 1.1 Mooncake 代码仓

| 仓库 / 分支 | commit | 说明 |
|---|---|---|
| `yyyuanhao426-hash/Mooncake` · `supercache-snapshot-nof` | `ed89beb7`（PR #14 合入后的 merge commit） | 当前主线目标分支；**包含 GDR/GDS 直写代码、E3-CK VMM pin 回退、`--gpu_mode=gdr-peermem`、`MC_NOF_GPU_REG_MODE=peer`** |
| `liangxu2000/Mooncake` · `feat/nof-vsegment-1214` | `1d503da2`（tree `199e4124`，与 ed89beb7 代码树完全一致） | fork 上对应目标分支的完整快照（PR2 来源分支） |
| `liangxu2000/Mooncake` · `fix/nof-cuda-pin-vmm-context` | `af24112b` | 仅 E3-CK 单个 commit（+15 行，基于旧 LeeJace 基线，文件路径 `mooncake-store/src/spdk/nof_memory_domain.cpp`） |
| `liangxu2000/Mooncake` · `feat/nof-host-staging` | `de9edcda` | PR #16：中转方案代码（staging host 路径 + pin + batch/multi-buffer 补齐），OPEN，**尚未重新编译/回归验证**（因 node3 占用暂缓） |
| `liangxu2000/Mooncake` · `perf/nof-completion-busy-poll` | `3c42a8d9` | `MC_NOF_POLL_BUSY` 性能开关实验分支（与本项目关系不大） |
| `liangxu2000/Mooncake` · `pr1/baseline-fixes` | `2a6bbc37` | PR1 基线修复分支（1113 基线修复） |
| `LeeJace993/Mooncake` · `mooncake-vesegment` | 旧基线（本机老仓库在 `d371e22`） | 旧 GDR 项目基线；PR #3 是 E3-CK：<https://github.com/LeeJace993/Mooncake/pull/3> |
| PR #16（yy 仓） | — | <https://github.com/yyyuanhao426-hash/Mooncake/pull/16>，base `supercache-snapshot-nof`，标题 `[Store] Add host staging path for NoF reads in UB staging mode` |

### 1.2 本机源码工作副本

| 路径 | 说明 |
|---|---|
| `D:\mooncake nof vsegment\_tmp_yy_1214` | **当前主线源码工作副本**（yy 1214 基线 + staging 补丁 + PR #16 分支 `feat/nof-host-staging @ de9edcda`）；当前工作区已提交 PR #16，无未提交改动（仅 `mooncake-common/etcd/vendor/` 未跟踪） |
| `D:\gds性能\repos\Mooncake` | 旧 GDR 项目源码副本（`origin = LeeJace993/Mooncake`，分支 `nof-urma-v2-bench-merge` @ `d371e22`） |
| `D:\mooncake nof vsegment\_tmp_pr2_fix`、`_tmp_phase9` 等 | 历史任务工作副本，非当前主线，仅供参考 |
| `D:\mooncake nof vsegment\_ref_supercache`、`_ref_mooncake_aadab95`、`_ref_spdk` | 参考副本 |

### 1.3 代码改了什么（重要）

**① E3-CK：NoF/GDS 直写 VMM 显存注册修复（唯一旧生产修复，已包含在当前主线）**

- 问题：PyTorch / GeForce hook 等使用的 VMM 显存（`cuMemCreate + cuMemMap`）没有 per-pointer context 簿记；`cuPointerGetAttribute(CU_POINTER_ATTRIBUTE_CONTEXT)` 返回 `CUDA_SUCCESS` 但 `ctx == NULL`，原 `NofCudaPin` 直接返回 `-EIO`，导致 c（NoF 直写）注册失败。
- 修法：`rc == CUDA_SUCCESS && ctx == nullptr` 时回退 `cuCtxGetCurrent(&ctx)`；仍失败才返回 `-EIO`；普通 `cuMemAlloc` 指针不走这个分支。
- 位置：
  - 旧基线：`mooncake-store/src/spdk/nof_memory_domain.cpp`
  - 当前 yy 主线：`mooncake-store/src/nof/nof_memory_domain.cpp`（函数 `NofCudaPin`）；可在 `_tmp_yy_1214` 搜索 `cuCtxGetCurrent` 找到
- 归档 patch：`D:\gds性能\patches\E3-CK\nofcudapin_ctx_fallback.patch`（md5 `768d287aac0a154c9125f2d470aa6b4a`，1 文件 +15 行），README 同目录。
- 影响边界：E3-CK 只是“让 VMM 显存能注册成功”；c 的时延收益还依赖 HBM 锁频，不要把时延全归给它。
- 验证证据（旧项目）：c 场景 703,904 次 GPU I/O，`staged_bytes=0`、`peer_memory=1`、`failures=0`，确认真 GDS 直写。

**② 中转方案（staging）代码：旧 E3-N 实验 → NOF-269 补丁 v2 → PR #16**

- 旧 E3-N（实验补丁，当时未提交、client 池缺 unregister）：
  - 归档：`D:\gds性能\patches\E3-N\e3n_min.patch`（3 文件 +34 行，md5 `9c469b6fa1ecf00f63853393cd5ef211`），`README.md`。
  - 作用：`MC_UB_STAGING_POOL_PIN=1` 时对 UB staging 池 + client buffer 池做 `cudaHostRegister(..., cudaHostRegisterPortable)`，让 `cudaMemcpy H2D` 走 pinned 路径；copy 段 414/415→336µs，b 1/1 660→568，d 1/1 773→681，16/16 +19.6%/+25.1%。
- NOF-269 修复补丁（在当前主线复现/修复 b/d）：
  - `D:\mooncake nof vsegment\patches\nof269_staging_fix.patch`（v2，md5 `07dfd1cc8afea8ad19c0635fd166d05b`，11850B，4 文件 +156 行）：
    1. `ub_transport.{h,cpp}`：`MC_UB_STAGING_POOL_PIN=1` 时 `acquireStaging` 对 UB staging pool `cudaHostRegister(..., Portable)`，析构 `cudaHostUnregister`；
    2. `real_client.{h,cpp}`：`MC_UB_GPU_MODE=staging` 时 NoF 读跳过 NoF GPU Direct，把 client host buffer 池通过 `RegisterMemoryForEndpoint` 注册给 NoF endpoint，读入 host temp 后 `scatter_host_to_maybe_device` 做 H2D；同时 pin client buffer pool 并配对 `cudaHostUnregister`。
  - `D:\mooncake nof vsegment\patches\nof269_staging_smallsize_bench.patch`（md5 `45f992f5b44d1f5546edcde0ed0537ca`，731B，1 文件）：仅对 `gpu_mode=staging` 跳过 bench 的 NoF 64KiB 对齐前置校验，使 d 能测 4KB/8KB/32KB。
- PR #16（`de9edcda`，5 文件 +260/−17）在 v2 基础上补齐：
  1. host staging pool 注册收敛为 `RealClient::EnsureNofHostStagingPoolRegistered()`（per-endpoint、幂等、失败不重试刷日志）与 `ReleaseNofHostStagingPoolRegistrations()`（teardown 在 NoF I/O 排空后、allocator 释放前注销），去掉函数内 static map；
  2. `batch_get_into_internal` 补 NoF staging（device 目标走 host temp + scatter）；
  3. `batch_get_into_multi_buffers_internal` 同口径补齐；
  4. 保留小尺寸 bench 校验放宽。
  - **状态**：NOF-269 实跑验证的是等逻辑的 v2 单 `get_into`/`execute_ranged_read` 路径；PR #16 新增的 batch/multi-buffer 路径与 teardown 清理尚未重编重跑（等 node3 空闲后安排测试验证）。

**③ 旧 GDR 优化点清单（哪些提交/哪些只在环境）**

完整版：`D:\mooncake nof vsegment\第七阶段-代码&文档\gdr项目优化点\README.md` 和 `...\GDR优化点清单_2026-12-07.md`。摘要：

| 优化点 | 类型 | 结果 | 是否进仓 |
|---|---|---|---|
| Copy 优化 E3-N（pin 两个 staging 池） | 代码实验 3 文件 +34 | copy 414/415→336µs；b 1/1 660→568；d 1/1 773→681；16/16 +19.6%/+25.1% | 当时否；已产品化为 NOF-269 补丁 v2 → PR #16 |
| UB 参数优化 | 运行时 env | `MC_SLICE_SIZE` 64K→1M/4M；1/1 `MC_STORE_UB_POLL_SLEEP_US=0`（16/16 保留 50）；UB 段 180→94.7µs；b 1/1 656→484 | 否（环境参数，无统一默认值） |
| 异步 staging 原型 E3-AK | 代码实验 4 文件 | transport +46%，净 −2.5µs，P90/P99 变差 | 否（已否决、已回退） |
| 盘组/NUMA 对齐 + strip128 | 环境/RAID | 5 盘全 N0 + strip128 + target 内存/NIC 对齐；d 1/1 transfer 336.8→181.9µs | 否（环境） |
| NoF/GDS 直写 VMM 回退 E3-CK | 生产代码 1 文件 +15 | c 可注册、可用；703,904 次 GPU I/O、staged_bytes=0 | **是**（PR #3，并在 yy PR2 合入） |
| HBM 锁频 | 环境命令 | 防 17s 后 HBM 10251→405MHz；a 1/1 610.81→257.21，c 707.85→317.29 | 否（环境，每 boot 必做） |
| BAR1 32G | 环境 + 辅助内核模块 | 256M→32G，GPU peer 注册上限 220MiB 解除，16/16 的 1088MiB buffer 可注册；16/16 可测 | 否（环境，每 boot 必做） |

其他被排除的方向：NoF chunk 128K vs 512K（无收益）、RAID stripe 256K（变差已回滚）、CQ moderation（不适用）、UB 并发 1/2/4/16（不是杠杆）、16/16 busy poll（零收益、CPU 2.6×）。

### 1.4 文档 / 数据 / 仓库（按重要性顺序看）

**旧 GDR 项目（`D:\gds性能`）**

| 路径 | 内容 |
|---|---|
| `D:\gds性能\handover-repo\HANDOVER.md`（805KB） | 旧项目完整交接书（E3-* 任务/回执/证据/命令/决策，本地与 <https://github.com/liangxu2000/mooncake-nof-bench-handover> 对应）；`reports/` 有分析报告 |
| `D:\gds性能\node1&3测试\GDR编译部署_自维护仓库_20261111.md` | **GDR 内核 + UMDK + GeForce hook 编译部署原文**（kernel/umdk 仓库、分支、命令、版本、perftest 验证） |
| `D:\gds性能\node1&3测试\node1重启后必做_BAR1_32G与HBM锁_20261116.md` | **node1 每次重启后必做**：HBM 锁 + BAR1 32G 完整步骤/门禁/回退/红线 |
| `D:\gds性能\node1&3测试\服务器物理拓扑_20261111.md` | 服务器 CPU/NUMA/IODie/UB 网络/盘 NUMA 拓扑 |
| `D:\gds性能\node1&3测试\场景a_1to1时延阶跃崩塌_定位与解决_20261112.md` | HBM 降频根因与锁频修复全过程（定位链、对照数据） |
| `D:\gds性能\node1&3测试\第二组测试工作总结_20261112.md`、`第二组四场景_4MB顺序读_结果_20261112.md`、`第八次测试方案_20261112.md`、`盘位置与target对齐实验_node1_3版_20261116.md`、`内核&测试.txt` | 旧项目总结、四场景 4MB 结果、方案、盘/NUMA 对齐实验、同事 GDR 资料原文 |
| `D:\gds性能\patches\E3-CK\`、`E3-N\`、`E3-AJ\`、`E3-AK\` | 各实验补丁与 README |
| `D:\gds性能\关键结果\README.md` 及同目录图表/明细 md | 4MB 1/1 时延拆解、Copy/UB/E3-N/E3-V/W/X/Y/Z 等专题结果 |
| `D:\gds性能\开发指挥agent接管说明.md`、`测试结果聚合方法_20261112.md`、`第七次测试汇报_*.md`、`第三次/第二次测试汇报*.md` 等 | 旧项目过程文档；根目录还有多个 `*对话记录.md`（原始对话存档，很大，非必读） |

**当前阶段（`D:\mooncake nof vsegment`，handover 仓 `liangxu2000/mooncake-nof-vsegment-handover`）**

| 路径 | 内容 |
|---|---|
| `HANDOVER.md`（1.4MB，最新 commit `c258478`） | 第十阶段主交接书；NOF-268/269 输入、回执、结果与最终判定、PR3 记录都在尾部 |
| `taskbooks\NOF-268.md` | **a/c 9 档全量任务书**（拓扑、命令模板、数据切分、慢窗口 filler、pilot/N 规则、直写门禁、判定表） |
| `taskbooks\NOF-269.md` | **b/d（CPU 中转）任务书**（补丁应用步骤、pin env、d 门禁、小尺寸补丁、回执格式） |
| `patches\nof269_staging_fix.patch`、`patches\nof269_staging_smallsize_bench.patch` | 中转方案补丁 v2 / 小尺寸 bench 补丁（PR #16 前身） |
| `第七阶段-代码&文档\gdr项目优化点\README.md`、`GDR优化点清单_2026-12-07.md`、`gdr_PR_body.md` | GDR 优化点总表/E3-CK PR 描述 |
| `第十阶段_代码合入\` | 第十阶段整体计划/淘汰机制/验证结果整理（NOF-267 等；GDR 性能结果主要在 HANDOVER/taskbook，不在这个文档） |
| node1 测试侧运行目录（不在本机） | `/home/l00955908/nof268_run`、`/home/l00955908/nof269_run` 及测试脚本（每格命令/env/原始日志/汇总 TSV）；实际路径以测试侧记录为准 |

---

## 2. 机器硬件 / 拓扑 / 软件环境（GDR/GDS 当时条件）

### 2.1 节点

| 节点 | IP | 角色（GDR/GDS 当前/旧口径） | 硬件/备注 |
|---|---|---|---|
| node1 | `141.61.84.245` | GDR/GDS 读客户端 | **RTX 4090D ×1**（24564 MiB，BDF `0000:27:00.0`，PCIe Gen4 x16，NUMA0），308 核/2261GB 内存；旧项目最初驱动 575.64.05（后按 GDR 文档切自编译内核 + nvidia 575.57.08，**以现况 `nvidia-smi`/`uname -r` 为准**） |
| node2 | `141.61.84.247` | 当前阶段：单 master + etcd（非 HA）；旧阶段也做过 master/测试 | 无 GPU；当前 NOF-268/269 的 master/etcd 在 node2 |
| node3 | `141.61.84.149` | 当前阶段：memory provider（a）+ NoF target（c/d，URMA 端口 4457）；旧阶段：master/target 同机，5 盘 RAID0 | 无 GPU；**当前 11×7TB NVMe RAID0 strip128**（旧 5 盘 `21,22,28,29,2a` 全 N0）；约 2.26T 内存；**现在被用户其他项目临时占用** |
| node4 | `141.61.84.151` | 备用（当前阶段默认不动；旧阶段参与过一些测试/对照） | 无 GPU（旧阶段）；不要默认动它 |
| node5 | 用户新增（IP 未知，需向用户确认） | **新加入：插了一张 Ascend 950PR**，NDR/NDS 目标节点之一 | 本 GDR/GDS 项目没用过 node5，硬件/OS/驱动/CANN/NIC 信息待 NDR/NDS 侧盘点 |

- 当前阶段集群端口（供参考，NDR/NDS 需按自己环境确认）：master rpc `50095`、metrics `9095`、metadata `8125`、etcd `12397/12398`；node3 target `4457`，NoF namespace 8192GiB；历史禁碰端口：node3 `4420/4422`、NOF-241 的 `50181/50182/12383`。
- 当前机器上还可能有其他项目任务（node3 占用、历史同事进程），动手前先做**独占判定**/与用户确认（旧 HANDOVER 顶部有“独占判定规范”：看 60s 窗口内 utime/stime 增量而非只看进程存在）。

### 2.2 CPU / NUMA / UB 网络 / 盘拓扑（旧项目实测）

- 单机：2 Socket × 2 CPU die = **4 NUMA / 308 核**（NUMA0: 0–83，NUMA1: 84–153，NUMA2: 154–237，NUMA3: 238–307）；每个 die 旁挂 DDR。
- **2 个 IODie**，各挂一个 UB 引擎和 9 个物理端口（P0–P8），已连接端口 100Gbps × 4 lanes；UB 设备名 `udmac0d1e2` / `udmac1d1e2`；bonding 设备 `bonding_dev_0`；EID 示例 `eid0 4245:4944:0000:...:0400:0000`（以 `urma_admin`/`ubep_dev` 现况为准）。
- 盘/NUMA 对齐影响大：旧 5 盘选全 N0（`21,22,28,29,2a` 均 `pci0000:20` → NUMA0/Socket0）+ RAID0 strip128 + target 内存/NIC 对齐，d 1/1 transfer 从 336.8 降到 181.9µs；strip 单独约 42–47µs；不要只改 reactor NUMA（reactor 主要负责控制面，搬它可能更差）。

### 2.3 OS / GDR 内核 / UMDK / 驱动 / GeForce hook

**原始条件**：openEuler 24.03-LTS-SP4（**aarch64**），内核 6.6.0（原厂 `6.6.0-159.4.2.153.20260624.9e7b708a0357.oe2403sp4.aarch64`）；原厂基线没有 GDR 直写所需内核能力，必须换/编自定义内核。

**自维护仓库（同事提供、我们验证可用）**：

- kernel：<https://gitcode.com/HaoyuWang2001/kernel>，分支 `openEuler-24.03-LTS-SP4-gdr`（fork 自 openeuler，`初始 commit 9e7b708a`）
- umdk：<https://gitcode.com/HaoyuWang2001/umdk>，分支 `gdr`（`origin/gdr`），用户态库，不依赖内核

**内核编译部署关键步骤**（原文：`node1&3测试\GDR编译部署_自维护仓库_20261111.md`）：

```bash
# 依赖：rpm -q libummu-devel libummu；NV 头/符号表 /usr/src/nvidia-575.57.08/{nvidia/nv-p2p.h,Module.symvers}
git clone --depth=1 -b openEuler-24.03-LTS-SP4-gdr https://gitcode.com/HaoyuWang2001/kernel.git
cd kernel && make clean
make ARCH=arm64 openeuler_defconfig
./scripts/config --set-str CONFIG_LOCALVERSION "xxx"   # 如 -gdr_e3cf
make ARCH=arm64 -j$(nproc) NV_P2P_HEADER_PATH=
# 检查点：include/config/kernel.release；Module.symvers 有 ummu_sva_matt_map_phys_sg
sudo make ARCH=arm64 modules_install
sudo make ARCH=arm64 install
# grubby 确认默认内核（或手动选择）；重启进新内核
uname -r    # 当前节点为 6.6.0-gdr_e3cf
# 验证：grep ummu_sva_matt_map_phys_sg /lib/modules/$(uname -r)/build/Module.symvers
```

**urma 内核模块（每次进 OS 后要重载）**：

```bash
export NV_P2P_ROOT=/usr/src/nvidia-575.57.08
export NV_P2P_HEADER_PATH=${NV_P2P_ROOT}/nvidia
export NV_P2P_SYMVERS_PATH=${NV_P2P_ROOT}/Module.symvers
make ARCH=arm64 -j$(nproc) M=drivers/ub/urma \
  NV_P2P_HEADER_PATH=${NV_P2P_HEADER_PATH} \
  KBUILD_EXTRA_SYMBOLS=${NV_P2P_SYMVERS_PATH} modules
./collector_urma.sh      # 产出 urma-ko-<commit>-aarch64-linux/（含 reload_urma.sh）
output/urma-ko-<commit>-aarch64-linux/reload_urma.sh   # 每次重启后执行
```

- 模块清单：`uburma.ko`、`ubagg.ko`、`udma.ko`、`udma_nv_p2p_bridge.ko`、`ubcore.ko`、`ipourma.ko`。
- 注意：`udma` 要用 `modprobe` 加载，不要 insmod 外部副本（会与 `sentry_urma_comm` 冲突）；**node1 上绝对不要 `rmmod udma`（会挂死整机、管理网断）**；`/opt/ubbase.sh` 开机会自动装载 udma + bridge、nvidia 自动加载。
- 自定义内核若报 `nvidia-smi` 异常，需要重装匹配的 NVIDIA 包（文档示例 `NVIDIA-Linux-aarch64-575.57.08.run`）。

**UMDK 用户态编译**：

```bash
git clone https://gitcode.com/HaoyuWang2001/umdk.git
cd umdk && git checkout -b gdr origin/gdr
mkdir build && cd build
cmake ../src/ -DBUILD_ALL=disable -DBUILD_URMA=enable -DBUILD_URPC=disable -DBUILD_DLOCK=disable -DBUILD_UMS=disable
make -j$(nproc)
cd .. && ./collector.sh     # 产出 umdk-<commit>-aarch64-linux/（lib/liburma*.so、bin/urma_perftest 等、env.sh）
```

**4090D 的 GeForce 专属前提：`libgdr_geforce_hook.so`**

- 4090D（GeForce）默认不支持常规 GPU P2P/peermem 路径；需要 `LD_PRELOAD` 一个 GeForce hook（直连 RM、`NV50_THIRD_PARTY_P2P`，绕过 `nvidia_p2p_get_pages`，并创建 RDMA-capable VMM 显存）才能让 peermem/GDR 注册成功。
- 原始位置：同事目录 `/home/tong/umdk_gpu_isolated/lib/libgdr_geforce_hook.so` + 配套 `run.sh`、isolated UMDK lib、`urma_perftest`；我们已 `sudo -n` 只读拷到我方目录（具体路径见 node1 上测试脚本/旧 E3-CF 产物；**不要改同事原目录/权限**）。
- 测试进程使用方式：`LD_PRELOAD=<hook 路径>/libgdr_geforce_hook.so` + `LD_LIBRARY_PATH=<对应 UMDK lib>`（或 `run.sh` 包装）；跑前可看 `/proc/<pid>/maps` 确认 hook 生效；日志会出现 `[gdr-geforce]` 行。
- 历史临时验证：E3-CK 进代码前，测试侧还用过 `LD_PRELOAD` 的 `cuPointerGetAttribute` ctx 回退 shim；**当前主线已含 E3-CK，不需要 shim**（旧文档里若见“必带 shim”是当时状态）。
- 注意：GeForce hook + UMMU peer 映射有单次 GPU peer 段注册上限（BAR1=256M 时 **S_max=220MiB**，224MiB 就失败 err 2048）；这是 GPU peer 侧限制，不是 URMA 长度限制。host 段（staging b/d）不受此限。

### 2.4 HBM 锁频（必须，每次重启/上电后做）

- 根因：GDR peermem 是 NIC→显存的 DMA，**不经过 SM**，`nvidia-smi` 的 `utilization.gpu` 恒 0%；驱动误判 GPU 空闲，约 **17 秒**后把 GPU 降到 P8，**HBM 10251→405 MHz（25×）**，4MB 写从 260→1294µs；不是过热/功耗墙。
- 修复（两行，只锁 HBM、不锁 SM；每次重启失效）：

```bash
sudo nvidia-smi -pm 1
sudo nvidia-smi -lmc 10501
nvidia-smi --query-gpu=clocks.mem,pstate --format=csv
# gate：clocks.mem=10251 MHz，pstate=P2（或 P0）；NOF-269 实际采样到 10251/P2 或 10501/P0
```

- 回退：`sudo nvidia-smi -rmc` + `sudo nvidia-smi -pm 0`。
- 效果：a 1/1 610.81→257.21µs；c 1/1 707.85→317.29µs；90s 零崩塌。
- 注意：锁 SM（`-lgc`）无必要，只锁 HBM 吞吐略高；测试中要周期性抽查时钟，掉频则该轮作废。

### 2.5 BAR1 扩到 32G（必须，每次重启后做，约 5 分钟）

- 根因：4090D BAR1 默认 256MiB → GPU peer 注册上限约 220MiB；a/c 的 16/16 需要 `(1+16)×16×4MiB = 1088MiB` 一次性注册 → 失败 err 2048。BAR1=32G 后 16/16 可测（不改 BIOS）。
- 完整步骤见 `node1&3测试\node1重启后必做_BAR1_32G与HBM锁_20261116.md`，核心：

```bash
uname -r   # 必须 6.6.0-gdr_e3cf（grub 默认 GDR）
# 1) 加载辅助模块清 preserve_config（每次重启都要重新 insmod；源码/ko 在测试侧 E3-DE 产物目录，旧文档写 <测试侧>/E3-DE_unpreserve_20261116/src）
sudo insmod pci_unpreserve.ko     # dmesg 必须看到 preserve_config 1 -> 0
# 2) 先卸 bridge，再卸 nvidia（绝不碰 udma）
sudo rmmod udma_nv_p2p_bridge
sudo rmmod nvidia_peermem nvidia_drm nvidia_modeset nvidia_uvm nvidia
# 3) resize BAR1
echo 0  | sudo tee /sys/bus/pci/devices/0000:27:00.0/resource1_resize
echo 15 | sudo tee /sys/bus/pci/devices/0000:27:00.0/resource1_resize
lspci -vv -s 27:00.0 | grep -A1 'Region 1'   # gate：Region 1 = 32G，基址 0x800800000000
# 4) 重载 nvidia + bridge
sudo modprobe nvidia nvidia_uvm nvidia_drm nvidia_modeset nvidia_peermem
sudo modprobe udma_nv_p2p_bridge
dmesg | grep -E 'GPU P2P ops registered'    # gate：有这行
nvidia-smi                                  # gate：正常
# 5) 重打 HBM 锁（若在卸 nvidia 前做过，这里再做一次）
sudo nvidia-smi -pm 1 && sudo nvidia-smi -lmc 10501
```

- 红线：**绝不 `rmmod udma`**；不要用同事的 `unload_nv.sh`（漏卸 bridge + 会 stop kubelet）；`/dev/nvidia*` 被占用（refcnt 高）时不能硬卸；重启前先查电源（BMC `Health=Critical`，PSU2 无输入历史问题）；重启需用户确认。
- 回退 BAR1：卸 nvidia 后 `echo 0` + `echo 8`，再重载 nvidia+bridge。
- 当前 NOF-268/269 只测 1/1（单线程），不涉及 16/16，所以 BAR1 32G 对 1/1 不是必需；但如果 NDR/NDS 要测高并发/大 buffer 直写，需要走同样思路确认 NPU 侧的“BAR/peer 窗口/注册上限”。

### 2.6 node3 target / memory provider（当前阶段）

- node3 11 块 7T NVMe 组 **RAID0 strip128（`-z 128`）**，SPDK target listener 4457，`--max_io 4MB`（`-O 4194304`），`SPDK_URMA_CAPSULE_TRANSPORT=urma`，NoF namespace 8192GiB；`nof_register` 注册 1 条 NoF 段到新 master。
- a 的 memory segment 由 node3 上的常驻 provider 提供（`--global_segment_size=<cap>`，protocol ub）；读端 `gdr-peermem` 会强制自己 `global_segment_size=0`，不要用读端进程注册段。
- 旧阶段：node3 5 盘 vfio 全 N0 + RAID0 strip128 + 4457 + hugepages 7168 + target/master/client/keys；node3 重启后要整套重建。
- 盘组/NUMA/线上 port 配置记录见旧 HANDOVER E3-CC/E3-CS/E3-DI/E3-DN 等。

---

## 3. 测试方法 / 命令 / 口径（可直接复用到 NPU 测法设计）

### 3.1 基准工具与关键参数

- 工具：Mooncake 仓库 `mooncake-store/benchmarks/stress_cluster_bench`，`--scenario=segment_read --role=reader`；写入用 `--scenario=segment_write --role=writer`。
- 并发：`--num_threads=1 --batch_size=1`（1/1）；指标全要：**avg、P50、P90、P99、P99.9、P99.99（µs）**，不记 Min/Max；同时记 `Throughput(GiB/s)`、`Total queries`、`failed`、直写门禁行。
- 公共参数：`--warmup_keys=45 --statis_interval=5 --key_include_value_size=true --verify=false --duration=60`；顺序读 `--shuffle_seed=0`，随机读 `--shuffle_seed=<非0>`（key 列表一次 `mt19937_64` shuffle；对象内部 NoF 仍按 128KiB 顺序）。
- 9 档 IO size：`4KB 8KB 32KB 64KB 128KB 256KB 1MB 4MB 8MB`（4096/8192/32768/65536/131072/262144/1048576/4194304/8388608）。
- **`--verify=false` 的含义**：`key_include_value_size=true` 生成的 key 形如 `..._key_<i>_vs<size>`，与 `KeySeed` 解析冲突，开 `--verify=true` 会误报 mismatch；因此 `failed=0` 只代表返回字节数 == value_size，**内容一致性未验证**（要验证内容需单独设计或改 key 规则，别为了让 verify 通过而删 size 后缀导致不同 size key 互相覆盖）。

**四场景命令模板（node1 读端；a/c/b/d）**

公共 env：

```bash
MC_HIFREQ_LOG_SAMPLE_RATE=0
MC_STORE_LOCAL_HOT_CACHE_SIZE=0
SPDK_URMA_MAX_IO_SIZE=4194304
MC_SLICE_SIZE=1048576
MC_STORE_UB_POLL_SLEEP_US=0
# 外加 GDR 运行时：LD_PRELOAD=<libgdr_geforce_hook.so>；LD_LIBRARY_PATH=<GDR UMDK lib>
# 前缀：numactl --cpunodebind=0
```

```bash
# a：GDR + memory 源
stress_cluster_bench --scenario=segment_read --role=reader \
  --gpu_mode=gdr-peermem --protocol=ub --gpu_device=0 \
  --replica_num=1 --nof_replica_num=0 --global_segment_size=0 \
  --segments=<mem_seg_name> --master_admin_port=<metrics_port> \
  --value_size=<size> --num_keys=<N> --batch_size=1 --num_threads=1 \
  --duration=60 --warmup_keys=45 --statis_interval=5 \
  --shuffle_seed=<seed> --key_include_value_size=true --verify=false \
  --local_buffer_size=2G

# c：GDS + NoF 源（额外 env：MC_NOF_GPU_REG_MODE=peer、SPDK_URMA_CAPSULE_TRANSPORT=urma、MC_NOF_PORT=4457）
stress_cluster_bench --scenario=segment_read --role=reader \
  --gpu_mode=gdr-peermem --protocol=ub --gpu_device=0 \
  --replica_num=0 --nof_replica_num=1 --global_segment_size=0 \
  --nof_segments=<nof_seg_name> --master_admin_port=<metrics_port> \
  --value_size=<size> --num_keys=<N> --batch_size=1 --num_threads=1 \
  --duration=60 --warmup_keys=45 --statis_interval=5 \
  --shuffle_seed=<seed> --key_include_value_size=true --verify=false \
  --local_buffer_size=2G        # 8MB 用 4G

# b：staging + memory 源（env 追加：MC_UB_STAGING_POOL_PIN=1、MC_UB_STAGING_POOL_SIZE=2147483648）
# --gpu_mode=staging --protocol=ub --replica_num=1 --nof_replica_num=0

# d：staging + NoF 源（env：SPDK_URMA_CAPSULE_TRANSPORT=urma、MC_NOF_PORT=4457、
#   MC_UB_STAGING_POOL_PIN=1、MC_UB_STAGING_POOL_SIZE=2147483648、MC_SLICE_SIZE=1048576、MC_STORE_UB_POLL_SLEEP_US=0；
#   不设 MC_NOF_GPU_REG_MODE=peer）
# --gpu_mode=staging --protocol=ub --replica_num=0 --nof_replica_num=1 --nof_whole_pool_register=false
```

**预填（node3，host 模式 writer）**

```bash
stress_cluster_bench --scenario=segment_write --role=writer \
  --replica_num=<a:1 / c:0> --nof_replica_num=<a:0 / c:1> \
  --global_segment_size=0 --segments=<mem_seg> / --nof_segments=<nof_seg> \
  --master_admin_port=<metrics_port> --value_size=<size> --num_keys=<N> \
  --batch_size=1 --key_include_value_size=true --verify=false --wait_seconds=0
```

### 3.2 数据切分（为什么“小包不切、大包切 32/64 份”）

本任务**不走 vsegment**（无 2MiB stripe 层），只有两层：

- NoF submit chunk = **128KiB**（`MC_NOF_SUBMIT_CHUNK_BYTES` 默认，`kDefaultNofSubmitChunkBytes = 1<<17`）；
- node3 RAID0 strip = **128KiB**；
- a 的 memory 源只有 UB slice（`MC_SLICE_SIZE=1MiB`，仅 UB 路径消费，NoF 不消费）。

| IO size | a：UB slice（1MiB） | c：NoF chunk（128KiB） | c：RAID strip（128KiB） |
|---|---:|---:|---:|
| 4KB / 8KB / 32KB / 64KB | 1 | 1 | 1（单盘内，可能跨 strip 拆 2 段） |
| 128KB | 1 | 1 | 1 |
| 256KB | 1 | 2 | 2 |
| 1MB | 1 | 8 | 8 |
| 4MB | 4 | 32 | 32 |
| 8MB | 8 | 64 | 64 |

### 3.3 数据量 / 回绕 / 慢窗口 / 轮次

- 数据量目标：每格 60s 内**不回绕**（`Total queries < N`）；按 pilot（10s S/R 各一次）实测 qps 取 `N = ceil(max(qps_seq, qps_rand) × 60 × 1.15)`（NOF-268 a/c 用此口径）；任一轮回绕则该轮作废、扩 N 后两读序都重测。key 后缀 `_vs<size>` 让 9 档互不覆盖。
- **慢窗口（仅 c/d 的 node3 SSD 路径）**：每块 7T 盘开头约 36MB 慢区（~290µs）；旧 5 盘 ≈180MB；11 盘 ≈**396MB**（≈ 4MB 的 97 keys、8MB 的 50 keys、4KB 的 10 万+ keys）。`--warmup_keys=45` 只预热、**不跳过慢窗口**（bench 预热后仍从 key0 开始计时，shuffle 后慢 key 混在全程）。
  - 默认处理：在 NoF 段最开头先写 filler（不进矩阵）：`--value_size=3145728 --num_keys=140 --key_include_value_size=true`（140×3MiB=**420MiB** > 396MB），再写正式 key；若 target 重建需重做 filler；需用探针验证生效。
  - 历史备选：旧 E3-AX 加过 `--read_start_key` bench 补丁（当前 yy 源码没有该参数）。
- **轮次**：NOF-268 口径为每格 5 有效轮×60s；NOF-269 按用户指示每格 **1 有效轮×60s**（无轮间方差，最终报告需注明）。
- **NOF-269 口径偏差（如实记录）**：15:03 起 12 个 scene-size 格（d 8MB、d 4KB/8KB/32KB、b 除 4MB 外 8 档）把数据量改为 `N = ceil(max_qps×60×1.15/2)` 且允许 60s 内回绕 1 次（实测 Q/N 1.37–1.98）；其余 6 格（d 4MB/64KB/128KB/256KB/1MB、b 4MB）按原不回绕规则。half 档数据集仍 0.6GB–437GB。

### 3.4 门禁（必须看日志，不能只看参数）

- **HBM 门禁**：跑前/跑中/跑后 `clocks.mem=10251`（P2 或 P0），掉到 405/P8 该轮作废。
- **a 直写门禁**：日志 `Measurement phase=segment_read_duration path=ub expected_read_bytes=... direct_read_submitted_bytes=... direct_read_success_bytes=... staged_bytes=0`（submitted/success 覆盖读取字节，staged_bytes=0）。
- **c 直写门禁**：`Measurement phase=segment_read_duration path=nof ...` 且 `NoF cumulative diagnostics` 里 `cuda_io_submitted > 0`、`cuda_io_success` 覆盖读取、`staged_bytes=0`、`peer_memory` 注册成功（`accelerator_attempts=0` 等）。
- **b/d staging 门禁**：日志有 `Set MC_UB_GPU_MODE=staging`、`Requested ... path: ub/staging`、`[staging-pin] cudaHostRegister client buffer pool OK size=...`；d 还要 `[nof-staging] ... Host staging`、`host_io>0 / cuda_io=0 / peer_memory=0 / accelerator_attempts=0`；b 不能出现 gdr-peermem 冒充。
- 每轮 `failed=0`、返回字节数=value_size；c/d 的 bench 退出 `rc=139` 为已知析构段错误（统计在 teardown 前已完整落盘）。

---

## 4. 关键结果（4090D 1/1，当前 yy 主线 + PR2；单位 µs，avg；S=顺序，R=随机）

### 4.1 9 档全表（NOF-268 a/c；NOF-269 b/d）

| IO size | a（GDR+memory）S / R | c（GDS+NoF）S / R | b（staging+memory）S / R | d（staging+NoF）S / R |
|---|---:|---:|---:|---:|
| 4KB | 108.26 / 111.37 | 189.68 / 217.96 | 127.50 / 128.69 | 193.03 / 209.52 |
| 8KB | 115.46 / 113.02 | 172.16 / 228.25 | 132.07 / 139.17 | 172.45 / 227.14 |
| 32KB | 116.99 / 112.20 | 173.34 / 254.55 | 138.24 / 134.40 | 171.52 / 243.68 |
| 64KB | 118.18 / 117.96 | 188.71 / 292.09 | 138.28 / 137.09 | 174.03 / 271.38 |
| 128KB | 116.76 / 118.67 | 193.94 / 343.70 | 139.69 / 139.92 | 187.83 / 338.13 |
| 256KB | 130.63 / 133.06 | 200.10 / 358.98 | 146.54 / 148.03 | 196.58 / 366.87 |
| 1MB | 175.74 / 164.19 | 230.22 / 405.26 | 196.03 / 195.90 | 248.69 / 422.30 |
| 4MB | 278.07 / 279.64 | 352.86 / 524.75 | 383.90 / 382.99 | 442.73 / 669.27 |
| 8MB | 436.80 / 440.40 | 562.61 / 702.29 | 633.05 / 637.28 | 775.52 / 964.01 |

**判读（与物理预期自洽）**：

- 1/1 排序：**a < c < b < d**（直写快于 staging；memory 源快于 NoF/SSD 源）。
- **staging 增量**：b−a 4MB ≈ +106µs、8MB ≈ +196µs（旧 +102/+201µs 对上）；d−c 4MB ≈ +90µs、8MB ≈ +213µs。
- **随机代价**：c 随机 S→R 4KB +28µs、1MB +175µs、4MB +172µs、8MB +140µs；d 随机模式与 c 几乎一致（128KB +80% vs +77%，1MB +70% vs +76%，4MB +51% vs +49%，8MB +24% vs +25%），说明 d 在 1/1 是 host staging。
- **d 小包（≤256KB）≈ c（−7.8%~+2.2%）**：小包 H2D copy 仅数~20µs，被 ~170–200µs NoF 基础时延掩盖；4MB/8MB 明显高于 c，符合预期，不需要复测。
- 吞吐换算自洽（如 d 4MB 8.82GiB/s ≈ 4MiB/442.7µs；d 8MB 10.07GiB/s 等）。

### 4.2 旧 4090D 参考值（5 盘、master 在 node3，旧代码）

| 场景 | 4MB S / R | 8MB S / R |
|---|---:|---:|
| a | 257.21 / 264.73 | 420.44 / 421.79 |
| c | 317.29 / 656.20 | 491.68 / 764.13 |
| b | 359.31 / 372.48 | 621.71 / 616.22 |
| d | 448.79 / 825.93 | 738.29 / 1099.15 |

新值与旧值重叠格（4MB/8MB，±25% 门禁）全部通过：
- b 4MB +6.8% / +2.8%；b 8MB +1.8% / +3.4%
- d 4MB −1.4% / −19.0%；d 8MB +5.0% / −12.3%
- a 4MB +8.1% / +5.6%；a 8MB +3.9% / +4.4%
- c 4MB +11.2% / −20.0%；c 8MB +14.4% / −8.1%
（差异来自 11 盘 vs 5 盘、master 在 node2 vs node3、新代码/新拓扑；新值不能与旧值直接混比，只作正确性/量级校验。）

### 4.3 旧项目关键结果速查

- 四场景 4MB 1/1（加锁后，旧 5 盘）：**a 257.21 / b 359.31 / c 317.29 / d 448.79**；1/16：a 2713.41 < c 3000.69 < b 3111.35 < d 4969.66；16/16 的 b/d ~44ms 是 256 个请求排队时长，不是单请求时延；a/c 16/16 要靠 BAR1 32G。
- 4MB 1/1 时延拆解（旧，non-pin）：a≈400 / b≈656（UB 180 + copy 414）/ c≈470 / d≈773（NoF→host 225 重尾 + copy 415）；E3-N pin 后 copy 336µs；E3-V/X 证明 UB 180µs 中约 67µs 是 wait 量化（`MC_STORE_UB_POLL_SLEEP_US=0` 可省）；无 GDR 时 host 模式 194.19µs/20.11GiB/s（但 host 模式不写 GPU，只作边界参考）。

---

## 5. 踩过的坑 / 必须知道的细节（对 NDR/NDS 最有参考价值）

1. **直写 DMA 不走计算核心 → 频率管理会误判空闲**（NVIDIA 上表现为 17s 后 HBM 掉到 405MHz/P8；SM 利用率恒 0 是正常现象，不是没干活）。NDR/NDS 上要单独观察 NPU 频率/功耗状态在持续 DMA 下是否会下降；若有类似 DVFS，需要找厂商提供锁频/保持高性能接口或测试前设置。
2. **设备显存分配类型影响注册**：VMM（`cuMemCreate+cuMemMap`，如 PyTorch caching allocator）指针 `cuPointerGetAttribute(CONTEXT)` 返回 SUCCESS 但 ctx=NULL；普通 `cuMemAlloc` 正常。直接写路径的注册函数必须处理这种语义（E3-CK 的 `cuCtxGetCurrent` 回退）。NPU 侧要确认自己的 device memory 分配类型（HBM 申请方式、PyTorch/torch_npu caching allocator）和注册 API 是否有同类“no per-pointer context / requirement”问题。
3. **GeForce vs 数据中心卡 / 自定义内核 / hook**：4090D 能 GDR 依赖 自编译 GDR 内核（含 `ummu_sva_matt_map_phys_sg`、`udma_nv_p2p_bridge.ko`）+ UMDK gdr 分支 + `libgdr_geforce_hook.so`（进程级 LD_PRELOAD，不落系统库/不改全局）+ BAR1 扩容。NPU 950PR 同样要确认：直接写是否被驱动/固件支持、是否需要特定内核模块/驱动/固件版本、是否存在“直写能力/窗口/注册上限”。
4. **注册上限与窗口**：4090D GPU peer 单段上限 220MiB（BAR1 256M），16/16 需要 1088MiB → 必须 BAR1 32G；host 段不受限但走 staging。NPU 侧要探明：单次 peer/direct 注册的最大 size、是否需要类似 BAR/window 扩容、多 buffer/高并发时是否要分批注册。
5. **staging 池必须 pinned，而且有两个池**：
   - 1/1（batch=1）只用 `client_buffer_allocator_` 池（2GiB），b/d 的 H2D 从它拷贝；
   - 16/16 还会用 UB staging 池（`MC_UB_STAGING_POOL_SIZE`，默认 1GiB；8MB 16/16 需要 4GiB），收益含两个池；
   - 不 pin 会每次 `cudaMemcpy` 走 pageable，copy 414µs vs pinned 336µs（差距巨大，b/d 会慢 40%+）；
   - pin 后必须有配对 `cudaHostUnregister`（E3-N 旧版 client 池缺 unregister，生产会泄漏；PR #16 已补）；
   - **d 必须带 `MC_UB_STAGING_POOL_PIN=1` + `MC_UB_STAGING_POOL_SIZE=2147483648`**，否则 d 的 S 会偏高约 30%（NOF-269 R3 教训）。
6. **staging 模式下 NoF 必须显式走 host staging 路径**：当前 yy 快照里 `gpu_mode=staging` 会让 NoF 选择 urma/cuda-domain；NoF worker 线程没有 CUDA context，`NofCudaPin` 回退也拿不到 ctx（NULL），逐 I/O 注册 100% 失败（NOF-269 初始 d 100% failed）。修法：`MC_UB_GPU_MODE=staging` 时 NoF 读跳过 GPU Direct → host temp + H2D，并整池向 NoF endpoint 注册 client host buffer 池（`RegisterMemoryForEndpoint`）；token 要在 teardown 排空 I/O 后、allocator 释放前清掉（PR #16）。
7. **bench 前置校验坑**：d 用 `--nof_whole_pool_register=false` 时，bench 的 `NofGpuLayoutSupported` 要求 value_size/chunk/inflight 都是 64KiB 倍数，导致 4KB/8KB/32KB 启动即被拒；c 因 whole-pool auto 不受影响；b 无 NoF 副本不受影响。临时解法是 `nof269_staging_smallsize_bench.patch`（仅 `gpu_mode=="staging"` 跳过该检查，PR #16 带上）。若 NDR/NDS 复用该 bench，注意对应的 NPU 布局/对齐校验。
8. **`--verify=false`** 只校验长度（原因见 §3.1）；不要拿它当内容正确性证明。
9. **慢窗口**：SSD target 开头 ~36MB/盘慢区；warmup 跳不过；必须 filler（140×3MiB=420MiB）或用 read_start_key 补丁；否则小包 10%+ 被污染。11 盘与 5 盘慢窗口大小不同，重建 target 需重测慢窗口。
10. **`rc=139`**：c/d bench 退出时 `SpdkInitiator` 析构阶段段错误，统计在 teardown 前已落盘；不要当作数据失败（但要在报告注明）。
11. **NUMA/盘/端口对齐**：全 N0 盘 + strip128 比混合盘快很多；UB 设备/端口/NIC 也有 NUMA/IODie 归属（`udmac0d1e2` IODie0/Socket0；`udmac1d1e2` IODie1）；不要把 reactor 当数据路径乱搬；NUMA 亲和 `numactl --cpunodebind=0` 影响时延。
12. **时刻确认时钟与独占**：golden 检查 `clocks.mem=10251`（P0/P2）；跑前/跑中抽查；他人高 CPU 进程会污染测量（按 utime/stime 增量判定）。历史有同事 client/kubelet/容器及自动任务在 node1/3 上活动的干扰教训。
13. **重启后的恢复清单**：`uname -r = 6.6.0-gdr_e3cf` → `reload_urma.sh` → HBM 锁 → BAR1 32G（`pci_unpreserve.ko` + resize + 重载 nvidia/bridge，绝不动 udma）→ target/master/provider 重建（node3 重启后 RAID0/hugepages/4457/nof_register/keys 全部要重建）→ 重新预填/filler。
14. **旧阶段实验结论别重复踩**：异步 staging（E3-AK）已否决；chunk 512K 无收益；RAID stripe 256K 变差；CQ moderation 不适用；16/16 busy poll 无收益且 CPU×2.6；`--gpu_mode=gdr-peermem` 时 `MC_UB_STAGING_POOL_SIZE` 默认（不走 staging）；`MC_NOF_GPU_REG_MODE=peer` 只给 c，不要给 d。

---

## 6. 给 NDR/NDS（NPU）项目的对照检查清单

把 GDR/GDS 的做法翻译到 NPU，建议按这个顺序推进（避免一上来就改大代码）：

### 6.1 概念对照

| GDR/GDS（4090D） | NDR/NDS（Ascend 950PR）待确认项 |
|---|---|
| GPU 显存（HBM），`cudaMalloc`/VMM `cuMemCreate` | NPU HBM 分配方式（torch_npu/驱动 API？）、是否 VMM 风格、指针注册语义 |
| GDR：NIC/UB → GPU HBM 直写 | NDR：远端内存 → NPU HBM 的直接写路径（哪条硬件/驱动能力） |
| GDS：NoF/NVMe-oF(URMA) → GPU HBM | NDS：SSD/NoF → NPU HBM 的直接写路径 |
| `--gpu_mode=gdr-peermem`、`peermem` 注册、`MC_NOF_GPU_REG_MODE=peer` | NPU 版直写模式/分支是否存在？Mooncake 当前 Ascend 相关代码与 device runtime 抽象（`mooncake-store/src/device/`、`nof/nof_memory_domain.*`、`real_client.cpp` 里 `FindDeviceForPointer`/`scatter_host_to_maybe_device` 等）如何适配？ |
| E3-CK：`NofCudaPin` VMM ctx 回退 | 等价注册入口是否有同类坑（ctx/内存句柄/对齐/页大小） |
| GDR 内核 + UMDK `gdr` 分支 + `libgdr_geforce_hook.so` | NPU 是否需要特定内核模块/驱动/固件/用户态库；950PR 与 URMA/UB 网络的兼容性 |
| HBM 锁频 `nvidia-smi -pm 1 -lmc 10501` | NPU 频率/功耗策略在持续 DMA 下是否掉性能；如何监控与固定 |
| BAR1 32G / GPU peer 220MiB 上限 | NPU 直写注册上限/窗口（单段最大 size、是否需要扩容/分批） |
| Host staging：`cudaHostRegister` pin 两个池 + `cudaMemcpy H2D` | NPU 的 host staging pin 机制 + H2D copy API（是否也有 pageable/pinned 差异、必须成对释放） |
| `MC_UB_GPU_MODE=staging` 分支、`NofStagingRequested` | NPU staging 模式如何选择与区分（避免直写/中转路径混淆） |
| Bench `stress_cluster_bench` 的 gpu_mode/cuda 分支 | NPU 构建参数（是否 USE_CUDA/其他后端）、bench 的 buffer 分配/拷贝/校验如何适配 |

### 6.2 建议第一步（在 node5 + node3 上）

1. **盘点 node5**：OS/内核/架构、950PR 型号/数量/NUMA/PCIe 链路、驱动/固件/CANN 版本、内存（HBM/主机）容量、网卡/UB 设备与拓扑、可用磁盘；node3 上当前 target 配置、端口占用、是否可借用做对端（用户说 node3 现在其他项目用，先确认）。
2. **先跑通裸能力原语**（对应旧项目 E3-CF/E3-CG：先 `urma_perftest write_lat_gpu --gpu-mode=peermem`，再 SPDK `urma_perf`，最后 Mooncake）。在 Mooncake 前，用一个最小程序/NPU 工具验证“对端内存/SSD → NPU HBM 的直接写”是否能在 950PR 上工作、需要什么库/环境、怎么证明真的直写（对应我们的 `staged_bytes=0`/`cuda_io>0` 门禁，比如 NPU 侧的 DMA/io 计数、peer/registered 标志）。
3. **核对 Mooncake 现有 NPU 抽象**：在 `_tmp_yy_1214` 上搜 Ascend/`USE_ASCEND`/device accelerator/NoF memory domain 代码，确认哪些已支持、哪些需要像 E3-CK 那样补一个小的注册/回退修复、以及 bench 是否有对应 NPU 模式（或其 `gpu_mode` 只覆盖 CUDA）。
4. **照搬测试框架**：9 档 size、顺序/随机、`avg/P50/P90/P99/P99.9/P99.99`、`failed`、直写/中转门禁、pilot 定 N、慢窗口 filler、每轮抽时钟；先做 4MB 单并发与旧/预期值对照，再做全矩阵。
5. **重点防坑**：先验证直写路径真的是直写（不看参数只看日志/计数）；检查持续 DMA 下 NPU 频率/性能是否衰减；确认 host staging 的 pin/copy 成本与配对释放；若走 NoF/SSD，确认慢窗口与 chunk/strip 切分；小包和大包分开看。
6. **如果出现卡点**：不必重复我们走过的全部弯路，可以直接向用户要本交接文档/旧 HANDOVER 的具体章节（E3-* 任务、回执、原始命令/日志），或让用户转问我们这边（另一 dev agent）。

---

## 7. 已知缺口 / 待办

- **PR #16 验证暂缓**：node3 被其他项目占用；等空闲后需要重编 PR 分支（`feat/nof-host-staging @ de9edcda`）并做编译 + b/d 冒烟回归（至少 d 4MB、b 4MB + 小尺寸），因为 NOF-269 实跑的是 v2 单 `get_into` 路径，PR #16 的 batch/multi-buffer 与 token teardown 尚未实机验证。
- NOF-268 最终 6/6 回执的完整归档段落当时未逐行读取/归档（结果已在 HANDOVER 记录并判过；不涉及新数据）。
- 旧项目 E3-DJ/E3-DK（相对位置测试：盘位与 NUMA 系统扫描）只是设计、未见完整结果；盘/NUMA/strip 未完全解耦。
- 旧项目 `pci_unpreserve.ko` 源码/ko 在测试侧 E3-DE 产物目录（本机 `D:\gds性能` 未找到副本，node1 上应仍有）。
- Node5（Ascend 950PR）全部信息待补充（见 §6.2 第 1 步）；本文档不包含 node5 任何已实测结论。
- 更早历史任务（第一组 V100、各阶段 NOF-*）在 `D:\mooncake nof vsegment\HANDOVER.md` / `D:\gds性能\handover-repo\HANDOVER.md`，需要时可直接搜任务号/关键词；本文档聚焦 GDR/GDS。

---

## 8. 推荐阅读顺序

1. 本文档 §0–§2（背景 + 仓库 + 硬件/内核）。
2. `D:\gds性能\node1&3测试\GDR编译部署_自维护仓库_20261111.md`（如果要自己搭直写环境）。
3. `D:\gds性能\node1&3测试\node1重启后必做_BAR1_32G与HBM锁_20261116.md` + `场景a_1to1时延阶跃崩塌_定位与解决_20261112.md`（NVIDIA 侧两个最关键的“环境会骗你”案例）。
4. `D:\mooncake nof vsegment\taskbooks\NOF-268.md`（测试设计与门禁/慢窗口）和 `NOF-269.md`（staging 修复细节/环境变量）。
5. `D:\mooncake nof vsegment\第七阶段-代码&文档\gdr项目优化点\README.md`（优化点总表与归因边界）。
6. `D:\mooncake nof vsegment\HANDOVER.md` 尾部（NOF-268/269 最终回执与数据、PR #16），以及 `D:\gds性能\handover-repo\HANDOVER.md`（旧 E3-* 全文备查）。
