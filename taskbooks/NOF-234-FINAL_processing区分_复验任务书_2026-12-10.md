# NOF-234-FINAL 任务书：PutEnd 失败可见性 + processing 区分 最终复验

日期：2026-12-10
性质：**只验证，不新增修改**。全部断言基于“明确失败集”与“status[ok] 集”两个集合的对比，不预设失败个数。

## 0. 背景与目标

前情（已闭环部分，不在本轮重验范围之外，但需在报告中复核）：

1. master `PutEndInternal` 在 OpLog 入队失败时曾仍返回 ok → 已修（失败回退 processing、返回错误）；
2. client `master_client.cpp` 的 `invoke_rpc` void 分支曾丢弃服务端 expected 错误 → 已修；
3. 上一轮复验 §2 四项全满足（client 侧 5 次 `Failed to end put operation: TASK_PENDING_LIMIT_EXCEEDED`，status[ok] 丢失 0）。

上一轮新偏差：client 在 `OBJECT_ALREADY_EXISTS` 时用**空 operation_id** 补发 PutEnd，产生 **6037 次 `-601 ILLEGAL_CLIENT`**（`Failed to end existing put`）。

本轮修复（commit `22bf4ac`，补丁 `patches/nof234_putstart_processing_fix.patch`，3,031 B）：

- **撤掉** client `client_service.cpp` 的 `OBJECT_ALREADY_EXISTS` 补发 PutEnd 分支，恢复原始 `return {}`；
- master `PutStart` 对“已存在但未完成（processing）”的对象返回 `TASK_PENDING_LIMIT_EXCEEDED`，只有 complete 对象才返回 `OBJECT_ALREADY_EXISTS`。

本轮目标：`ILLEGAL_CLIENT=0`，失败 key 仍在 client 侧报错，无静默成功、无成功 key 丢失、payload 0。

## 1. 环境

- node：141.61.84.247（沿用现有构建目录与测试 etcd；etcd 已带 `--max-request-bytes=8388608`）。
- **不要动生产**：pid=1030829 / rpc_port=50055。
- 停掉 vseg_nof236（测试数据可丢；**保留 etcd 记录，不删**）。
- 新集群 **vseg_nof237**：2×16GiB、base=0，端口 **50073/9023/8103/18103**。
- 补丁来源：handover 仓库 main `e0e6da8` 起；路径 `patches/nof234_putstart_processing_fix.patch`。

## 2. §1 补丁送达与应用

1. 把补丁 scp 到远端补丁目录（正常传输即可）。
2. 检查行尾：若为 CRLF，先 `sed -i 's/\r$//'`（与上一轮同法），记录最终字节数。
3. 备份：`client_service.cpp.orig4`、`master_service.cpp.orig4`。
4. 在已含前三个补丁（PutEnd oplog / client ALREADY_EXISTS / RPC void）的树上：
   `patch -p1 --dry-run < nof234_putstart_processing_fix.patch`，记录 `DRYRUN_RC`；再正式 apply，记录 `APPLY_RC`。
5. 代码校验（必须贴原始 grep 输出）：
   - `grep -n "finalizing existing put" mooncake-store/src/client_service.cpp` → **0 行**
   - `grep -n "object_processing" mooncake-store/src/master_service.cpp` → **≥1 行**
   - `grep -n "retry_tenant_state.metadata.contains(key)" mooncake-store/src/master_service.cpp` → **0 行**

## 3. §2 全量重编

- 与上一轮相同的**全部目标**（含 master / client / bench）。
- 记录 ninja 完成数与 `ERRCOUNT`，必须为 0。

## 4. §3 §2 场景：写满 + 128 个新名 key

1. 起 vseg_nof237，注册两段（2×16GiB、base=0）；确认 health=`leader/serving`、四个端口 `busy=1`。
2. fill：**8192 key × 4MiB = 32GiB**。
3. 写 **128 个 `*_vs` 新名 key**。
4. 重启前取证：
   - client 日志：`Failed to end put operation` / `PutEnd failed` 次数与错误码分布；
   - bench `put_into_breakdown` 的 status 分布（逐项列出）；
   - `grep -c "ILLEGAL_CLIENT"` 与 `grep -c "Failed to end existing put"`（**两者均须为 0**）；
   - master 增量：`oplog_queue_failed` / `putend_failed` / `task_pending`；
   - 可见性：read1/read2、可见但无 PUT_END 的 key 数（允许 >0，仅记录，归 A8 口径）。
5. 重启 + 重注册 + 差集：LOST / GAINED / lost_equals_phantom / lost∩remove / post_visible_without_putend。

## 5. §4 §3 场景：超写 16384 次 / 64GiB

1. 16384 个 distinct key × 4MiB 写入（触发淘汰）。
2. 重启前取证：失败错误码分布（**重点确认 `ILLEGAL_CLIENT=0`**）、bench status 分布、phantom 数、`nof_full` / `evict_nof_media` 计数。
3. 重启 + 重注册 + 差集 + 全量 payload verify。

## 6. §5 判定表（逐项填 PASS/FAIL + 证据）

| 编号 | 判据 |
|---|---|
| A1 | `ILLEGAL_CLIENT(-601) = 0`：§2 与 §3 均为 0（bench status 分布 + client 日志双口径） |
| A2 | 失败 key 在 client 侧可见错误，bench 记 failed，不出现 status[ok] |
| A3 | master 增量与 client 失败数一致（逐项列出差值；允许重试噪声但须解释） |
| A4 | 重启后 `LOST == 明确失败 key 集`（`LOST − failed = 0`） |
| A5 | `status[ok]` 的 key 重启后丢失 = 0 |
| A6 | 重启后 `visible_without_putend = 0` |
| A7 | §3 `payload_mismatch = 0`、`placement_mismatch = 0` |
| A8 | 重启前“可见但无 PUT_END”允许 >0，须全部落在失败/重试集合内并单列数量（观测口径偏差，不算失败） |

另需复核（不作 PASS/FAIL，仅记录）：

- §2 正常 fill 8192 重启后 0 丢失（剔除淘汰）；
- 淘汰/REMOVE 与可见性对账（`GONE` 均带 REMOVE oplog）；
- `leader_wait` 时长（standby 100–160s 已另开 NOF-237，不阻塞本单）；
- 环境末态：pid、cluster_id、端口、health、capacity/free/used/keys。

## 7. §6 产物与回传

- `/tmp/nof234_final.txt`：每步原始输出 + 判定表 + 环境末态（建议 100–150 行）。
- 回传 `run/nof234_final.txt`。
- 脚本留档：`scripts/nof237_{status,fill,vs,check,restart,over,restart2,verify}.sh`。
- **不删 etcd 记录**；vseg_nof237 验证后保留运行；回退备份为 `*.orig4`。

## 8. 回执格式

首行给结论：**通过 / 不通过 / 阻塞**。
然后：① §1 补丁 RC 与 grep 校验；② §2 重编结果；③ §3/§4 关键原始输出；④ 判定表；⑤ 偏差与未验证项；⑥ 环境末态。
