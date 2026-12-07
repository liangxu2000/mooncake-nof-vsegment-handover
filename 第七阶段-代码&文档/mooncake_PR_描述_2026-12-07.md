# Mooncake PR · NoF 完成等待优化

- 目标仓库：`LeeJace993/Mooncake`
- 目标分支：`mooncake-vesegment`
- 源分支：`perf/nof-completion-busy-poll`（fork 后新建）
- 补丁：`第六阶段_客户端开销优化/补丁_NoF原子发布_v2.2_2026-12-03.diff`
- 影响文件：`mooncake-store/include/transfer_task.h`（`+101/−9`）

---

## Title

```text
perf(nof): replace cv wait with atomic publication + busy poll
```

## What

Replace the NoF read completion wait in `SpdkNofOperationState`:

- Before: caller sleeps on `cv_.wait`; worker calls `cv_.notify_all()` after `set_completed`.
- After: worker publishes with `completion_ready_.store(release)`; caller busy-polls with `completion_ready_.load(acquire)`.
- Timing storage is inline (no `unique_ptr` heap allocation).
- `completion_ready_` is `alignas(64)` to avoid false sharing.
- `MC_NOF_POLL_USE_CV=1` restores the old `cv_.wait` path for A/B and rollback.

## Why

In the 4 MiB NoF read path, the `cv_.wait + notify_all` handoff costs ~5 µs per read (futex sleep/wake + scheduler). The worker side also allocated timing on the heap. Both are avoidable.

## Measurement

Environment: 10k × 4 MiB, null bdev, DIAG off, trace off, 5 alternating pairs.

| Metric | CV | Busy poll | Diff |
|---|---:|---:|---:|
| `read_us` median | 58.35 µs | 51.79 µs | **−6.49 µs** (5/5) |

- Paired median: **−6.49 µs**, 5/5 same direction.
- Trace control: `roundtrip` CV 39.19 vs busy 39.52 µs, median diff −0.14 µs ⇒ transport layer unchanged.
- Instrumentation patches (v3/v4) are **not** included in this PR.

## Risk / Rollback

- Busy poll consumes CPU on the caller; `MC_NOF_POLL_SLEEP_US` can add sleep, and `MC_NOF_POLL_USE_CV=1` restores the old path.
- `set_completed()` no longer asserts on a duplicate completion; it keeps the first result. Please review whether an assert/log is preferred.
- `cv_.notify_all()` is still called in busy mode for the fallback path; with no waiter it is ~20 ns.
- Recommended: run a 60k-key stress test in the target environment before merge.

## Checklist

- [ ] `git apply --check` passes on `origin/mooncake-vesegment`
- [ ] Build with the target branch
- [ ] 10k / 60k read `failed=0`
- [ ] A/B: `MC_NOF_POLL_USE_CV=1` still works
- [ ] No v3/v4 instrumentation in the diff
- [ ] PR description includes the measurement above
