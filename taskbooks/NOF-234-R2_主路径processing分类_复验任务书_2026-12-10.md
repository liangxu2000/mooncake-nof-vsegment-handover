# NOF-234-R2 任务书：主路径 processing 分类修复复验

日期：2026-12-10
性质：只验证，不改代码。对应修复 `a4e7e24`，补丁 `patches/nof234_putstart_mainpath_fix.patch`（4,998 B）。

## 0. 背景

NOF-234-R 不通过：同 key PutEnd 失败后 13s 重试，12/12 被记 `status[ok]`，重启全丢，`object_processing` 0 命中。

根因：上一版 `22bf4ac` 的 processing/complete 区分放在 `retry_shard_idx` 分支；bench 不传 `group_ids` ⇒ `target_shard == lookup_shard` ⇒ 该分支不可达。OAE 实际来自主路径：
- ① stale-handle cleanup 持久化后（`enable_oplog_`，无日志）；
- ② `HasReplica(completed) || put_start_time + 30s >= now`。

修复 `a4e7e24`（本补丁）：
1. stale-cleanup 持久化**前**先判“全部 replica 已完成”，未全完成返回 `TASK_PENDING_LIMIT_EXCEEDED`；
2. 主路径改为：`!all_completed && within put_start_discard_timeout → TASK_PENDING_LIMIT_EXCEEDED`，仅 `any_completed` 返回 OAE；超过 timeout 仍走原“丢弃重建”；
3. `AllocateAndInsertMetadata` 两处竞态 OAE 返回点同样分类。

预期行为变化：PutEnd 失败的对象在 30s 内被重试时，失败发生在 **PutStart**（ret=-1401），bench 记 failed，不再出现 `status[ok]`。

## 1. 环境与前提

- node 141.61.84.247；生产 pid=1030829 / rpc_port=50055 全程不动。
- 停 vseg_nof238（不删 etcd 记录），起新集群 **vseg_nof239**：2×16GiB、base=0，端口 **50074/9024/8104/18104**；health 须 `leader/serving`，四端口 `busy=1`。
- 补丁来源：handover main（本轮推送后）`patches/nof234_putstart_mainpath_fix.patch`。

## 2. §1 补丁应用

1. git pull，取补丁；检查行尾，若 CRLF 先 `sed -i 's/\r$//'`，记录最终字节数。
2. 备份 `master_service.cpp.before5`、`client_service.cpp.before5`。
3. 在已含前四个补丁的树上：`patch -p1 --binary --dry-run < ...`，记录 `DRYRUN_RC`；再 apply，记录 `APPLY_RC`。
4. 代码校验（贴原始 grep 输出）：
   - `grep -c "info=object_processing" mooncake-store/src/master_service.cpp` → **5**（4 处新增 + 1 处 retry 分支；若因换行计数差异，逐条列出）
   - `grep -c "all_completed_before_cleanup" ...` → **2**
   - `grep -n "finalizing existing put" mooncake-store/src/client_service.cpp` → **0**

## 3. §2 重编

全部目标重编（含 master / client / bench），记录 ninja 完成数与 `ERRCOUNT`，必须为 0。

## 4. §3 决定性实验（与 NOF-234-R 同构）

1. fill：**8192 key × 4MiB = 32GiB**。
2. **run1**：写入与 NOF-234-R 相同的 400 个 `*_vs` 名 key（同参数），制造 PutEnd -1401 失败；记录 `P_ok` / `P_fail`（含错误码）与 bench status 分布。
3. 间隔 13s（< discard_timeout 30s）后 **run2**：完全相同的参数重跑同一批 key。
4. run2 取证：
   - bench status 分布（按 key 与 run1 对应）；
   - client 失败码分布：预期失败发生在 PutStart，`ret=-1401`；`Failed to end existing put` 必须为 0；`-601` 必须为 0；
   - 逐 key 交叉表：run1 `P_fail` → run2 status；run1 `P_ok` → run2 status。
   - 若 master INFO 日志被抑制（上轮 `object_already_exists` 应出现却为 0，疑似如此），**不以日志计数作为证据**，以 bench 分布与集合对账为准；若 INFO 可用，另报 `info=object_processing` 命中数。
5. 重启 + 重注册 + 差集：pre/post visible、LOST/GAINED、`visible_without_putend`、`status[ok]` 集合丢失、`LOST∩明确失败`（按 run1、run2 分别及合并）。

## 5. 判定表

| 编号 | 判据 |
|---|---|
| R1' | run2 中 run1 `P_fail` 的每个 key 均**不得**为 `status[ok]`；应为 `TASK_PENDING_LIMIT_EXCEEDED`（PutStart 失败）。允许个别 key 超过 30s 后走丢弃重建而成功，但此时必须带有 PUT_END，逐 key 说明 |
| R2' | run1 `P_ok` 的 key 在 run2 仍为 ok（OAE→return {}），**不得**因 stale-cleanup 新判据被误判为 pending；逐个集合对账 |
| R3' | 重启后 run2 `status[ok]` 集合丢失 = 0 |
| R4' | `LOST == run1/run2 合并后的明确失败集`（`LOST−failed=0`），`visible_without_putend=0` |
| R5' | `ILLEGAL_CLIENT=0`、`Failed to end existing put=0`（全轮） |
| R6' | run2 中 run1 `P_fail` 的 key，若走“丢弃重建”成功（年龄 >30s），重启后必须存活；不得出现“ok 但无 PUT_END” |

补充记录（不作 PASS/FAIL）：`object_processing` / `object_already_exists` 日志计数（注明 INFO 是否可用）、两遍合并失败集大小与错误码分布、淘汰计数、`leader_wait`、环境末态。

## 6. 产物与回执

- `/tmp/nof234r2.txt`（原始输出 + 逐 key 交叉表 + 判定表），回传 `run/nof234r2.txt`。
- 脚本留档 `scripts/nof239_{fill,run1,run2,restart,diff}.sh`。
- 不删 etcd 记录；vseg_nof239 验证后保留运行；回退备份 `*.before5`。
- 回执首行：**通过 / 不通过 / 阻塞**；然后 R1'–R6' + 关键原始输出 + 偏差 + 环境末态。
