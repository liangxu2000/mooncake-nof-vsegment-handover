# NOF-164 capsule transport：urma vs tcp（4M→128K 全量）

> **后续：NOF-165 已在同一 target 会话内按 E0×4/E1×4 重测两臂（96 遍）；tcp/urma 数值以 [NOF165_164retest_4x_2026-11-30.md](NOF165_164retest_4x_2026-11-30.md) 为准，outside 表以 [NOF166_nof165_outside_2026-11-30.md](NOF166_nof165_outside_2026-11-30.md) 的 4/4 版替代；本单 2/2 数据保留作历史。**

- 日期：2026-11-30
- 性质：**诊断**（plain NoF、60k、null bdev、trace20）
- 结论：**NOF-163 已确认是 capsule=urma**；本单只跑 **tcp 臂** 24 遍。tcp 显著劣于 urma，且随拆细急剧放大：roundtrip mean 4M +41.7µs → 128K +274.0µs；outside 与 target 的 parse/rsp 同步恶化。

---

## 结论摘要

- **NOF-163 的 capsule 判定为 urma**：`nof163_n2_read.sh:13`、`nof158_n2_write.sh:10` 均显式 `SPDK_URMA_CAPSULE_TRANSPORT=urma`；target 预检 `capsule=urma`；两端一致才能握手。因此 urma 臂直接复用 NOF-163，本单只跑 tcp。
- **roundtrip mean（tcp vs urma，µs）**：4M **135.85/94.16（+41.7）** → 128K **403.32/129.28（+274.0）**（E0）；E1 4M **79.45/38.72（+40.7）** → 128K **442.60/94.91（+347.7）**。
- **outside 是主要放大器**：E0 4M 46 vs 7（+39）→ 128K 311.5 vs 99（+212.5）；E1 4M 44 vs 6（+38）→ 128K 354 vs 63（+291）。
- **target 侧也恶化**：tcp 的 parse capsule 3.66µs vs urma 0.16µs（22.9×）、send rsp 6.18µs vs 0.13µs（47.5×）；parse+rsp 占 29.8% vs 1.8%。target TOTAL 4M 95.5 vs 88.1、128K 107.6 vs 35.9（E0）。
- **端到端 P50**：tcp 4M E0 270.2 vs 250.3（+19.9）；128K E0 697.5 vs 342.9（+354.6）、E1 802.1 vs 304.1（+498.0）。
- **tcp 下 128K E1 反而慢于 E0**（442.6 vs 403.3 的 roundtrip；P50 802.1 vs 697.5）⇒ capsule=tcp 时 EID 臂间比较失效。
- 24 遍全部 failed=0、key 行 60,128、0 慢化；tcp 臂日志 19G。

---

## 一、NOF-163 capsule 判定（只读）

| 证据 | 结果 |
|---|---|
| node2 `nof163_n2_read.sh:13` | `SPDK_URMA_CAPSULE_TRANSPORT=urma` |
| node2 `nof158_n2_write.sh:10` | `SPDK_URMA_CAPSULE_TRANSPORT=urma` |
| targetB 预检 | `capsule=urma` |
| SPDK 握手 | 两端必须一致；NOF-163 能跑通 ⇒ 两端同为 urma |

⇒ **NOF-163 = urma**；urma 臂复用，NOF-164 只跑 tcp 臂 24 遍。

---

## 二、条件与自证

| 项 | 值 |
|---|---|
| 数据路径 | plain NoF，targetB `-Z Null`（4457），Null0 1TiB |
| tcp target | 重启 targetB + `nvme_create_transport --capsule-transport tcp`（PID 3652427）；测试后恢复 urma（PID 3660808） |
| master | plain_nof164t 50057/9007/8087；注册 512GiB；写 60k |
| keys | 60,000 × 4MiB；write_ops=60000、write_bytes=251,658,240,000、evicted=0 |
| 每遍读取 | 60,000 + warmup128 = 60,128 keys |
| 并发/诊断 | T1/batch1、qpairs4、verify=false；`MC_STORE_TRANSFER_DIAG=1`、`MC_NOF_SLOW_TRACE_THRESHOLD_US=1`、`SPDK_URMA_STAGE_TRACE_US=20`、`SPDK_URMA_TRACE=1`、`SPDK_URMA_CAPSULE_TRANSPORT=tcp` |
| 矩阵 | 4M→2M→1M→512K→256K→128K；每尺寸 E0→E1→E1→E0；24 遍 |
| 自证 | failed=0、key 行=60,128、trace 行 59,840–1,919,996；0 慢化；256K/128K read_ops 多 6–11（warmup 尾巴） |

---

## 三、主表：roundtrip mean（µs，tcp vs urma）

| 尺寸 | N | tcp E0 | urma E0 | ΔE0 | tcp E1 | urma E1 | ΔE1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 4M | 1 | 135.85 | 94.16 | **+41.69** | 79.45 | 38.72 | **+40.73** |
| 2M | 2 | 106.22 | 93.91 | +12.31 | 95.48 | 39.02 | +56.46 |
| 1M | 4 | 148.10 | 99.43 | +48.67 | 129.16 | 43.50 | +85.66 |
| 512K | 8 | 246.32 | 106.62 | +139.70 | 193.10 | 53.35 | +139.75 |
| 256K | 16 | 302.19 | 110.46 | +191.73 | 283.24 | 65.88 | +217.36 |
| 128K | 32 | **403.32** | **129.28** | **+274.04** | **442.60** | **94.91** | **+347.69** |

- urma 列来自 NOF-163（25 遍合格，256K·E1 1 遍）；tcp 列来自本单 24 遍。
- **tcp 的 roundtrip 随拆细上升更陡**：4M→128K，tcp E0 +267.5、E1 +363.2；urma E0 +35.1、E1 +56.2。

## 四、outside / target / P50

| 尺寸 | EID | tcp outside | urma outside | Δ | tcp target | urma target | Δ | tcp P50 | urma P50 | Δ |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 4M | 0 | 46.0 | 7.0 | +39.0 | 95.5 | 88.1 | +7.4 | 270.2 | 250.3 | +19.9 |
| 512K | 0 | 215.5 | 62.0 | +153.5 | 56.2 | 46.4 | +9.8 | 469.2 | 274.3 | +194.9 |
| 128K | 0 | 311.5 | 99.0 | +212.5 | 107.6 | 35.9 | +71.7 | 697.5 | 342.9 | +354.6 |
| 128K | 1 | 354.0 | 63.0 | +291.0 | 102.5 | 29.1 | +73.4 | 802.1 | 304.1 | +498.0 |

全尺寸 outside（E0/E1，µs）：

| 尺寸 | tcp outside E0/E1 | urma outside E0/E1 |
|---|---:|---:|
| 4M | 46 / 44 | 7 / 6 |
| 2M | 48.5 / 63 | 31 / 16.5 |
| 1M | 80 / 98.5 | 51 / 24.5 |
| 512K | 215.5 / 175 | 62 / 39 |
| 256K | 257 / 241 | 73.5 / 47 |
| 128K | 311.5 / 354 | 99 / 63 |

- **outside 是 tcp 的主要放大器**：每 key 子 IO 越多，tcp 的额外 per-IO 开销被乘得越大。
- target 也被 tcp 拖慢：128K E0 107.6 vs 35.9（+71.7）、E1 102.5 vs 29.1（+73.4）。
- 闭合：tcp `roundtrip−target−outside` 残差 −22.2…+20.6µs（urma 为 −5.7…+2.4）⇒ 仍闭合，tcp 的均值/中位口径差被尾部放大。

---

## 五、target 计时块机制证据（tcp，原文节选）

```
W4a parse capsule:   44,034,697 ticks, n=120,297, avg=3,660 ns   ← urma 160 ns（22.9×）
W9 exec->cpl (SSD):  23,102,568 ticks, n=120,268, avg=1,920 ns
push JFC wait (C2H): 217,338,380 ticks, n=120,267, avg=18,070 ns
W10 send rsp:        74,362,544 ticks, n=120,268, avg=6,180 ns   ← urma 130 ns（47.5×）
TOTAL (parse->rsp): 321,236,240 ticks, n=120,268, avg=26 µs
breakdown: parse=13.7% buf=0.1% import=0.0% reg=0.0% post=0.7%
           jfc=0.0% exec=7.2% push=67.7% rsp=23.1%
（urma: parse=1.0% ... exec=19.5% push=77.3% rsp=0.8%）
```

- tcp 把命令/响应 capsule 放到 TCP 后，target 的 **parse capsule** 和 **send rsp** 成本大幅上升；4M 这种 1 IO/key 还能被摊薄，128K 32 IO/key 时被放大成数百 µs。
- tcp 下 128K E1 比 E0 更慢（roundtrip 442.6 vs 403.3；P50 802.1 vs 697.5）⇒ **capsule=tcp 时 E0/E1 对比不可用**。

---

## 六、判读

1. **capsule=urma 是本环境细粒度读的硬要求**：tcp 在 4M 已 +41.7µs，128K +274.0µs（roundtrip），远超任何噪声。
2. **tcp 的代价同时落在 outside 和 target**：outside +39→+291、target parse+rsp 由 1.8% 升到 29.8%；不是单纯网络。
3. **tcp 不能用于拆细实验**：子 IO 越多，每个 IO 的 parse/rsp 固定成本被乘得越大，E0/E1 臂间关系也会反转。
4. **NOF-163 的 urma 结论成立**：已由脚本/target 双证据确认，无需重测 urma 臂。
5. **正式结论边界**：这是诊断；但它支持工程结论“本部署/该 SPDK 构建下 capsule 必须 urma”，不改变正式 NOF-127（E0、真实 target/SSD、diag-off）。

---

## 七、偏差

1. **seq=7 STATS 未落 CSV**：补跑回填（rt_mean 84.73、key 行 60,128）。
2. **前台 SSH 断连**把矩阵带走（16:51:09 停 seq=7）⇒ 改 nohup 从 seq=8 续跑。
3. **首版写脚本硬编码 capsule=urma** 与 tcp target 冲突（Connection reset by peer、rc=-19）；参数化后重写成功。
4. **误传非法值 `SPDK_URMA_CAPSULE_TRANSPORT=t`** 的 writer 写入 34,540 keys；按 PID 停止并重建 master 后重写 60k。
5. 256K/128K read_ops 多 6–11（warmup 尾巴）；0 慢化。

---

## 八、环境末态

- targetB **3660808**（`-Z Null`、4457、Null0 1TiB、**capsule 已恢复 urma**）；plain_nof164t master 已停；50057/9007/8087 占用 0；4457 监听。
- node2 24 份 `nof164_read_*` 日志合计 **19G**，余量 317G；node4 余量 1006G。
- targetA node3 3329243 未触碰；etcd/vseg master 仍未恢复。
- 产物：`run/nof164_rounds.csv`、`nof164_stats.csv`、`nof164_windows.csv`、`nof164_per_pass_full.csv`、`nof164_parse.txt`。

---

## 九、裁定 / 待办

1. **把“capsule 必须 urma”纳入工程结论**：本环境/该 SPDK 构建下，细粒度读用默认 tcp 会严重劣化；正式 NOF-127 不变（它本来就是 urma 环境）。
2. **19G 日志**：暂留（node2 余量 317G）；确认无用再删。
3. **etcd/vseg master**：仍未恢复；targetB 当前是 `-Z Null`，不是原 11 盘 vseg target；恢复 vseg 需另单重建 targetB，暂不做。
