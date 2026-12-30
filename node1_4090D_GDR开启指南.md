# 在 node1 上开启 RTX 4090D GDR 能力（完整操作手册）

> 日期：2026-12-30
> 适用节点：node1（`141.61.84.245`，RTX 4090D ×1，aarch64，openEuler 24.03-LTS-SP4）
> 目标：让 node1 具备 **GDR/GDS 直写**能力（对端 UB/URMA 或 SPDK NoF 的数据直接写进 4090D 显存，不经 host staging），并能跑通 Mooncake 的 a（GDR+memory）/ c（GDS+NoF）场景。
> 依据：`D:\gds性能\node1&3测试\GDR编译部署_自维护仓库_20261111.md`、`node1重启后必做_BAR1_32G与HBM锁_20261116.md`、`场景a_1to1时延阶跃崩塌_定位与解决_20261112.md`，以及旧项目 HANDOVER（E3-CF/E3-CG/E3-CJ/E3-CK/E3-DE 等）。

---

## 0. 总览：GDR 能力由哪几块组成

| 层 | 内容 | 是否节点级/重启失效 |
|---|---|---|
| ① 内核 | 自编译 GDR 内核 `6.6.0-gdr_e3cf`（导出 `ummu_sva_matt_map_phys_sg`，带 `udma_nv_p2p_bridge.ko`） | 装好后默认启动项；切内核要重启 |
| ② 内核模块 | urma 模块（`udma`、`udma_nv_p2p_bridge`、`uburma`、`ubcore`、`ubagg`、`ipourma`）+ nvidia / nvidia_peermem | `reload_urma.sh` 每次重启后手动跑；`/opt/ubbase.sh` 开机自动装 udma/bridge、nvidia 自动加载 |
| ③ 用户态 | UMDK `gdr` 分支（`liburma*.so`、`urma_perftest`）+ **`libgdr_geforce_hook.so`**（进程级 `LD_PRELOAD`，4090D GDR 的命门） | 每次进程启动带 env；不改系统库 |
| ④ GPU 运行状态 | **HBM 锁频**（必须，防 17s 后掉到 405MHz/P8）+ **BAR1 32G**（仅高并发 16/16 需要；1/1 不必需） | 每次重启后必须重做 |
| ⑤ 业务代码 | Mooncake 主线已含 GDR 直写路径 + E3-CK（VMM 显存 `NofCudaPin` 回退）；GPU 构建（USE_CUDA + USE_UB + NoF URMA/GPU Direct） | 随代码仓 |

**安全红线（全程遵守）**：
- **绝不 `rmmod udma`**（node1 会挂死、管理网断）；只卸 `udma_nv_p2p_bridge` + nvidia。
- **不要用同事的 `unload_nv.sh`**（漏卸 bridge，还会 stop kubelet）。
- **任何 reboot 前必须经用户确认**（同事/其他项目可能共用机器）；重启前查电源（BMC 历史 `PSU2 无输入 / Health=Critical`）。
- 不 kill 他人进程；不动别人的盘/端口；不写系统库/不改全局软链（hook/UMDK 用进程级 env 或自己目录）。
- 遇到需要改 BIOS/重装驱动/重启等高风险动作，先停下回报确认。

---

## 1. 先检查 node1 现状（如果现成环境还在，只看这一节）

```bash
# 1) 内核：必须 6.6.0-gdr_e3cf
uname -r
grep ummu_sva_matt_map_phys_sg /lib/modules/$(uname -r)/build/Module.symvers   # 必须有导出符号

# 2) 模块/驱动：udma + bridge + nvidia/peermem 已加载
lsmod | grep -E 'udma|nvidia|uburma|ubcore|ubagg|ipourma'
dmesg | grep -E 'GPU P2P ops registered|pci_unpreserve' | tail -5

# 3) GPU 正常、无其他进程占用
nvidia-smi
# 4) HBM 锁频（gate：10251 MHz，P2 或 P0）
nvidia-smi --query-gpu=clocks.mem,pstate,persistence_mode --format=csv

# 5) BAR1（1/1 可忽略；16/16 需 32G）
lspci -vv -s 27:00.0 | grep -A1 'Region 1'
cat /sys/bus/pci/devices/0000:27:00.0/resource1_resize

# 6) 关键模块版本/设备
cat /sys/module/udma/version 2>/dev/null || modinfo udma | head -5
ls -l /dev/uburma* /dev/ubep* 2>/dev/null
```

- 若 `uname -r` 不是 `6.6.0-gdr_e3cf`：说明当前在内核/原厂基座，需要重启进 GDR 内核（先按 §2 确认内核已安装、grub 有该条目，再请用户确认后 `grub2-reboot`）。
- 若 HBM 不是 10251/P0 或 P2：执行 §6 HBM 锁频。
- 若 `nvidia-smi` 报错：可能是新内核下 nvidia 驱动未匹配（见 §3 末尾）。
- 若 lsmod 缺 `udma`/`udma_nv_p2p_bridge`：执行 §4 的 `reload_urma.sh`（每次重启后都必须执行）。
- 若 BAR1 是 256M：1/1 测试可先继续；要测 16/16 再做 §7。

---

## 2. 从零构建/安装 GDR 内核（已经装好可跳过）

**来源仓库（同事维护、已验证）**：
- kernel：<https://gitcode.com/HaoyuWang2001/kernel>，分支 `openEuler-24.03-LTS-SP4-gdr`（fork 自 openeuler，初始 commit `9e7b708a`，对应原厂 `6.6.0-159.4.2.153.20260624.9e7b708a0357.oe2403sp4.aarch64`）
- umdk：<https://gitcode.com/HaoyuWang2001/umdk>，分支 `gdr`

**前置检查**：
```bash
arch                       # aarch64
rpm -q libummu-devel libummu
ls /usr/src/nvidia-575.57.08/nvidia/nv-p2p.h /usr/src/nvidia-575.57.08/Module.symvers
df -h /boot                # 历史上 /boot 曾被 kdump initramfs 占满，先确认有空间
```
> node1 原运行驱动是 575.64.05，但 `/usr/src/nvidia-575.57.08` 的头/符号表可用（E3-CA 已验证 nvidia_p2p 符号 CRC 跨小版本匹配）。若 node 无外网，按旧项目方式经公司代理/Windows 中转取源码。

**编译内核**：
```bash
git clone --depth=1 -b openEuler-24.03-LTS-SP4-gdr https://gitcode.com/HaoyuWang2001/kernel.git
cd kernel
make clean
make ARCH=arm64 openeuler_defconfig
./scripts/config --set-str CONFIG_LOCALVERSION "-gdr_e3cf"   # 得到 6.6.0-gdr_e3cf
make ARCH=arm64 -j$(nproc) NV_P2P_HEADER_PATH=
```
**编译检查点（必须过）**：
```bash
cat include/config/kernel.release                         # 应含 -gdr_e3cf
grep ummu_sva_matt_map_phys_sg Module.symvers             # 必须有该符号（GDR 适配新增）
```

**安装内核**（安装不等于切换默认，可先装好）：
```bash
sudo make ARCH=arm64 modules_install
sudo make ARCH=arm64 install
sudo grubby --info=ALL | grep -E 'title|kernel' | tail -20   # 确认出现新内核条目
sudo grubby --default-kernel                              # 记录当前默认（原厂基座全名作为回退锚点）
```
- **重启进新内核**：经用户确认后，可用 `grub2-reboot <自编译内核>` 一次性启动，或把默认设为 GDR 内核再重启；`uname -r` 必须是 `6.6.0-gdr_e3cf`。
- 历史做法是默认内核保持原厂基座（不影响他人），需要用 GDR 时一次性启动自编译内核；若同事长期用，和用户确认默认策略。
- 重启后检查：`grep ummu_sva_matt_map_phys_sg /lib/modules/$(uname -r)/build/Module.symvers` 有输出。

---

## 3. urma 内核模块 + UMDK 用户态

### 3.1 urma 内核模块（与刚装的内核匹配）

```bash
cd kernel
export NV_P2P_ROOT=/usr/src/nvidia-575.57.08
export NV_P2P_HEADER_PATH=${NV_P2P_ROOT}/nvidia
export NV_P2P_SYMVERS_PATH=${NV_P2P_ROOT}/Module.symvers
make ARCH=arm64 -j$(nproc) M=drivers/ub/urma \
  NV_P2P_HEADER_PATH=${NV_P2P_HEADER_PATH} \
  KBUILD_EXTRA_SYMBOLS=${NV_P2P_SYMVERS_PATH} modules
./collector_urma.sh
# 产物：output/urma-ko-<commitId>-aarch64-linux/（ipourma.ko / ubagg.ko / ubcore.ko / uburma.ko / udma.ko / udma_nv_p2p_bridge.ko + reload_urma.sh）
```
- 每次重启进 OS 后执行 `output/urma-ko-<commitId>-aarch64-linux/reload_urma.sh` 重新拔插 urma 模块。
- **注意**：`udma` 要用 `modprobe` 从 `/lib/modules/$(uname -r)` 加载，不要 insmod 外部副本（会与开机自带的 `sentry_urma_comm` 冲突报 Invalid parameters）；`/opt/ubbase.sh` 开机会自动装载 udma + `udma_nv_p2p_bridge`。
- 验证：`lsmod | grep -E 'udma|uburma|ubcore|ubagg|ipourma'`；`ls -l /dev/uburma*`；`urma_admin`/`ubep_dev` 能看到 `bonding_dev_0`、`tp_type UB`、`eid0`、`link ACTIVE`。
- nvidia：切新内核后如果 `nvidia-smi` 报错，说明当前内核没有匹配的 nvidia 模块（dkms 可能未编到新内核），需安装 `NVIDIA-Linux-aarch64-575.57.08.run`（**先回报确认再装**）；装好后 `nvidia_peermem` 应可 `modprobe`。

### 3.2 UMDK 用户态（不依赖内核，编一次可拷 node1/node3）

```bash
git clone https://gitcode.com/HaoyuWang2001/umdk.git
cd umdk
git checkout -b gdr origin/gdr
mkdir -p build && cd build
cmake ../src/ \
  -DBUILD_ALL=disable -DBUILD_URMA=enable \
  -DBUILD_URPC=disable -DBUILD_DLOCK=disable -DBUILD_UMS=disable
make -j$(nproc)
cd .. && ./collector.sh
# 产物：output/umdk-<commitId>-aarch64-linux/{lib/liburma*.so*, bin/urma_perftest, bin/urma_admin, env.sh}
```
- 部署：放到 node1 和 node3 都可用（target 侧也需要同一套 UMDK GDR lib）；**不要覆盖 `/usr/lib64` 系统库**，用 `LD_LIBRARY_PATH` 或 `env.sh` 指向自己的输出目录。
- `env.sh <cmd>` 会自动设置 `LD_LIBRARY_PATH` 等（`urma_perftest` 用它）。

---

## 4. GeForce hook（4090D GDR 的命门）

4090D 是 GeForce 卡，常规 GPU P2P/peermem 路径不可用；需要 `libgdr_geforce_hook.so`：
- 它通过 `LD_PRELOAD` 劫持 CUDA 分配/注册调用，直连 RM 走 `NV50_THIRD_PARTY_P2P`（绕过 `nvidia_p2p_get_pages`），创建 RDMA-capable VMM 显存并 `REGISTER_VIDMEM status=0x0`；
- **进程级**生效：只对带 env 启动的 bench/测试进程起作用，不改系统库、不装包、不改全局软链；
- 来源：同事目录 `/home/tong/umdk_gpu_isolated/lib/libgdr_geforce_hook.so`（配套 `run.sh`、isolated UMDK lib、`urma_perftest`），`sudo -n` 只读可拿；我们已拷到我方目录（路径见 node1 上测试脚本/E3-CF 产物）。复制到自己目录后记录 md5，不要改原始目录/权限。

**使用方式**（等价于同事 `run.sh` 的三件事）：
```bash
export LD_LIBRARY_PATH=<你的 UMDK GDR lib 目录>
export LD_PRELOAD=<你的目录>/libgdr_geforce_hook.so
# 再运行 urma_perftest / SPDK urma_perf / stress_cluster_bench
```
**验证 hook 生效**：
- 进程启动后 `grep libgdr_geforce_hook /proc/<pid>/maps`；
- 日志有 `[gdr-geforce] DEVICE #0 ...`、`[gdr-geforce] ready GPU 0 ...`、`[gdr-geforce] REGISTER_VIDMEM ... status=0x0`。
- 缺少 hook 时典型报错：`nvidia_p2p_get_pages` 退回 `-22` / `REGISTER_VIDMEM` 失败 / 注册失败（a/c 场景 `register_buffer` 失败或 `-600/2048`）。

> 补充：VMM 显存指针 `cuPointerGetAttribute(CONTEXT)` 返回 SUCCESS 但 `ctx=NULL` 是 CUDA VMM 固有语义（与 hook 无关）。当前 Mooncake 主线已包含 E3-CK（`NofCudaPin` 回退 `cuCtxGetCurrent`），**不需要**旧项目里临时的 ctx 回退 LD_PRELOAD shim；如果用的是没有 E3-CK 的老代码，需要打 `patches/E3-CK/nofcudapin_ctx_fallback.patch`（md5 `768d287aac0a154c9125f2d470aa6b4a`）。

---

## 5. HBM 锁频（必须，每次重启后做）

**为什么**：GDR peermem 是网卡→显存的 DMA，不经过 SM，`nvidia-smi` 的 `utilization.gpu` 恒 0%；驱动误判 GPU 空闲，约 17 秒后把 GPU 降到 P8，HBM 从 10251 MHz 掉到 405 MHz（25×），4MB 写从 260µs 变 1294µs。

```bash
sudo nvidia-smi -pm 1
sudo nvidia-smi -lmc 10501
nvidia-smi --query-gpu=clocks.mem,pstate,persistence_mode --format=csv
# gate：clocks.mem = 10251 MHz，pstate = P2 或 P0；不能是 405/P8
```
- 只锁 HBM，不锁 SM（`-lgc` 不必要，锁 SM 吞吐反而略低）。
- 回退：`sudo nvidia-smi -rmc && sudo nvidia-smi -pm 0`。
- 测试期间跑前/跑中/跑后抽查，掉频该轮作废重测。

---

## 6. BAR1 扩到 32G（按需；16/16 必须，1/1 可跳过）

**为什么**：4090D BAR1 默认 256MiB → GPU peer 单段注册上限约 **220MiB**（224MiB 就失败 err 2048）。a/c 的 16/16 需要 `(1+16)×16×4MiB = 1088MiB` 一次性注册 → 必须 BAR1=32G。不改 BIOS（BIOS `preserve_config` 用最小内核模块在运行时清 0）。

**步骤（每次重启后失效，约 5 分钟；全程绝不 `rmmod udma`）**：

```bash
# 0) 确认内核与现状
uname -r                                   # 6.6.0-gdr_e3cf
lspci -vv -s 27:00.0 | grep -A1 'Region 1' # 重启后应为 256M
cat /sys/bus/pci/devices/0000:27:00.0/resource1_resize  # 0xffc0
lsmod | grep -E 'udma|nvidia'
sudo fuser -v /dev/nvidia*                 # 确认无他人占用 /dev/nvidia*
```

**6.1 编译并加载 `pci_unpreserve.ko`（清 `pci_host_bridge.preserve_config`）**

源码 `pci_unpreserve.c`（测试 harness，不进 Mooncake 仓）：

```c
#include <linux/module.h>
#include <linux/pci.h>

static int __init pci_unpreserve_init(void)
{
	struct pci_dev *pdev;
	struct pci_bus *b;
	struct pci_host_bridge *host;

	pdev = pci_get_domain_bus_and_slot(0, 0x27, PCI_DEVFN(0, 0));
	if (!pdev) {
		pr_err("pci_unpreserve: 0000:27:00.0 not found\n");
		return -ENODEV;
	}
	for (b = pdev->bus; b->parent; b = b->parent)
		;
	host = to_pci_host_bridge(b->bridge);
	pci_dev_put(pdev);
	if (!host) {
		pr_err("pci_unpreserve: host bridge NULL\n");
		return -ENODEV;
	}
	pr_info("pci_unpreserve: preserve_config %u -> 0\n", host->preserve_config);
	host->preserve_config = 0;
	return 0;
}
static void __exit pci_unpreserve_exit(void)
{
	pr_info("pci_unpreserve: exit (preserve_config stays 0 until reboot)\n");
}
module_init(pci_unpreserve_init);
module_exit(pci_unpreserve_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("clear pci_host_bridge.preserve_config (test harness)");
```

```bash
# Makefile：obj-m := pci_unpreserve.o
make -C /lib/modules/$(uname -r)/build M=$PWD modules
modinfo pci_unpreserve.ko | grep vermagic    # 必须匹配 6.6.0-gdr_e3cf
sudo insmod ./pci_unpreserve.ko
# 若报 Invalid parameters(-22) + dmesg BTF 校验：objcopy --remove-section=.BTF pci_unpreserve.ko 再 insmod
dmesg | grep pci_unpreserve                  # gate：preserve_config 1 -> 0
```
> 旧产物/源码位置：测试侧 `E3-DE_unpreserve_20261116/src`（本机 `D:\gds性能` 未找到副本，可向 test agent 要）。

**6.2 卸 bridge + nvidia，resize BAR1**

```bash
sudo rmmod udma_nv_p2p_bridge
sudo rmmod nvidia_peermem nvidia_drm nvidia_modeset nvidia_uvm nvidia
lsmod | grep -E 'nvidia|udma_nv_p2p_bridge'   # 应为空
echo 0  | sudo tee /sys/bus/pci/devices/0000:27:00.0/resource1_resize
echo 15 | sudo tee /sys/bus/pci/devices/0000:27:00.0/resource1_resize
lspci -vv -s 27:00.0 | grep -A1 'Region 1'   # gate：Region 1 = 32G，基址 0x800800000000
```

**6.3 重载 nvidia + bridge，重打 HBM 锁**

```bash
sudo modprobe nvidia nvidia_uvm nvidia_drm nvidia_modeset nvidia_peermem
sudo modprobe udma_nv_p2p_bridge
dmesg | grep -E 'GPU P2P ops registered'    # gate：有这行
nvidia-smi                                  # gate：正常
sudo nvidia-smi -pm 1 && sudo nvidia-smi -lmc 10501
nvidia-smi --query-gpu=clocks.mem,pstate --format=csv   # 10251 / P2 或 P0
sudo rmmod pci_unpreserve                   # 可选；preserve_config 保持 0 直到重启
```

- **失败分支**：`echo 15` 返回 `-524/ENOTSUPP` 说明 preserve_config 未清或模块顺序不对；`-ENOSPC/EIO` 说明桥窗口扩不动（记录 dmesg，停并回报）。不要手工改桥、不要重启。
- **回退 BAR1 到 256M**：卸 nvidia 后 `echo 0` + `echo 8`，再重载 nvidia + bridge。
- 验收三项：HBM 10251、BAR1 32G、`udma` + `udma_nv_p2p_bridge` + `GPU P2P ops registered`。

---

## 7. 验证 GDR 能力（由浅入深，逐级 gate）

### 7.1 裸 URMA peermem（最底层，先过这关）

node1 和 node3 都要有 UMDK GDR 库；node3 也要加载 urma 模块（无 GPU，不加载 nvidia/bridge）。示例（`-d` 用实际设备，node1 一般为 `udmac0d1e2`；EID/端口按现况）：

```bash
# node1（带 hook/UMDK env；或用 env.sh）
sudo ./env.sh bin/urma_perftest write_lat_gpu --gpu-mode=peermem \
  -d udmac0d1e2 -s 102400 -n 50000 -I 0 --eid_idx 0 --ctp
# node3（对端，指定 node1 IP）
sudo ./env.sh bin/urma_perftest write_lat_gpu \
  -d udmac0d1e2 -s 102400 -n 50000 -I 0 --eid_idx 0 --ctp -S 141.61.84.245
# 也验证 bonding：把 -d 换成 bonding_dev_0
```
- **gate**：`errors=0`、`completed>0`、日志 `[gdr-geforce] REGISTER_VIDMEM ... status=0x0`、内核 `UDMA NV P2P get_pages success`；旧实测 50000 次 avg **9.91µs**，bonding+peermem 1000 次 avg **7.80µs**。

### 7.2 SPDK urma_perf peermem（NoF 底层，c 场景命门）

node3 起 SPDK target（NoF，`-N udmac0d1e2`，`-O 4194304`，listener 用你的端口；`-L <UMDK lib>`；`SPDK_URMA_CAPSULE_TRANSPORT=urma` 必须设，否则 capsule mode mismatch）。node1 带 hook 跑 `urma_perf`（`-M peermem`；注意 `-M` 语义：`cpu`=纯 host、`posix`=HBM staging、`peermem`=真 GDR、`dmabuf`=默认）：
- **gate**：`[gdr-geforce] REGISTER_VIDMEM status=0x0`、`Preflight GPU WRITE+READ verification passed`、`errors=0`、`memory_registration ... failures=0`。
- 注意：裸 SPDK `urma_perf` 单次 IO 4MB 会失败（URMA 单 IO 实际上限约 1MB，8KB–1MB 通过）；Mooncake 4MB 靠上层 128KiB chunk 拆分，不受此限。

### 7.3 Mooncake a/c 场景（最终验证）

代码：`yyyuanhao426-hash/Mooncake:supercache-snapshot-nof @ ed89beb7`（或 fork `liangxu2000/Mooncake:feat/nof-vsegment-1214 @ 1d503da2`），GPU 构建（USE_CUDA=ON、USE_UB=ON、NoF URMA/GPU Direct）。已含 GDR 直写路径 + E3-CK。

读命令（node1，1/1）：
```bash
# 公共 env
export MC_HIFREQ_LOG_SAMPLE_RATE=0 MC_STORE_LOCAL_HOT_CACHE_SIZE=0
export SPDK_URMA_MAX_IO_SIZE=4194304 MC_SLICE_SIZE=1048576 MC_STORE_UB_POLL_SLEEP_US=0
export LD_PRELOAD=<你的目录>/libgdr_geforce_hook.so
export LD_LIBRARY_PATH=<你的 UMDK GDR lib>
# a：GDR + memory 源
numactl --cpunodebind=0 stress_cluster_bench --scenario=segment_read --role=reader \
  --gpu_mode=gdr-peermem --protocol=ub --gpu_device=0 \
  --replica_num=1 --nof_replica_num=0 --global_segment_size=0 \
  --segments=<memory 段名> --master_admin_port=<master metrics 端口> \
  --value_size=4194304 --num_keys=3000 --batch_size=1 --num_threads=1 \
  --duration=60 --warmup_keys=45 --statis_interval=5 --shuffle_seed=0 \
  --key_include_value_size=true --verify=false --local_buffer_size=2G
# c：GDS + NoF 源（额外 env：MC_NOF_GPU_REG_MODE=peer、SPDK_URMA_CAPSULE_TRANSPORT=urma、MC_NOF_PORT=<target 端口>）
numactl --cpunodebind=0 stress_cluster_bench --scenario=segment_read --role=reader \
  --gpu_mode=gdr-peermem --protocol=ub --gpu_device=0 \
  --replica_num=0 --nof_replica_num=1 --global_segment_size=0 \
  --nof_segments=<NoF 段名> --master_admin_port=<master metrics 端口> \
  --value_size=4194304 --num_keys=<N> --batch_size=1 --num_threads=1 \
  --duration=60 --warmup_keys=45 --statis_interval=5 --shuffle_seed=0 \
  --key_include_value_size=true --verify=false --local_buffer_size=2G
```
- **直写门禁（必须看日志）**：
  - a：`Measurement phase=segment_read_duration path=ub ... direct_read_submitted_bytes/direct_read_success_bytes` 覆盖读取字节、`staged_bytes=0`；
  - c：`path=nof`、`cuda_io_submitted > 0` / `cuda_io_success` 覆盖读取、`staged_bytes=0`、`peer_memory` 注册成功（`accelerator_attempts=0`）；
  - 日志有 `[gdr-geforce]`；HBM 时钟保持 10251/P0 或 P2；`failed=0`。
- **参考值（4090D 1/1，4MB 顺序）**：a ≈ **257–278µs**，c ≈ **317–353µs**；8MB 顺序 a ≈ 420–437µs、c ≈ 492–563µs。若接近这个量级且直写门禁成立，GDR 能力就绪。
- 若 a/c 注册仍失败：先看 bench 进程 maps 里有没有 hook、日志有没有 `[gdr-geforce]`；再查是否走了 VMM 显存但代码缺 E3-CK；再看 `nvidia_peermem`/`udma_nv_p2p_bridge` 是否加载。

---

## 8. 每次重启后的恢复清单（贴在终端）

```bash
uname -r                                                    # 1) 6.6.0-gdr_e3cf
# 2) 若在 GDR 内核但 urma 模块没加载：执行 urma 产物里的 reload_urma.sh
lsmod | grep -E 'udma|nvidia'                               # 3) udma + udma_nv_p2p_bridge + nvidia
dmesg | grep -E 'GPU P2P ops registered'                    # 4) 有
sudo nvidia-smi -pm 1 && sudo nvidia-smi -lmc 10501         # 5) HBM 锁
nvidia-smi --query-gpu=clocks.mem,pstate --format=csv       # 6) 10251 / P2 或 P0
lspci -vv -s 27:00.0 | grep -A1 'Region 1'                  # 7) 1/1 可忽略；16/16 需 32G（否则做 §6）
# 8) 跑测试前带上：LD_PRELOAD=<hook> + LD_LIBRARY_PATH=<UMDK GDR lib>
```

---

## 9. 常见坑 / 排查速查

| 现象 | 原因/处理 |
|---|---|
| `nvidia-smi` 报错 / 无 GPU | 新内核缺 nvidia 模块（dkms 没编进新内核）；按文档装匹配 `NVIDIA-Linux-aarch64-575.57.08.run`（先确认）；或没进 GDR 内核 |
| a/c 注册失败 `-22` / hook 未生效 | 进程没带 `LD_PRELOAD=libgdr_geforce_hook.so`，或用了错 UMDK lib；检查 `/proc/<pid>/maps` 和 `[gdr-geforce]` 日志 |
| a/c 报 `NofCudaPin ... -EIO` / ctx=NULL | 代码缺 E3-CK（VMM 显存回退）；当前主线已含，老代码需打 E3-CK 补丁 |
| 60s 内 a 时延阶跃变慢、P50 跳到 1.2ms+ | HBM 掉频（10251→405/P8）；重打 `-pm 1 -lmc 10501`，跑中抽查时钟 |
| 16/16 报 err 2048 / 注册失败 | BAR1 仍 256M（上限 220MiB）；按 §6 扩 32G（每次重启后重做） |
| `echo 15` 报 `-524` / `-22` | `preserve_config` 未清（没 insmod `pci_unpreserve`）或没先卸 `udma_nv_p2p_bridge`；按 §6 顺序重做 |
| 任何操作后 node1 挂死/管理网断 | 检查是否 `rmmod udma`（禁止）；不要用 `unload_nv.sh` |
| 裸 SPDK 4MB 单 IO 失败 | URMA 单 IO 上限约 1MB；Mooncake 4MB 走 128KiB chunk，不受影响；裸测用 ≤1MB |
| SPDK/Mooncake 报 capsule mode mismatch | 未设 `SPDK_URMA_CAPSULE_TRANSPORT=urma` |
| 重启后 target/keys 没了 | node3 target/RAID0/hugepages/4457/nof_register 需重建；node1 只需恢复 HBM/BAR1/模块/hook |
| c/d bench 退出 `rc=139` | `SpdkInitiator` 析构段错误（统计已落盘），不是数据失败，报告注明即可 |
| `pci_unpreserve.ko` insmod 报 `-22`/BTF | `objcopy --remove-section=.BTF pci_unpreserve.ko` 再 insmod（旧 E3-CW 同款） |
| 无外网拉不到 gitcode | 走公司代理/Windows 中转（clone/tarball → scp） |

---

## 10. 关键资料与归档

| 资料 | 路径 / 链接 |
|---|---|
| GDR 编译部署原文（同事） | `D:\gds性能\node1&3测试\GDR编译部署_自维护仓库_20261111.md` |
| 重启后 BAR1/HBM 必做 | `D:\gds性能\node1&3测试\node1重启后必做_BAR1_32G与HBM锁_20261116.md` |
| HBM 降频定位与修复 | `D:\gds性能\node1&3测试\场景a_1to1时延阶跃崩塌_定位与解决_20261112.md` |
| 物理拓扑 | `D:\gds性能\node1&3测试\服务器物理拓扑_20261111.md` |
| 旧项目完整 HANDOVER | `D:\gds性能\handover-repo\HANDOVER.md` / <https://github.com/liangxu2000/mooncake-nof-bench-handover> |
| E3-CK 补丁 | `D:\gds性能\patches\E3-CK\nofcudapin_ctx_fallback.patch`（md5 `768d287aac0a154c9125f2d470aa6b4a`） |
| 当前测试记录（NOF-268/269） | `D:\mooncake nof vsegment\HANDOVER.md`、`taskbooks\NOF-268.md`、`taskbooks\NOF-269.md` |
| GDR/GDS 项目总交接（给 NDR/NDS） | `D:\mooncake nof vsegment\GDR_GDS_项目交接_给NDR_NDS.md` |
| 同事独立测试指南 | `D:\mooncake nof vsegment\GDR_GDS_测试指南_给同事_独立环境.md` |
| 当前源码 | `yyyuanhao426-hash/Mooncake:supercache-snapshot-nof @ ed89beb7`；本机 `D:\mooncake nof vsegment\_tmp_yy_1214` |

> 一句话：**内核 `6.6.0-gdr_e3cf` + urma 模块（含 `udma_nv_p2p_bridge`）+ UMDK `gdr` 库 + `libgdr_geforce_hook.so`（进程级 LD_PRELOAD）+ HBM 锁频** 是 4090D GDR 的五个必要条件；BAR1 32G 只在 16/16 高并发需要；Mooncake 主线已含 E3-CK，直写门禁成立即成功。
