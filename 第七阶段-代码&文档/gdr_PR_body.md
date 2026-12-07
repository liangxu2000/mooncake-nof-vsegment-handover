## What

Add a CUDA context fallback in `NofCudaPin` for VMM-allocated GPU pointers.

## Why

PyTorch caching allocator and other VMM allocations (`cuMemCreate` + `cuMemMap`) do not keep per-pointer context bookkeeping. `cuPointerGetAttribute(CU_POINTER_ATTRIBUTE_CONTEXT)` returns `CUDA_SUCCESS` but `ctx == nullptr`, so the current code returns `-EIO` and the NoF GPU Direct / GDS path cannot register the buffer. That blocks direct SSD → HBM writes for those buffers.

## How

- If `cuPointerGetAttribute` succeeds but returns `ctx == nullptr`, call `cuCtxGetCurrent(&ctx)`.
- If that fails or still returns null, keep returning `-EIO`.
- Otherwise continue with `cuMemGetAddressRange` and peer-memory registration.
- Normal `cuMemAlloc` pointers return a non-null context and never take this branch.

## Impact

- Only the previously failing VMM branch changes.
- a/b/d scenarios and normal `cuMemAlloc` pointers are unaffected.
- No change to the GDR direct path itself.

## Validation

- `git apply --check` on `mooncake-vesegment @ 7010f12`: pass.
- Test-side validation with an LD_PRELOAD shim of the same semantics: `register_buffer success=1`, whole-pool registered, c scenario 703,904 GPU I/Os, `staged_bytes=0`, `peer_memory=1`, `failures=0`; a/b/d shim_lines=0.
- Full rebuild / hardware run on the target branch is pending; reviewers should run the c scenario (NoF + GDS direct).

## Scope

- 1 file: `mooncake-store/src/spdk/nof_memory_domain.cpp`, +15 lines.
- No E3-N pin, no staging measurement patches, no debug instrumentation.
