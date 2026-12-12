# 环境矩阵（v100-01/02 双机，2026-12-12 定稿）

| venv | wheel | 用途 | 状态 |
|---|---|---|---|
| `~/miniforge3/envs/llm` | 官方 1.6.0+cu128 | 冒烟基线（金样源） | 可用 |
| `/data/venvs/llm160p` | **1.6.0+cu128l1**（fix/batch-pp-commit@3441177） | **生产候选** | 推荐 |
| `/data/venvs/llm161p` | 1.6.1+cu128l1（同修复） | 1.6.1 路线验证 | 可用 |
| `/data/venvs/llm161s` | 1.6.1+cu128ls1（原版 model.py，归因用） | 对照 | 保留 |
| `/data/venvs/llm153` | 官方 1.5.3+cu128（含 5 标记 io 补丁） | 回测存档 | 待 T7 处置 |

- 全部 venv 均 `--system-site-packages` 于 llm conda env（torch 2.10.0+cu128 栈共享）
- 内核 .so：`/data/1cat-dev/1Cat-vLLM/benchmarks/deepseek_v41/v41k/build/`（99d6994 构建 = v1.6.1 内容，全部 venv 共用；1.5.3 专用内核在 `1Cat-vLLM-v153/`）
- overlay 轮与五指纹清单：`/data/src/*.whl` + fork 仓 `tools/wheel_overlay.py`

## 服务档位（switch_profile.sh 用法）
```bash
# 生产候选批式档（async 调度 = 真计数通道）
ssh v100-01 bash /data/1cat-dev/deploy/scripts/switch_profile.sh /data/1cat-dev/deploy/configs/serve-native-pp4-2n-batch8-graph.yaml VLLM_V41_BATCH=1 VLLM_V41_WINDOW_RING=0 VLLM_V41_BATCH_DEBUG=1 V41_PY=/data/venvs/llm160p/bin/python
# C=1 档（金样口径）
ssh v100-01 bash .../switch_profile.sh .../serve-native-pp4-2n.yaml V41_PY=/data/venvs/llm160p/bin/python
```
注意：批式档**不传** `V41_ARGS=--no-async-scheduling`（async 是修复的计数通道；sync 仅兜底）。

## 测量纪律（T5 教训）
每次切换后**先弃一测**（冷启动 JIT/autotune 伪影 ~30%），取第二测为值。
