# NOF-234-R 任务书：`object_processing` 分支定向验证

日期：2026-12-10
性质：只验证，不改代码、不重新打补丁。目的：验证 NOF-234-FINAL 中唯一未被触发的正确性分支。

## 0. 为什么需要这一轮

NOF-234-FINAL 已通过，但 master `PutStart` 的 `info=object_processing` 分支触发 0 次（bench 对失败 key 不重试）。该分支不是纯防御：

- 对象 PutEnd 失败后留在 metadata（processing）；
- 应用层若重试同一 key，`PutStart` 必须返回 `TASK_PENDING_LIMIT_EXCEEDED`；
- 若仍返回 `OBJECT_ALREADY_EXISTS`，client 会按上游语义直接 `return {}`，重试被静默计为成功、数据未重写 → 等于复活 NOF-233 的静默成功。

本轮用“失败后立即重试同一批 key”构造该路径。

## 1. 前提

- 代码与二进制沿用 NOF-234-FINAL 末态，**不重编**；先核对源码 md5：
  - `master_service.cpp=9da1dddb`、`client_service.cpp=a2e3e263`、`master_client.cpp=7f5b64c2`
  - 若不一致，先说明差异，不要继续。
- 停 vseg_nof238（测试数据可丢，不删 etcd 记录）。
- 新集群 **vseg_nof239**：2×16GiB、base=0，端口 **50074/9024/8104/18104**；health 须 `leader/serving`，四端口 `busy=1`。
- 生产 pid=1030829 / rpc_port=50055 全程不动。

## 2. 步骤

### §1 写满
1. fill：**8192 key × 4MiB = 32GiB**（与 NOF-234-FINAL 相同）。

### §2 第一遍：写 128 个 `*_vs` 新名 key
2. 记录 bench `put_into_breakdown` 的 status 分布与 client 失败日志。
3. 记录第一遍的集合：`P_ok`（status[ok]）、`P_fail`（明确失败，含错误码）。

### §3 第二遍：重启前立即重试同一批 128 个 key
4. 原样重跑同一批 key（不改名），记录：
   - master 日志增量：`info=object_processing`、`info=object_already_exists`、`illegal_client`
   - bench status 分布（按 key 与第一遍对应）
   - client 日志：`Failed to end put operation` / `Failed to end existing put` / `-601`
5. 逐 key 对账，填 R1–R4。

### §4 重启 + 差集
6. 重启 + 重注册，等待 leader；记录 `leader_wait`、replay objects。
7. 差集：pre/post visible、LOST/GAINED、`visible_without_putend`、`LOST∩REMOVE`。
8. 填 R5–R6。

## 3. 判定表

| 编号 | 判据 |
|---|---|
| R1 | 第二遍 master `info=object_processing` 次数 = 第一遍 `P_fail` 中 PutEnd 失败（TASK_PENDING_LIMIT_EXCEEDED）的个数（逐 key 对账；允许 ±0，若有差值必须解释） |
| R2 | 第二遍对 `P_ok` 的 key 返回成功（走 `OBJECT_ALREADY_EXISTS → return {}`），计入 `object_already_exists`；不作为失败 |
| R3 | 第二遍对 `P_fail` 的 key **仍为失败**（`TASK_PENDING_LIMIT_EXCEEDED`），bench 不出现 status[ok] |
| R4 | `ILLEGAL_CLIENT=0`、`Failed to end existing put=0`（全轮） |
| R5 | 重启后 `status[ok]`（两遍合并的 ok 集）丢失 = 0 |
| R6 | `LOST == 两遍合并的明确失败集`（`LOST−failed=0`），且重启后 `visible_without_putend=0` |

补充记录（不作 PASS/FAIL）：

- 两遍合并后的 `P_fail` 个数与错误码分布；
- 重启前 processing 可见 key 数（预期 ≈ 第一遍 PutEnd 失败数）；
- 淘汰计数 `nof_full` / `evict_nof_media`；
- 环境末态（pid、capacity/free/used/keys）。

## 4. 产物与回执

- `/tmp/nof234r.txt`（原始输出 + 判定表），回传 `run/nof234r.txt`。
- 脚本留档 `scripts/nof239_{fill,vs,retry,restart,diff}.sh`。
- 不删 etcd 记录；vseg_nof239 验证后保留运行。
- 回执首行：**通过 / 不通过 / 阻塞**；然后 R1–R6 判定表 + 关键原始输出 + 偏差 + 环境末态。
