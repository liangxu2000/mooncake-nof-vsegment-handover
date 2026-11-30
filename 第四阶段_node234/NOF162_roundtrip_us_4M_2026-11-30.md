# NOF-162 4MB roundtrip_us 只读解析（60k × E0/E1）

- 日期：2026-11-30
- 性质：**只读回读**（NOF-161 六份日志；不重跑、不动环境）
- 目的：从 `URMA_SLOW_IO`（opcode=2 读）中取 4MB 的 `roundtrip_us`，给 n / p50 / p90 / mean，并核对 `roundtrip = target_us + outside_us`。

---

## 结论摘要

- 4MB 读 `roundtrip_us`（p50）：**E0 95.00µs、E1 39.00µs**；mean **94.74 / 38.71µs**。
- 三遍各自都是 **E0 95、E1 39**（E1 有一遍 p50=38），无离群。
- **闭合**：`roundtrip − target_us − outside_us` 的 p50 **全为 0.00µs**（两臂三遍）；`target_us` 88/32，`outside_us` 7/7。
- 与 400-key 探针 E0 p50=94（min93/max108）一致；探针没有 E1。
- p50≈p90、mean−p50≤0.3µs ⇒ 4MB 单 IO roundtrip 几乎无长尾。
- 客户端 P50 254.7/188.3 的抖动来自 **wait 132/68**，不是 IO 本身；`read_us−roundtrip` 55/41 是 NoF prepare/submit/unattributed 等客户端本地开销。

---

## 一、数据来源与口径

| 项 | 值 |
|---|---|
| 日志 | node2 NOF-161 六份，每份 280.6–281.3MB，共 1.686GB；6/6 齐全 |
| 过滤 | `URMA_SLOW_IO` + `opcode=2`（读） |
| 分组 | 文件名 `_e{0,1}_p{seq}`；seq 1/4/5=E0，2/3/6=E1 |
| 统计量 | n / p50 / p90 / mean；全部与 `target_valid=1` 两套 |
| 闭合 | `roundtrip − target_us − outside_us` 的 p50 |
| 环境 | 只读；未启停进程、未动 target |

`roundtrip_us` 的物理含义：**initiator 侧单个 URMA IO 从提交（post WR/门铃）到看到完成的往返**；包含 target 处理 + 网络 + 客户端 URMA 栈，不含 query/select、NoF prepare，也不含客户端 wait/排队。

---

## 二、逐遍 roundtrip（opcode=2，µs）

| seq | EID | n（全部） | n（valid=1） | p50 | p90 | mean |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | E0 | 58,819 | 56,898 | 95.00 | 95.00 | 94.74 |
| 4 | E0 | 58,810 | 56,904 | 95.00 | 95.00 | 94.76 |
| 5 | E0 | 58,825 | 56,906 | 95.00 | 95.00 | 94.73 |
| **E0 合并** | — | **176,454** | **170,708** | **95.00** | **95.00** | **94.74** |
| 2 | E1 | 58,793 | 56,899 | 39.00 | 40.00 | 39.16 |
| 3 | E1 | 58,777 | 56,897 | 38.00 | 39.00 | 38.41 |
| 6 | E1 | 58,819 | 56,933 | 39.00 | 39.00 | 38.56 |
| **E1 合并** | — | **176,389** | **170,729** | **39.00** | **40.00** | **38.71** |

- `target_valid=0` 每遍 1,880–1,921，占 opcode=2 的 3.2–3.3%；两套口径 p50/mean 差 ≤0.03µs ⇒ **roundtrip 不受 target_valid 影响**。
- n_all 小于每遍 trace 总行（59,409–59,986）；差值约 1.1–1.2k 是 opcode=127/24/6 等非读行。

---

## 三、闭合核对（µs/IO）

| 项 | E0 | E1 | Δ(E1−E0) |
|---|---:|---:|---:|
| **roundtrip（实测）** | **95.00** | **39.00** | ↓56.00 |
| target_us（trace 字段） | 88.00 | 32.00 | ↓56.00 |
| outside_us | 7.00 | 7.00 | 0 |
| **roundtrip − target − outside** | **0.00** | **0.00** | 0 |
| data_us | 86.00 | 31.00 | ↓55.00 |
| bdev_us | 0.00 | 0.00 | 0 |
| target TOTAL（target 日志） | 88.0 | 32.5 | ↓55.5 |
| push JFC（target 日志） | 86.8 | 31.3 | ↓55.5 |

- E0/E1 的 roundtrip Δ+56.0 ≈ target Δ+55.5（0.5µs 取整）⇒ 差异全部在 target 的 C2H 数据推送段。
- 4MB 读的 target bdev 为 0；roundtrip 的 95/39 与 target TOTAL/push 同量级，网络+客户端 URMA 栈合计 outside 仅 7µs。

---

## 四、与客户端其它口径的关系（µs）

| 项 | E0 | E1 | 说明 |
|---|---:|---:|---|
| roundtrip | 95.0 | 39.0 | initiator 单 IO 提交→完成 |
| NoF prepare+submit+unattributed* | 55.0 | 41.0 | `read_us − roundtrip` |
| read_us | 150.0 | 80.0 | 每 key 数据面 |
| completion_wait | 132.0 | 68.0 | 客户端等待/排队 |
| P50 | 254.7 | 188.3 | 端到端 |
| query | 92.0 | 91.0 | Master 元数据 |

\* 反算值，含 prepare/submit/unattributed。

- `read_us` 比 roundtrip 多 55/41µs，是 NoF prepare/submit/未归因等客户端本地开销。
- `client P50` 比 read_us 多约 105/108µs（query + 外层/统计），但 **P50 的抖动主要来自 wait 132/68**，roundtrip 本身稳定在 95/39。
- 因此：**4MB 的 IO 往返几乎没有长尾；客户端 P50 波动不是 IO 本身。**

---

## 五、与探针/规模对照

| 来源 | EID | n | p50 | 备注 |
|---|---|---:|---:|---|
| 400-key 探针（NOF-161 A5） | E0 | 517 | 94 | min93 / max108 |
| 60k × 3 遍（本单） | E0 | 176,454 | 95.00 | mean 94.74 |
| 60k × 3 遍（本单） | E1 | 176,389 | 39.00 | mean 38.71；探针无 E1 |

跨规模 E0 94→95，差 1µs。

---

## 六、偏差与环境

1. **分组**：按文件名 `_e{0,1}_p{seq}`，seq 与 NOF-161 的 `nof161_rounds.csv` 对应。
2. **n_all 与 trace 行差**：非 opcode=2 的连接/超时行（127/24/6）被排除，属预期。
3. **只读**：未重跑 bench、未启停进程、未动 target。
4. **环境末态**：targetB 3598643 存活（-Z Null、4457）；plain_nof161 master / Null161 仍为 NOF-161 收尾后的已停/已删；50057/9007/8087 占用 0；node2 六份日志原样保留（1.686GB）。
5. **产物**：`run/nof162_roundtrip.csv`（994B）、`run/nof162_roundtrip.txt`（1424B）。

---

## 七、裁定

- **roundtrip 实测值成立**：E0 mean 94.74 / E1 mean 38.71µs（p50 95/39），与 target+outside 闭合 0.00。
- **日志保留**：1.6G，随时可只读复解析；不需要可删。
- **口径提醒**：roundtrip 是 initiator 单 IO 的往返，不是 Mooncake key 端到端；4MB 是 1 IO/key，所以数值接近每 key 数据面，但仍不含 query/select、NoF prepare 和客户端 wait。
