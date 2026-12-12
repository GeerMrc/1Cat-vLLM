# T4a 批式并发档失败分析（RCA）

- 任务: T4a C=8 eager bring-up（调参轮阶段二第一步）
- 结论: **BLOCKED——上游 v1.6.0 `VLLM_V41_BATCH` 路径在 PP4 多请求下确定性崩溃**；本方工具缺陷一层已修复；服务已回退 C=1 稳定档
- 日期: 2026-12-12
- 证据: `/data/logs/evidence/T4a-crash-20261212-032435/`（首次）、`/data/logs/evidence/T4a-repro-20261212-113838/`（受控复现，DEBUG=2，含 1,023 条 commit 轨迹）

## 1. 现象

- N=1 串行请求全部正常（预热 4/4、内容正确）；**N=2 必挂**：先 300s 悬挂，worker 死亡后全部 500；GSM8K 0/30。
- 三种配置全部复现（详见 §3）：错误组合（首次）、正确上游模板（eager+同步调度+预热）、正确模板+`VLLM_V41_PP_MICRO=1`。

## 2. 根因（两层）

### L1 本方工具缺陷（已修复，commit 000ee5f / 36d3c6b）

`run_rank.sh:49` 将 `--config` 硬编码为基线 yaml，`active.env` 的 `V41_CONFIG` 从未生效。
首次 T4a 因此实际运行「C=1 基线档（FULL 图捕获 + max_num_seqs=1 + async 调度）+ 仅 env 打开批式机器」——上游从未发布的组合。
图重放不执行 Python（`v41_set_batch` 注释原话），批式哈希状态必然失同步；错误分支名即 "batch debug (graph)"。
加 `VLLM_V41_BATCH_DEBUG=2` 后该组合在**启动图捕获阶段**即崩（`operation not permitted when stream is capturing`），进一步佐证。

### L2 上游缺陷（确认，未修复于 v1.6.0 与 main@d04898a6）

配置修正后（与上游 `serve-native-pp4-batch.yaml` 逐键一致：seqs=8 / eager / NONE 图 / 同步调度 / prefix-cache off，且已完成串行预热），
N=2 依然 100% 崩溃。DEBUG=2 同步检查命中并带出完整状态：

```
RuntimeError: V4.1 batch debug: row 0 slot 6 starts at 15 (6 tokens), committed 11, pending 1; slots [6] qsl [0, 6]
RuntimeError: V4.1 batch debug: row 0 slot 5 starts at 12 (1 tokens), committed 11, pending 1; slots [5] qsl [0, 1]   ← PP_MICRO=1 时
```

语义：同一槽位**连续两轮 forward 之间无 commit**（pending=1 未清、起点跳过上一轮接受量）。
PP 流水线天然多轮在飞，而 `_bhash_request` 的守卫与新 forward 的 `_bhistory_candidates` 写入均假设单轮在飞——
后者会**覆写未提交轮的 candidates 缓冲**，即哈希历史存在实际损坏路径，守卫拦截是必要的，不能以"关检查"绕过。
PP_MICRO=1（微批路径，`_v41_wait_rounds` 门控）同样违约，仅步长不同（1 token）。

回退窗口：E1 官方并发表（C=1..64 全绿）为 **v1.5.3** 所测；v1.5.3..v1.6.0 共 232 提交，
主要嫌疑为解码/PP 调度重写 #1565 / #1568 / **#1690（dynamic DSpark，重写 gpu_model_runner ±285 行与 engine/core ±129 行）**。
v1.6.0↔main 的 `deepseek_v41_engram.py` 零差异，无现成修复可摘。

## 3. 复现矩阵（全部留痕）

| # | 配置 | 结果 |
|---|---|---|
| 1 | 基线 yaml（实际加载）+ BATCH=1 + WINDOW_RING=0 + async + FULL 图 | N=1 慢速完成后 N=2 崩（graph 分支，33/37） |
| 2 | 同上 + BATCH_DEBUG=2 | **启动图捕获即崩**（stream capturing 违规） |
| 3 | 正确 batch8-eager yaml（修复后）+ 同步调度 + 预热 | 串行 4/4 OK；N=2 崩（15/11, pending 1） |
| 4 | #3 + PP_MICRO=1 | N=2 崩（12/11, 1 token 微步） |

## 4. 处置

- 服务回退 C=1 生产档并验证（130s 就绪，生成正确）。
- 本轮剩余任务在 C=1 稳定路径推进：T3 基线复测/锁频 A/B、T5c prefill 专项、T5d JIT 预热、T6 soak、T7 systemd 生产化、T8 质量回归、T10 沉淀。
- **T4b/T4c/T4d（C=8/64 并发阶梯）与 T5a/T5b 挂起**，解锁依赖（三选一，待用户拍板）：
  1. 上游修复后跟进（可先提 issue 附本 RCA，发布需用户确认）；
  2. 并入已单独立项的 1.6.1+ 升级项目（若新版本修复）；
  3. 评估降级 v1.5.3 wheel（E1 同源版本，但需整轮回归）。

## 5. 附带修复（本轮基础设施硬化）

- 双机 `/etc/hosts` 静态 IPoIB 条目（v100-01/02 → 192.168.100.1/2），消除实验室 DNS 抖动导致的主机间解析失败。
- 双机 base 用户互授 ed25519 集群密钥 + known_hosts 预填（此前 switch_profile 依赖 Mac agent 转发，工具 shell 下静默失败）。
- `run_rank.sh` 尊重 `V41_CONFIG`（默认回退基线 yaml，向后兼容）；`V41_ARGS` 可覆盖默认 `--async-scheduling`（batch 档传 `--no-async-scheduling`）。
