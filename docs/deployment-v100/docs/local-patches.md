# 本地补丁清单（wheel 侧，脱离 git 管理——本文件为唯一权威记录）

> 原则：所有对 site-packages 的改动必须在此登记；重建 env 后需按此重放。
> 校验：双机各文件 sha256 必须一致（见各项）。

## P-1 sitecustomize.py（memfd_create backport）
- 位置：`~/miniforge3/envs/llm/lib/python3.12/site-packages/sitecustomize.py`
- 根因：miniforge conda python（旧 sysroot 构建）缺 `os.memfd_create`/`MFD_*`，1Cat shared_host arena 硬依赖
- 内容：ctypes syscall(319) 封装 + MFD_CLOEXEC/MFD_ALLOW_SEALING 常量
- sha256（双机一致）：`a867f7b59f2e2971d0e09eceeb07d88bb5fbdabedcfe114354036f1162b05631`

## P-2 deepseek_v41_engram_io.py（TP rank ≠ 设备索引的 2×8 拓扑适配）
- 位置：`~/miniforge3/envs/llm/lib/python3.12/site-packages/vllm/model_executor/layers/deepseek_v41_engram_io.py`
- 根因：上游假设"每节点 1 个 PP stage"（4×C4140 集群）→ TP rank==设备索引；我们 2 节点×2 stage 时 PP1 的设备为 4-7
- 改动（共 7 处，含两处 `local patch 2x8` 注释锚点）：
  1. L421 检查放宽为 `rank not in range(4)`（去掉设备比对）
  2. __init__: `mapped_view(..., _device)` ×2、counters/statistics `device=_device`（_device=current_device_index）
  3. warmup: dummy/zeros `device=_dev` ×3、`synchronize(_dev)`
  4. prefetch: hashes.device 比对与 synchronize 用 current_device_index
- sha256（双机一致）：`62f8efeb1a60c1296335aa49d9db607f5216bc27704b4dc6a5e7a2cff8cde87e`
- 语义依据：csrc/gguf_expert_cache.cpp `mapped_view(host, int64_t device)` 第二参即设备索引

## 环境变量覆盖（run_rank.sh 内，不入 wheel）
- `VLLM_SM70_ADMISSION_MODE=warn`：v1.6.0 准入预检多节点盲区（16 卡世界规模 vs 本机 8 卡）
- `VLLM_V41SK_LIB` / `VLLM_V41_INDEX_TILED_LIB`：wheel 相对回退路径不可用，指向自编译产物
- `VLLM_GGUF_EXPERT_CACHE_JIT=0`：wheel 无 csrc/，用预编译 _gguf_expert_cache_C
- YAML `safetensors-load-strategy: lazy`：auto-direct 在 101.5G 单张量 shm run 上 preadv EFAULT

## 模型侧制品（非 wheel，随模型目录）
- `engram-hash-sidecar.safetensors`（518,288B，sha256 `1b58338c…`）：engram_hash_sidecar.py 生成，双机字节一致
- `model.safetensors.index.json` 追加 4 张量（sha256 `4ccba6a2…` 双机一致），原件备份 `.bak-pre-sidecar`

## T9 审计补充（2026-12-12）

### 编译产物哈希登记（含 v41idx 双机差异说明）
| 产物 | v100-01 sha256 | v100-02 sha256 | 尺寸 |
|---|---|---|---|
| v41k.so | bf426afb82f569af107a6bb4b310a6c896991c87ff66ce86eafaeeca1f802984 | b06e9ebc81ec56004ed0a8eb573997225708460232e101f16980b51171e58c47f | 6,617,216 B（双机同） |
| v41sk.so | 5b5cdf6834bc9cc61531abfd3906e37001f7110dc0b304beaf1b97b5abcce46c | 1b1125bba0f99ca5328078a6675c723d9733184cceb45bb67af7eea52b31bb75 | 5,508,856 B（双机同） |
| v41q8.so | 22deda6addcbb2c10134b3714ca9d90305d6730cd2ba9e25847f37b216bf2d41 | f2facf0dd399c03e0f1a442b08ba05949da485cad40f323fb57b67ae12ce65ee | 1,022,008 B（双机同） |
| v41idx.so | 13a5e3d2047e47eb24473685c81c7b2f0e79b4465bc93b2ab34416c915b8fe9a | f063e2abbf0bb4f7059c275b33b8673cce4e17512c7cb22af8dfa876b2665900 | 206,192 / 206,168 B |

注：.so 哈希双机不同为编译非确定性（路径嵌入）；一致性以源码 sha256 为准（v41idx 五个源文件双机一致，T9 实证）。

### 已登记技术债（来自 T9 审计）
- TD-A 推理期 Triton JIT 编译警告（`_ring_insert`/`_rotate`/`_qdq`/`_clip_count_kernel`/`_dequant_fp16`，jit_monitor.py:103）→ 首启延迟尖峰，可经扩展 warmup 缓解
- TD-B 功耗墙 175W 已于 2026-12-12 生效（双机 8×175.00W 实证），但 `-pl` 重启失效——固化 systemd oneshot（02 部署指南 §10.3）待办
- TD-C 1Cat-vLLM/deploy 两仓无 git remote 异机镜像（单点真相源）
- TD-D v100-02 侧 `.ds-transfer.log` 传输日志单侧留存（v100-01 无）
- TD-E 算子回归日志命名不一致（smoke-qwen4-regression.log vs smoke-qwen4-v100-02.log）
- TD-F 现役档位为 max_num_seqs=1 / 16K 首启档——性能数字仅代表 C=1 口径，不可外推并发产能

## v1.5.3 venv（/data/venvs/llm153，实验专用）
- sitecustomize.py：与 llm env 同文件，sha256 a867f7b59f2e2971d0e09eceeb07d88bb5fbdabedcfe114354036f1162b05631
- vllm/model_executor/layers/deepseek_v41_engram_io.py：5 处 "local patch 2x8" 标记（构造期自检放宽 + mapped_view/counters/statistics/warmup/decode 行张量/sync/prefetch 设备比较 → self.device），sha256 ae4c6f7cd6d46ad093f82daed56b2a910f76dbc3025d4748f59b20a00641ea72（双机一致）

## llm161p venv（/data/venvs/llm161p，T4 解锁修复验证专用）
- wheel：`1cat_vllm-1.6.1+cu128l1-cp312`（fork tools/wheel_overlay.py 产物，官方 1.6.1+cu128 ce17a40c 基底）
- overlay：model.py（fix/batch-pp-commit @3441177，8 标记）+ engram_io（62f8efeb，2 标记）+ sitecustomize（a867f7b5）
- 成品 sha256：6759290893fc6c8ac058006350085feb682ee069127f8d5d3c6e3710fbe3772c（双机一致）
- 内核：复用主树 99d6994 构建 .so（= v1.6.1 内容，v41k/sk/q8）；运行时启动断言打印 pip 版本+标记数
