# 补丁 v2.1：v2 + 恢复 cv_.notify_all()（修 CV 分支死等）

- 补丁：`补丁_NoF原子发布_v2.1_2026-12-03.diff`
- 改动：**1 个文件、+102/−10**（相对干净源码）
- **相对 v2 只多 2 行**：恢复 `cv_.notify_all()`
- 验证：`git apply --check` 通过（LF 补丁）

---

## 一、为什么有 v2.1

**NOF-198 实测 v2：核心判据通过（`completion_wait_us` 49.26 ≤ 50），但发现一个缺陷。**

| 问题 | 现象 |
|---|---|
| v2 删了 `cv_.notify_all()`，但保留了 `MC_NOF_POLL_USE_CV=1` 走 `cv_.wait` 的分支 | **A/D 组 rc=124 死等**，内核栈 `futex_wait_queue`，377 线程全睡 |

**⇒ 等待线程若先进入 `cv_.wait`，永远等不到唤醒。**

**⇒ v2.1 只做一件事：把 `cv_.notify_all()` 加回去。**

## 二、v2.1 与 v2 的唯一差别

```diff
         completion_ready_.store(true, std::memory_order_release);
     }
+    // Keep the cv wakeup for the MC_NOF_POLL_USE_CV=1 A/B path.
+    cv_.notify_all();
```

**⇒ 默认忙等路径下没有等待者，`notify_all()` 约 20ns，可忽略。**

**⇒ 修好后 `MC_NOF_POLL_USE_CV=1` 可正常回退到旧路径（v2 说明里那条失效的语句恢复有效）。**

## 三、v2 已验证的结果（不要推翻，v2.1 不改变这些）

| 指标 | 基线（NOF-197 CV） | **v2 B 组** | 改善 |
|---|---|---|---|
| `completion_wait_us` | 56.26 | **49.26** | **−7.00µs ✅** |
| `read_us` | 67.96 | **62.38** | **−5.58µs** |
| `nof_submit_us` | 2.01 | 2.22 | +0.21（v1 曾 +3.23） |
| `read_unattributed_us` | 8.49 | 7.88 | −0.61（v1 曾 +2.61） |

**⇒ 结论不变：17.89µs 确实在通知侧，两侧都改的 TE 模式有效。**

## 四、v2.1 要验证什么

**只验证一件事：A/D 两组不再死等，拿到同 bench 的 CV 基线。**

| 组 | `MC_NOF_POLL_USE_CV` | DIAG | 预期 |
|---|---|---|---|
| **A** | **1** | 开 | `read_us` ≈ 68、`completion_wait` ≈ 56（v2 的 B 是 62.38 / 49.26） |
| **B** | 0 | 开 | 复现 62.38 / 49.26 |
| **C** | 0 | 关 | 复现 51.70 |
| **D** | 1 | 关 | `read_us` ≈ 56 |

**⇒ A/D 只要 rc=0 且拿到数据，就算修复成功。**

## 五、应用步骤

**⇒ 测试机当前是 v2（+100/−10）。v2.1 基于干净源码生成，必须先回退。**

```bash
git checkout -- mooncake-store/include/transfer_task.h
git apply --check <v2.1 补丁>
git apply <v2.1 补丁>
git diff --stat        # 必须 +102/-10
```

**⇒ 重编后再测。备份当前 v2 bench（`133c8d87…`）。**

## 六、回退

**⇒ 运行时 `MC_NOF_POLL_USE_CV=1` 恢复旧路径（v2.1 起重新有效）。**
**⇒ 彻底回退：`git checkout` + 恢复旧 bench 重编。**
