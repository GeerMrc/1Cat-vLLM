# 双机 bring-up runbook（PP4×TP4 · DeepSeek-V4.1-Flash-1017）

## 前置（已完成，见 CHANGELOG）
- 源码基线 main-d04898a6-baseline + build.py 守卫补丁（bb5ce448）
- dspark: /data/models/ds41-1017-dspark（2401 张量，符号链接）
- engram: <model>/engram/engram-{01,14}.rows（CRC 回读校验通过为准）
- v41k: 1Cat-vLLM/benchmarks/deepseek_v41/v41k/build/{v41k,v41sk,v41q8}.so

## 启动（先 rank1 后 rank0）
```bash
# v100-02:
setsid nohup /data/1cat-dev/deploy/scripts/run_rank.sh 1 > /data/logs/ds41-rank1.log 2>&1 < /dev/null &
# v100-01:
setsid nohup /data/1cat-dev/deploy/scripts/run_rank.sh 0 > /data/logs/ds41-rank0.log 2>&1 < /dev/null &
```
权重装载参考：上游 Dev-3 SATA 重载 ~4.5 分钟；NVMe 预期更快。首次启动含 GGUF 专家缓存 JIT 一次开销。

## 就绪判据（全绿才算过）
1. 两台各 8 个 worker 进程存活，无 crash loop
2. rank0 日志出现 `1Cat-VLLM SM70 Ready`
3. `curl -s http://192.168.100.1:18000/v1/models -H "Authorization: Bearer $(cat env/apikey)"` → 模型可见
4. 双语生成正确性（中英各 1 条，temp=0）
5. 7K 真实长文本 via `long_check.py`

## 验证集（上游口径）
- 算子回归（每节点，停服务后，CUDA_VISIBLE_DEVICES=0）：
  decode_kernel_check.py（806 例）/ moe_kernel_check.py / attention_post_check.py（112 逐位）/
  attention_prep_check.py / greedy_head_check.py（137 项）/ moe_swiglu_check.py（87 逐位）
- 性能基线：C=1 短上下文 ≥150 tok/s（SXM2 分支下限；上游 4 节点参考 179 tok/s）
- GSM8K 30 题（如可经 modelscope 获取；否则以上游 long_check + 固定 prompt diff 替代并记录口径）

## 停止
```bash
pkill -f "vllm.entrypoints.cli.main serve"   # 两台各执行；模式含字符类防自配
```

## 回滚
停服务 → git -C 1Cat-vLLM checkout main-d04898a6-baseline（或 bb5ce448）→ 重建 v41k → 旧 YAML 重启。权重/engram/dspark 不动。

## 已知红线
- 功耗墙 175W（03-P1）；max-model-len 调档一次一键（03-P4）；v100-01 RAM 观察（双 Engram 表 203G/251G，swap 已禁用）
