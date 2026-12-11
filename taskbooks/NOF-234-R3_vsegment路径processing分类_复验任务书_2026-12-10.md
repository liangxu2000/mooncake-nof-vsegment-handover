# NOF-234-R3 任务书：vsegment PutStart 路径 processing 分类复验

日期：2026-12-10
性质：只验证，不改代码。对应修复 `c0d80d6`，补丁 `patches/nof234_putstart_vsegment_fix.patch`（1,691 B）。

## 0. 背景

NOF-234-R2 不通过：`a4e7e24` 改的是通用 `PutStart`/`AllocateAndInsertMetadata`，但 vsegment 写由 `rpc_service.cpp:547/699` 先调 `TryVSegmentPutStart`，有值即返回，通用 PutStart 不可达。`TryVSegmentPutStart` 的 `inserted==false` 分支（master_service.cpp:1176-1180）一律返回 OAE，无 processing/complete 区分、无日志。实测 398 次 OAE 全部来自该行，9 个 PutEnd 失败 key 重试 9/9 记 `status[ok]`、重启 9/9 丢失。

修复 `c0d80d6`：在该分支的 shard 锁内取已存在 metadata：
- `HasReplica(fn_is_completed) && AllReplicas(fn_is_completed)` → 保持 `OBJECT_ALREADY_EXISTS`；
- 未全完成 → `info=object_processing` + `TASK_PENDING_LIMIT_EXCEEDED`；
- 两种情况下都先执行原有 `rollback(true)`（回滚本次 vsegment 预留与配额）。

预期：PutEnd 失败的对象在 release 窗口内被重试时，失败发生在 **PutStart**（ret=-1401），bench 记 failed，不再出现 `status[ok]`。

已知取舍（不作为失败判据）：vsegment 路径没有通用 PutStart 的 30s discard，失败对象在 `put_start_release_timeout_sec=600` 内重试会持续返回 pending；可写性延后恢复，正确性优先。

## 1. 环境与前提

- node 141.61.84.247；生产 pid=1030829 / rpc_port=50055 全程不动。
- 停 vseg_nof239（不删 etcd 记录），起新集群 **vseg_nof240**：2×16GiB、base=0，端口 **50075/9025/8105/18105**；health 须 `leader/serving`，四端口 `busy=1`。
- 补丁来源：handover main（本轮推送后）`patches/nof234_putstart_vsegment_fix.patch`。

## 2. §1 补丁应用

1. git pull，取补丁；检查行尾，若 CRLF 先 `sed -i 's/\r$//'`，记录最终字节数。
2. 备份 `master_service.cpp.before_r3`、`client_service.cpp.before_r3`。
3. 在已含前五个补丁的树上：`patch -p1 --binary --dry-run < ...`，记录 `DRYRUN_RC`；再 apply，记录 `APPLY_RC`。
4. 代码校验（贴原始 grep 输出）：
   - `grep -c "info=object_processing" mooncake-store/src/master_service.cpp` → **6**
   - `grep -c "existing_incomplete" mooncake-store/src/master_service.cpp` → **2**
   - `grep -n "finalizing existing put" mooncake-store/src/client_service.cpp` → **0**
   - 确认修改位于 `TryVSegmentPutStart` 内（`sed -n '1140,1200p'` 贴片段）。

## 3. §2 重编

全部目标重编（含 master / client / bench），记录 ninja 完成数与 `ERRCOUNT`，必须为 0。

## 4. §3 决定性实验（与 NOF-234-R2 同构）

1. fill：**8192 key × 4MiB = 32GiB**。
2. **run1**：与 R2 相同的 400 个 `*_vs` 名 key（同参数），制造 PutEnd -1401 失败；记录 `P_ok` / `P_fail`（含错误码）与 bench status 分布。
3. 间隔约 10–15s（< 30s）后 **run2**：完全相同的参数重跑同一批 key。
4. run2 取证：
   - bench status 分布 + 逐 key 交叉表（run1 `P_fail` → run2 status；run1 `P_ok` → run2 status）；
   - `P_fail` 中每个 key 的 PutStart 实际返回码（应为 `TASK_PENDING_LIMIT_EXCEEDED`，`ret=-1401`）；
   - client 侧：`Failed to end existing put=0`、`-601=0`；失败应发生在 PutStart，不要求 `Failed to end put operation`；
   - master 日志（若 INFO 可用）：`info=object_processing` 命中数；若 INFO 被抑制，以 bench 分布与集合对账为准。
5. 重启 + 重注册 + 差集：pre/post visible、LOST/GAINED、`visible_without_putend`、`status[ok]` 集合丢失、`LOST∩明确失败`（run1/run2 分别及合并）。

## 5. 判定表

| 编号 | 判据 |
|---|---|
| R1'' | run2 中 run1 `P_fail` 的每个 key 均**不得**为 `status[ok]`；PutStart 返回 `TASK_PENDING_LIMIT_EXCEEDED`（ret=-1401）。逐 key 列出返回码 |
| R2'' | run1 `P_ok` 的 key 在 run2 仍为 ok（OAE→return {}），391/391 不得被误判为 pending |
| R3'' | 重启后 run2 `status[ok]` 集合丢失 = 0 |
| R4'' | `LOST == run1/run2 合并后的明确失败集`（`LOST−failed=0`），`visible_without_putend=0` |
| R5'' | `ILLEGAL_CLIENT=0`、`Failed to end existing put=0`（全轮） |
| R6'' | 若 INFO 可用：`info=object_processing` 命中数 = run1 `P_fail` 个数（9），逐 key 对账；若 INFO 不可用，此项标 N/A，以 R1'' 行为证据替代 |

补充记录（不作 PASS/FAIL）：两遍合并失败集大小与错误码分布、淘汰计数、`leader_wait`、环境末态、run2 之后再次重试一个失败 key 是否仍为 pending（验证已知取舍）。

## 6. 产物与回执

- `/tmp/nof234r3.txt`（原始输出 + 逐 key 交叉表 + 判定表），回传 `run/nof234r3.txt`。
- 脚本留档 `scripts/nof240_{fill,run1,run2,restart,diff}.sh`。
- 不删 etcd 记录；vseg_nof240 验证后保留运行；回退备份 `*.before_r3`。
- 回执首行：**通过 / 不通过 / 阻塞**；然后 R1''–R6'' + 关键原始输出 + 偏差 + 环境末态。
