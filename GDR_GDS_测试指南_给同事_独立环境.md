# 在 node1 / node3 上测 GDR/GDS：同事独立环境指南

> 日期：2026-12-30
> 面向：想在 node1（4090D）+ node3（target/memory provider）上自行测 GDR/GDS 的同事及其 Agent。
> 目标：让你用**自己的账号、自己的目录、自己的端口、自己的数据**把 GDR/GDS 跑起来，不碰 `l00955908` 的账号/目录/进程/端口。
> 配套总背景：`GDR_GDS_项目交接_给NDR_NDS.md`（本仓同目录，已推送 handover 仓）；测试细节：`taskbooks/NOF-268.md`、`taskbooks/NOF-269.md`；旧项目完整记录：`https://github.com/liangxu2000/mooncake-nof-bench-handover` 的 `HANDOVER.md` 及 `node1&3测试\GDR编译部署_自维护仓库_20261111.md`、`node1重启后必做_BAR1_32G与HBM锁_20261116.md`。

---

## 1. 硬性边界（先读，避免互相踩）

1. **不要用 `l00955908` 账号登录**，不要读写 `/home/l00955908`（包括 `nof268_run`、`nof269_run`、`nof268_src`、脚本、日志、备份目录）。
2. **不要复用我们测试的端口**（见 §2.3）；不要 kill/干扰 `l00955908` 或我们测试 agent 启动的 `mooncake_master`、`etcd`、`stress_cluster_bench`、`nvmf_tgt`/SPDK target、memory provider 等进程。
3. **不要碰**：`NOF-241` 相关（端口 `50181/50182/12383`）、node3 的 `4420/4422`、node4（备用，默认不动）。
4. **GPU 只有一张（node1 4090D）**、node3 的 NVMe/内存/CPU 和 node1 的 GDR 内核/模块是**节点级共享资源**：不能和我们同时跑性能测试（会互相污染）。动手前先向 **test agent**（跑测试的 QA agent）确认当前窗口和资源释放情况。
5. **node3 近期还被其他项目临时占用过**（用户 2026-12-26 说明），用前也要和用户/test agent 确认。
6. **不要重启 node1/node3**（需用户批准）；**绝不 `rmmod udma`**（node1 会挂死）；不要用同事的 `unload_nv.sh`；不要改 BIOS/RAID 绑定/全局内核/系统库（只做你自己目录和你的进程/端口范围的操作）。
7. 需要修改节点级共享状态（HBM 锁、BAR1、kernel module、RAID 盘绑定、hugepages 等）前，先和 test agent 确认当前是否已有/是否需要恢复。

---

## 2. 现状与资源规划

### 2.1 节点角色（当前 GDR/GDS 测试环境）

| 节点 | IP | 角色 | 说明 |
|---|---|---|---|
| node1 | `141.61.84.245` | GDR/GDS 客户端 | RTX 4090D ×1（24GB，BDF `0000:27:00.0`，Gen4 x16，NUMA0）；已运行 GDR 内核 `6.6.0-gdr_e3cf`；308 核 / 2261GB |
| node2 | `141.61.84.247` | 当前我们的 master + etcd（非 HA） | 我们测试用的 `50095/9095/8125/12397/12398` 端口在上面 |
| node3 | `141.61.84.149` | 当前我们的 NoF target（11×7TB NVMe RAID0 strip128，4457）+ memory provider | 无 GPU；约 2.26T 内存；旧阶段为 5 盘（`21,22,28,29,2a`，全 N0） |
| node4 | `141.61.84.151` | 备用 | 默认不用 |

> 我们上次（2026-12-23~25）测完**没有清理集群**：master/etcd/target 仍在 node2/node3 运行，NoF 段里仍有约 290 万 keys。是否已停、是否可停，**先问 test agent**。

### 2.2 你自己的资源规划（建议）

| 项 | 建议 |
|---|---|
| 账号 | 你自己的系统账号（不要用 `l00955908`） |
| 工作根目录 | 自己 home 下新建，例如 `~/gdr_gds_<你的名字>/`：`src/`（源码）、`build/`（构建）、`run/`（日志/数据/脚本）、`runtime/`（拷出来的 hook/UMDK 库） |
| 集群 | 自己起一套隔离的 etcd + master + memory provider + NoF target + 自己的段名/keys（不要复用我们的 master/段/keys） |
| 时间 | 与 test agent 约独占窗口（我们跑测试时不要同时跑；node3 其他项目也要避让） |
| 数据盘 | 不能和我们的 target 共用同一批盘；要么等 test agent 释放我们的 target/盘，要么用另外空闲的盘（先让 test agent 确认盘归属/BDF/NUMA） |

### 2.3 端口规划

**禁止使用（我们的现有端口 / 历史保留）**：

- node2：master RPC `50095`、metrics `9095`、metadata `8125`、etcd `12397/12398`
- node3：NoF target `4457`、历史保留 `4420/4422`
- NOF-241：`50181/50182/12383`
- 另外任何 `ss -ltnp` 显示已被占用的端口都不要用

**建议给自己选一套高位空闲端口（示例，启动前用 `ss -ltnp` 在 node1/node2/node3 逐一确认未占用）**：

| 用途 | 示例端口 |
|---|---|
| etcd client / peer | `12387` / `12388` |
| master RPC | `50295` |
| master metrics（bench `--master_admin_port`） | `9295` |
| metadata | `8425` |
| node3 NoF target listener（client `MC_NOF_PORT` 同值） | `4477` |
| memory provider / 其他监听 | 另选高位空闲端口（按你实际启动方式） |

> 端口只是示例；**在回执/脚本里记录实际值**，并确保所有组件（master 参数、metadata URL、bench 参数、`MC_NOF_PORT`、`nof_register` 注册串）一致。

---

## 3. node1 前置检查（GDR 运行环境）

这些是**节点级已配置**的环境，先只读检查，不要随便重装/重编（重装内核/驱动/重启需要用户批准）：

```bash
uname -r                                   # 期望 6.6.0-gdr_e3cf
nvidia-smi                                 # 期望 4090D 正常，注意有无其他进程占用 GPU
lsmod | grep -E 'udma|nvidia|uburma|ubcore' # 期望 udma / udma_nv_p2p_bridge / nvidia / nvidia_peermem / uburma 等
nvidia-smi --query-gpu=clocks.mem,pstate --format=csv
lspci -vv -s 27:00.0 | grep -A1 'Region 1'  # 16/16 才需要 32G；1/1 可先不扩
```

- **GDR 内核**：`6.6.0-gdr_e3cf`（自编译内核，含 `ummu_sva_matt_map_phys_sg` 和 `udma_nv_p2p_bridge.ko`）。启动默认内核应为它；如果不是，先问 test agent/用户，不要自行改 grub/重启。
- **urma 模块**：`/opt/ubbase.sh` 开机会自动装载 `udma` + `udma_nv_p2p_bridge` 等；每次重启后还要执行 urma 模块的 `reload_urma.sh`（路径问 test agent，或见旧文档 `GDR编译部署_自维护仓库_20261111.md`）。`udma` 只能 `modprobe`，**不要 `rmmod udma`**。
- **HBM 锁频（每次重启/上电后必做，否则 60s 内会掉频）**：

  ```bash
  sudo nvidia-smi -pm 1
  sudo nvidia-smi -lmc 10501
  nvidia-smi --query-gpu=clocks.mem,pstate --format=csv   # gate: 10251 MHz，P2/P0；不能是 405/P8
  ```

  回退：`sudo nvidia-smi -rmc && sudo nvidia-smi -pm 0`。测试期间跑前/跑中/跑后抽查，掉频该轮作废。
- **BAR1 32G**：只有高并发（16/16 的 1088MiB 一次性 GPU peer 注册）才必须；**1/1 单线程测试不是必需**。如果只测 1/1，保持现状即可；如果以后要测 16/16，再按 `node1重启后必做_BAR1_32G与HBM锁_20261116.md` 做（每次重启后失效，需卸 `udma_nv_p2p_bridge` + nvidia，绝不卸 udma）。
- **GDR 用户态运行时（必须，且不能引用 `/home/l00955908`）**：
  - 4090D 需要 `libgdr_geforce_hook.so`（进程级 `LD_PRELOAD`）+ 配套 UMDK GDR 版库（`liburma*.so`，`LD_LIBRARY_PATH`）。
  - 原始来源：同事目录 `/home/tong/umdk_gpu_isolated/lib/`（含 `libgdr_geforce_hook.so`、`run.sh`、`urma_perftest`）或我们已拷出的副本（在 `l00955908` 目录，**你不能直接用**）。
  - 做法：让 **test agent** 确认可读来源、校验 md5，并把 hook/UMDK 库**复制到你自己的 `~/gdr_gds_<你的名字>/runtime/`**；不要改原始目录/权限，不要写系统 `/usr/lib64`。
  - 运行 bench 时必须带 `LD_PRELOAD=<你的 runtime>/libgdr_geforce_hook.so` 和 `LD_LIBRARY_PATH=<你的 runtime>`；跑前用 `/proc/<pid>/maps` 或日志 `[gdr-geforce]` 确认 hook 生效。
  - 当前主线源码已包含 E3-CK（VMM ctx 回退），**不需要**旧文档里的 ctx 回退 `LD_PRELOAD` shim。

---

## 4. 代码与构建（自己的目录，自己编）

### 4.1 代码来源（公开）

- 目标基线：`yyyuanhao426-hash/Mooncake` · `supercache-snapshot-nof` @ `ed89beb7`（PR #14 合入后）
- fork 等价快照：`liangxu2000/Mooncake` · `feat/nof-vsegment-1214` @ `1d503da2`（代码树与 ed89beb7 完全一致）
- **a/c（直写）**：用上面基线即可，不需要额外业务补丁（已含 E3-CK、`--gpu_mode=gdr-peermem`、`MC_NOF_GPU_REG_MODE=peer`）。
- **b/d（CPU 中转）**：该基线本身缺 staging 修复，需要额外补丁（二选一）：
  1. 在基线上打 handover 仓的 `patches/nof269_staging_fix.patch`（md5 `07dfd1cc8afea8ad19c0635fd166d05b`）+ `patches/nof269_staging_smallsize_bench.patch`（md5 `45f992f5b44d1f5546edcde0ed0537ca`，测 d 的 4KB/8KB/32KB 需要）——这是我们 NOF-269 实跑验证过的组合；
  2. 或直接用 fork 分支 `liangxu2000/Mooncake` · `feat/nof-host-staging` @ `de9edcda`（PR #16，补齐了 batch/multi-buffer 与注册生命周期，但**尚未实机重编/验证**；如需稳妥先用方案 1）。
- 源码获取方式：node 无外网时参考旧项目的 Windows 中转（clone/tarball → scp）；具体可问 test agent 当时怎么取代码（`_tmp_yy_1214` 在 Windows 本机有副本，也可以问 test agent 如何导出）。

### 4.2 构建要求

- 必须是 **GPU 构建**：`USE_CUDA=ON`、`USE_UB=ON`、NoF URMA/GPU Direct 相关开关（`USE_NOF`、`USE_NOF_URMA`、`USE_NOF_GPU_DIRECT` 等），并链接好 SPDK / UMDK / CUDA / etcd（vendor 或离线）。
- 至少需要构建/使用：`mooncake_master`、`mooncake_client`（库）、`stress_cluster_bench`、`nof_register`（或等价的 NoF 段注册工具）。
- **精确的 cmake 配置参数、build 目录、依赖路径（SPDK/UMDK/CUDA/etcd）、ninja 目标、编译耗时、生成的二进制 md5 在 test agent 的 node1 构建脚本/CMakeCache 里**——你拿不到 `l00955908` 的目录，**请让 test agent 把构建命令/CMakeCache 摘要/二进制 md5/ldd 导出给你**（见 §7）。
- 记录：源码 commit、补丁 md5、构建命令、`stress_cluster_bench`/`mooncake_client`/`mooncake_master` 的 md5；这些是结果可复现的必要信息。
- 注意：源码从 Windows 拷到 Linux 若带 CRLF，打补丁用 `patch -p1 --binary` 或先转 LF；Linux 下直接 clone 则一般没问题。

---

## 5. 自己起一套隔离集群（端口/段/数据都是你的）

> 下面只列**口径与必填项**；我们实际使用的 master/etcd/provider/target 启动脚本在 `l00955908` 目录，**请让 test agent 导出一份“脱敏启动/停止命令模板”给你**（见 §7），不要直接复用我们的端口/段名/keys。

### 5.1 组件与要求

1. **etcd**（自己新建 datadir、自己端口，例如 `12387/12388`）。
2. **master**（单 master 非 HA：`enable_ha=false`，不启用 oplog；自己的 RPC/metrics/metadata 端口；记录 PID/health/metrics 地址；bench 的 `--master_admin_port` 填你的 master metrics 端口）。
3. **node3 memory provider（a/b 需要）**：`--protocol=ub --global_segment_size=<容量>`（容量按 `ceil(N×size/0.85)` 估算，或先用小段做 pilot）；记录段名/容量/PID；读端 `gdr-peermem` 强制自己 `global_segment_size=0`，不要用读端注册段。b 每档测完停 provider 重建，避免残留。
4. **node3 NoF target（c/d 需要）**：
   - 磁盘：不能用我们的 11 盘 target 正在用的盘；先让 test agent 确认盘归属，等你独占窗口或换空闲盘。
   - RAID0 `strip_size_kb=128`（`-z 128`）；listener 用你自己的端口（示例 `4477`）；`max_io=4194304`（`-O 4194304`）；capsule=urma（`SPDK_URMA_CAPSULE_TRANSPORT=urma`）；namespace 容量足够（如 4096GiB 量级，数据占用 <85%）；记录 BDF/NUMA/online 盘数/strip 复核证据。
   - hugepages：与 test agent 确认当前值/是否需要调整（旧 5 盘时 7168，当前 11 盘配置问 test agent）。
   - target 起好后，用 `nof_register` 注册 **1 条** NoF 段到**你的 master**（自己的 NQN/endpoint/capacity/descriptor）；记录注册串。
5. **客户端（node1）**：你自己的 build 目录 + 你的 runtime（hook/UMDK）。

### 5.2 预填（writer，host 模式，node3 上跑或按你们脚本）

```bash
# a/b 用 memory 源；c/d 用 NoF 源。注意 --segments / --nof_segments 填你自己的段名
stress_cluster_bench --scenario=segment_write --role=writer \
  --replica_num=<a/b:1 | c/d:0> --nof_replica_num=<a/b:0 | c/d:1> \
  --global_segment_size=0 --segments=<你的 memory 段> / --nof_segments=<你的 NoF 段> \
  --master_admin_port=<你的 master metrics 端口> --value_size=<size> --num_keys=<N> \
  --batch_size=1 --key_include_value_size=true --verify=false --wait_seconds=0
```

- **c/d 的慢窗口（必须处理）**：NoF 段开头先写 filler `--value_size=3145728 --num_keys=140`（140×3MiB=420MiB，覆盖 11 盘约 396MB 慢区），再写正式 key；`--warmup_keys=45` 不能跳过慢窗口。重建 target 后要重做 filler，并用探针确认慢窗口。
- key 后缀 `_vs<size>` 让 9 档互不覆盖；每档 N 按 pilot 定（`N = ceil(max(qps_seq, qps_rand) × 60 × 1.15)`），一轮 60s 内不能回绕。

---

## 6. 测试口径 / 命令 / 门禁（可直接复用）

### 6.1 四场景读命令模板（node1）

公共 env：

```bash
MC_HIFREQ_LOG_SAMPLE_RATE=0
MC_STORE_LOCAL_HOT_CACHE_SIZE=0
SPDK_URMA_MAX_IO_SIZE=4194304
MC_SLICE_SIZE=1048576
MC_STORE_UB_POLL_SLEEP_US=0
LD_PRELOAD=<你的 runtime>/libgdr_geforce_hook.so
LD_LIBRARY_PATH=<你的 runtime>
# 命令前缀：numactl --cpunodebind=0
```

```bash
# a：GDR + memory 源（直写）
stress_cluster_bench --scenario=segment_read --role=reader \
  --gpu_mode=gdr-peermem --protocol=ub --gpu_device=0 \
  --replica_num=1 --nof_replica_num=0 --global_segment_size=0 \
  --segments=<你的 memory 段> --master_admin_port=<你的 metrics 端口> \
  --value_size=<size> --num_keys=<N> --batch_size=1 --num_threads=1 \
  --duration=60 --warmup_keys=45 --statis_interval=5 \
  --shuffle_seed=<0 或非0> --key_include_value_size=true --verify=false \
  --local_buffer_size=2G

# c：GDS + NoF 源（直写；额外 env：MC_NOF_GPU_REG_MODE=peer、SPDK_URMA_CAPSULE_TRANSPORT=urma、MC_NOF_PORT=<你的 target 端口>）
stress_cluster_bench --scenario=segment_read --role=reader \
  --gpu_mode=gdr-peermem --protocol=ub --gpu_device=0 \
  --replica_num=0 --nof_replica_num=1 --global_segment_size=0 \
  --nof_segments=<你的 NoF 段> --master_admin_port=<你的 metrics 端口> \
  --value_size=<size> --num_keys=<N> --batch_size=1 --num_threads=1 \
  --duration=60 --warmup_keys=45 --statis_interval=5 \
  --shuffle_seed=<0 或非0> --key_include_value_size=true --verify=false \
  --local_buffer_size=2G        # 8MB 用 4G

# b：staging + memory 源（需打 staging 补丁；env 追加 MC_UB_STAGING_POOL_PIN=1、MC_UB_STAGING_POOL_SIZE=2147483648）
# --gpu_mode=staging --protocol=ub --replica_num=1 --nof_replica_num=0

# d：staging + NoF 源（需打 staging 补丁；env：SPDK_URMA_CAPSULE_TRANSPORT=urma、MC_NOF_PORT=<你的 target 端口>、
#    MC_UB_STAGING_POOL_PIN=1、MC_UB_STAGING_POOL_SIZE=2147483648、MC_SLICE_SIZE=1048576、MC_STORE_UB_POLL_SLEEP_US=0；
#    不设 MC_NOF_GPU_REG_MODE=peer）
# --gpu_mode=staging --protocol=ub --replica_num=0 --nof_replica_num=1 --nof_whole_pool_register=false
```

- 9 档：`4KB 8KB 32KB 64KB 128KB 256KB 1MB 4MB 8MB`；顺序 `--shuffle_seed=0`，随机用非 0 seed；指标 avg/P50/P90/P99/P99.9/P99.99（不记 Min/Max）、GiB/s、Total queries、failed。
- `--verify=false` 只校验字节数（key 后缀与 KeySeed 冲突导致 verify=true 误报），内容一致性未验证。

### 6.2 门禁（必须看日志，不看参数名）

- **HBM**：跑前/中/后 `clocks.mem=10251`（P0/P2），掉 405/P8 作废。
- **a 直写**：`Measurement phase=segment_read_duration path=ub ... direct_read_submitted_bytes/direct_read_success_bytes` 覆盖读取，`staged_bytes=0`。
- **c 直写**：`path=nof`、`cuda_io_submitted > 0` / `cuda_io_success` 覆盖读取、`staged_bytes=0`、`peer_memory` 注册成功（非 staging）。
- **b/d staging**：日志 `Set MC_UB_GPU_MODE=staging`、`[staging-pin] cudaHostRegister client buffer pool OK size=...`；d 还要 `[nof-staging]` 两条 + `host_io>0 / cuda_io=0 / peer_memory=0 / accelerator_attempts=0`；d 不带 `MC_UB_STAGING_POOL_PIN=1` 会慢约 30%。
- **rc=139**：c/d bench 退出时析构段错误（统计已落盘），不是测试失败，但要在报告注明。

### 6.3 参考值（4090D 1/1，当前主线；µs，avg；S/R）

| size | a | c | b | d |
|---|---:|---:|---:|---:|
| 4MB | 278.07 / 279.64 | 352.86 / 524.75 | 383.90 / 382.99 | 442.73 / 669.27 |
| 8MB | 436.80 / 440.40 | 562.61 / 702.29 | 633.05 / 637.28 | 775.52 / 964.01 |

- 旧 4090D（5 盘、master 在 node3）4MB S/R：a 257.21/264.73，c 317.29/656.20，b 359.31/372.48，d 448.79/825.93；你的结果应满足排序 a < c < b < d、b>a、d>c，且与旧值同量级（差异来自盘数/拓扑/代码）。
- 完整 9 档表、数据切分（NoF chunk 128KiB / RAID strip 128KiB / UB slice 1MiB）和详细坑清单见 `GDR_GDS_项目交接_给NDR_NDS.md` §3–§5。

---

## 7. 缺少的信息 → 向 test agent 索要的清单

以下信息在 `l00955908` 的目录/运行环境中，你无权/不应直接访问，请让用户转交或按你们约定方式向 **test agent** 要（建议让 test agent 把命令/脚本导出成文本或放到你的目录）：

1. **当前集群状态**：我们 NOF-268/269 的 master/etcd/target/memory provider 现在是否还在运行？PID、端口、node3 盘占用情况、keys 数量、`evicted`；**你的测试窗口内能否停掉/释放我们的集群和盘**？node3 其他项目占用情况。
2. **node1 GDR 运行时**：`libgdr_geforce_hook.so` 和 UMDK GDR 库的**可读来源路径、md5、run.sh/环境变量**，以及能否复制到你的 `~/gdr_gds_<你的名字>/runtime/`；当前 `uname -r`、`lsmod`、HBM 锁状态、BAR1 状态；你是否有 sudo 权限执行 `nvidia-smi -lmc`/`insmod` 等，或需要 test agent 代执行。
3. **构建方法**：源码获取方式（网络/中转/已有 tarball）、完整 cmake 配置参数/CMakeCache 关键项、依赖路径（SPDK、UMDK、CUDA、etcd/vendor、Go 等）、构建目录与耗时、需要构建的目标、生成二进制（`stress_cluster_bench`/`mooncake_client`/`mooncake_master`/`nof_register`）的 md5 和 `ldd`。若 test agent 能提供脱敏的构建脚本更好。
4. **启动/停止命令模板（脱敏）**：etcd、master、node3 memory provider、SPDK NoF target（含 11 盘或你可用盘的 vfio 绑定、RAID0 创建/`-z 128`/`-O 4194304`/`-N`/`-L`/hugepages、target 启动参数）、`nof_register` 注册串、writer 预填命令、以及收尾清理/回退步骤。**请把端口改成你自己的（§2.3）**。
5. **node3 磁盘状态与分配**：11 块 7T NVMe 的 BDF/NUMA/当前 vfio/RAID0 归属；你能否用全部或部分盘、是否要重建 RAID0、重建/回退命令；hugepages 当前值。
6. **测试补丁与脚本**：确认可用 `liangxu2000/mooncake-nof-vsegment-handover`（public）里的 `taskbooks/NOF-268.md`、`taskbooks/NOF-269.md`、`patches/nof269_staging_fix.patch`、`patches/nof269_staging_smallsize_bench.patch`；以及旧项目 `https://github.com/liangxu2000/mooncake-nof-bench-handover` 的 `HANDOVER.md` 和 `node1&3测试` 文档（公开可拉）。如果 test agent 有现成的 pilot/prefill/统计脚本，可请他给一份脱敏副本。
7. **权限与协作**：node1/node3 的登录/免密/sudo 权限；是否允许你重启（应不允许）；共享节点上的独占窗口怎么约、找谁确认。

> 建议开场直接把上面 1–7 发给 test agent（或用户转交），拿到答复后先写进你自己的 `run/README` 再开测。

---

## 8. 收尾 / 合规

- 停掉你自己的 master/etcd/target/provider/client，释放你自己的端口和段；不要留下 bench 进程。
- 不动我们的进程/目录/端口/数据；不恢复/修改共享环境（除非你改过，改过要还原：HBM 锁、BAR1、RAID、hugepages、vfio 等）。
- 记录收尾快照：进程/端口/GPU 时钟/`lsmod`/盘状态/keys。
- 不要用 `pkill`/`killall` 无差别清场；不要碰 sshd/systemd/网络/kubelet/容器运行时；**绝不 `rmmod udma`**。
