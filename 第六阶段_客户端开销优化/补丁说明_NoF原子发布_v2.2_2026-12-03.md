# 补丁 v2.2：修正 v2.1 的语法错误（notify_all 位置）

- 补丁：`补丁_NoF原子发布_v2.2_2026-12-03.diff`
- 改动：**1 个文件、+101/−9**
- 验证：`git apply --check` 通过；`notify_all` 在函数体内（diff 中为上下文行，非新增行）

---

## 一、v2.1 的错误（NOF-199 实测）

**我把 `cv_.notify_all()` 加在了 `set_completed` 的闭合大括号**之后**，落到类作用域：**

```
340:  completion_ready_.store(...);
341:  }                    ← 函数体闭合
342:  // comment
343:  cv_.notify_all();    ← 类作用域！语法错误
```

**⇒ 编译失败：`transfer_task.h:343:5: error: 'cv_' does not name a type`（8 处）。**

**⇒ 这是我的错误，不是测试机的问题。**

## 二、v2.2 的修正

**`cv_.notify_all()` 放回函数体内、store 之后、闭合 `}` 之前：**

```cpp
        completion_ready_.store(true, std::memory_order_release);
        // Keep the cv wakeup for the MC_NOF_POLL_USE_CV=1 A/B path.
        cv_.notify_all();
    }                        ← 函数体闭合
```

**⇒ diff 中 `cv_.notify_all()` 显示为**上下文行**（有前导空格），不是 `+` 行 —— 证明它留在原位。**

## 三、为什么行数从 +102/−10 变成 +101/−9

**⇒ v2 删除了原有的 `cv_.notify_all()`（−1）。**

**⇒ v2.1 在错误位置重新加回（+2 行含注释）⇒ +102/−10。**

**⇒ v2.2 保留原 `notify_all` 不动（它本来就在正确位置）⇒ 只 +101/−9。**

**⇒ 两者语义相同，v2.2 只是没有把原来正确的行删掉再加回来。**

## 四、v2 已验证的结果（不变）

| 指标 | 基线 | v2 | 改善 |
|---|---|---|---|
| `completion_wait_us` | 56.26 | **49.26** | **−7.00µs ✅** |
| `read_us` | 67.96 | 62.38 | −5.58µs |

**⇒ 路线验证成功，v2.2 只是修语法错误，不改机制。**

## 五、应用

**⇒ 测试机当前是 v2.1（编译不过）。先回退到干净源码，再应用 v2.2。**

```bash
git checkout -- mooncake-store/include/transfer_task.h
git apply --check <v2.2 补丁>
git apply <v2.2 补丁>
git diff --stat        # 必须 +101/-9
```

**⇒ 编译前可先看源码确认：**

```bash
sed -n '336,345p' mooncake-store/include/transfer_task.h
# cv_.notify_all() 必须在 } 之前
```

## 六、验证目标（同 NOF-199）

| 组 | CV | DIAG | 目的 |
|---|---|---|---|
| A | 1 | 开 | **不 death**：应 rc=0，≈68/56 |
| B | 0 | 开 | 复现 62.38/49.26 |
| C | 0 | 关 | 复现 51.70 |
| D | 1 | 关 | **不死等**：应 rc=0，≈56 |

**⇒ 核心：A/D 不再 `rc=124`；给出 A vs B 同 bench 差值。**
