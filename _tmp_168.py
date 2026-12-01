# -*- coding: utf-8 -*-
import io, os
base = r"D:\mooncake nof vsegment"
p = os.path.join(base, "HANDOVER.md")
s = io.open(p, encoding="utf-8").read()

TASK = r"""
---

# NOF-168（**核查并修复测试环境：master / etcd / target B** · 2026-12-01 14:40 派）

## 0. 为什么派这单

NOF-167 回执报告：**node4 上 `plain_nof135p`（2509048/2509051）在本单执行前就已不在**，50057/9007 未监听（非 NOF-167 所致）。

**⇒ 现在 master + etcd + target B 这条链是否可用，状态未知。** 后续「去 RAID 化」的 8 块 / 11 块实验依赖它。

**用户 14:38 指示：破坏不要紧，让测试 Agent 修复。本单就是修复单。**

## 1. 分三层看，别混（**这决定修复代价**）

| 层 | 对象 | 丢了会怎样 |
|---|---|---|
| **进程** | master、etcd、target B | 重启即可，**无损失** |
| **元数据** | etcd 里的 `/cvm/`、`/oplog/` 键 | 丢了要重写 60k keys（**约 145 s**） |
| **数据** | target B 盘上的实际数据 | 只要不重新格式化就还在 |

**⇒ 最坏情况是元数据丢，代价 145 秒重写；盘上的数据本身大概率还在（没格式化过）。**

## 2. A 段：只读核查（**不改任何东西**）

### A1. node4 上还有什么在跑

```bash
ps -ef | grep -E "mooncake_master|etcd|nvmf_tgt" | grep -v grep
ss -lntp | grep -E ":2379|:2380|:50056|:50057|:9006|:9007|:4457"
```

### A2. etcd 是否活着、里面有什么

```bash
etcdctl endpoint health
etcdctl endpoint status --write-out=table          # 看 dbSize
etcdctl get --prefix /cvm/ --keys-only | wc -l
etcdctl get --prefix /cvm/ --keys-only | head -20
etcdctl get --prefix /oplog/plain_nof135p/ --keys-only | wc -l
```

> **这一步是关键**：`/cvm/` 和 `/oplog/plain_nof135p/` 有键 ⇒ 元数据还在，只需重启 master。

### A3. target B 是否活着

```bash
# node4 上
pgrep -af nvmf_tgt
ss -lntp | grep 4457
# 用 target B 自己的 RPC socket
rpc.py bdev_raid_get_bdevs
rpc.py nvmf_get_subsystems
```

### A4. 判定表

| etcd | master | target B | 分支 |
|---|---|---|---|
| 健康 且 `/cvm/` 有键 | 无进程 | 活着 | **B1：只重启 master** |
| 健康 但 `/cvm/` 为空 | 无进程 | 活着 | **B2：重建 master + 重新 register + 重写** |
| 不健康 / 无进程 | — | — | **B3：先起 etcd，再看数据能否恢复** |
| — | — | 不活 | **B4：target B 也要重建（数据可能丢）** |

## 3. B 段：只做 A4 判定的那一支，**不许跳级**

### B1（最可能）：重启 master，载入现有元数据

```bash
MC_STORE_PARTITION_SLOT_COUNT=1 \
SPDK_URMA_DEV_NAME=udmac0d1e2 \
SPDK_URMA_CAPSULE_TRANSPORT=urma \
mooncake_master --rpc_port=50056 --cluster_id=plain_nof135p --enable_oplog=true &
sleep 8
# 核对
#   master keys 应为 60000
#   /cvm/plain_nof135p/ 的 segments 键应存在
```

> **必须带全 `MC_STORE_PARTITION_SLOT_COUNT=1`**。NOF-094 教训：漏了会让 master 不持有 slot，所有读返回 `SLOT_NOT_OWNED (ret=-1012)`，环境看起来"坏 13 小时"。
> **注意**：master 启动后**可能丢 NoF 挂载**（NOF-094 已两次实测），需要重跑 `nof_register` 才能读写。

### B2：元数据丢了，重建

1. 起 master（同上，但用**新的** `--cluster_id=plain_nof168`，**不覆盖**旧的 `plain_nof135p` 前缀）
2. `nof_register` 两个 target（node3 A、node4 B），`size_bytes=512 GiB`，**逐字带全 8 项 vsegment 规划参数**（见 NOF-094 裁决 §3）
3. 重写 60k keys（4 MiB，约 145 s），确认 `Keys=60000`
4. etcd 增量预计 +630 MiB（NOF-125 实测），**写前先查 dbSize 余量**

### B3 / B4：**不要动**，回执报告现状，等开发侧指示

## 4. C 段：验证可用

```bash
# 读 100 keys（4 MiB），verify=true
#   --scenario=segment_read --num_keys=100 --value_size=4MiB
#   --batch_size=1 --num_threads=1 --verify=true
#   -master_server=<实际绑定IP>:50056
```

**判据**：读完 100 keys、verify 通过、无 `SLOT_NOT_OWNED`、无 `SEGMENT_NOT_FOUND`。

## 5. 回执必答（第一行）

A1/A2/A3 的实际结果（尤其 **etcd 是否健康、`/cvm/` 键数、`/oplog/plain_nof135p/` 键数**）；判定落在哪个分支；做了什么；最终 `keys` 数；target A / target B 的 PID 与 md5；有无失败。

## 6. 边界

- **A 段严格只读**，不改任何文件与键。
- **不得格式化任何盘、不得重建 RAID0**（重建会改 UUID，需重新 register 且数据全丢）。
- **不得删任何 etcd 前缀**；B2 用新 cluster_id，不覆盖旧前缀。
- **恢复并验证通过之前，不得开始 8 块 / 11 块实验。**
- 产物 `run/nof168_*.txt`（≤3 个、每个 ≤1MB）。
"""

old = "\n---\n\n# NOF-084（"
assert s.count(old) == 1, s.count(old)
s = s.replace(old, TASK + "\n---\n\n# NOF-084（", 1)

io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("OK  NOF-168 written,", len(s.encode("utf-8")), "bytes")
