# V4.1 PP 批式提交缺陷 RCA 终版（现象/根因/修复/预防）

- 版本影响：1Cat-vLLM v1.5.3–v1.6.1 全系（`VLLM_V41_BATCH=1` + PP 多请求）
- 修复：fork `GeerMrc/1Cat-vLLM` 分支 `fix/batch-pp-commit`（722ccc7 + 3441177，基底 v1.6.1，model.py 零差异适用于 1.6.0）
- 上游关联：issue #1745（同症状独立报告，4 节点拓扑）、PR #1746（串行可用、并发快照错位、未合入任何 tag/main）

## 1. 现象
批式并发下确定性崩溃：`V4.1 batch debug (graph): row X slot Y starts at A (N tokens), committed B, pending 1`
——同一槽位连续两轮 forward 无中间 commit。断裂点随版本调度激进度与流水深度漂移：
1.6.0 客户端 N=2 必崩（含 PP_MICRO）；1.5.3 N=2 过、N=4 崩；1.5.3+PP_MICRO N=2 崩。

## 2. 根因（两层）
- **通道死亡**：#1572 队列重构废弃了 `_armed_rows` 的生产者但漏改 `commit()` 消费端——
  async 模式下末级广播来的采样计数在非末级 stage 门口被死分支静默丢弃；
  v1.5.3 则是"缺席行 -1 跳过且无条件清空 armed + 迟到计数丢弃"。
- **排水缺陷**：同步模式仅有差值排水一条腿，其条目级语义（v1.5.3 清空丢弃 / v1.6.x 队头永锁、
  len==1 盲弹、负差值无下界）在"armed 解码行缺席某步"（如 prefill 块独占 token 预算）时丢提交
  → 槽位 pending 永滞 → 守卫正确拦截（未提交轮 candidates 会被下轮覆写=真实损坏路径，不可关）。

## 3. 修复（协议规格：fork docs/development/batch-commit-protocol.md）
- 每执行 forward 记轮次 seq；`commit()` 仅在队头 seq 精确匹配时消费（counts 对齐由接收路径构造保证）；消费后断言队列已空（一轮一条 + 一轮一收的结构不变量，违反=丢收）
- （T7 审计订正：曾记载的"级联限位"为不可达死代码，已移除并改为上述断言；跨条目重复计数在结构上不可达）
- 排水改**按行**：缺席存活行保留义务（缺席=无哈希=重现时 delta 可观测引理）、负差值保留、条目空才出队
- `v41_release` 全链清尸；活 turn 环保护；环深硬限 56/64；重复武装断言；#1746 四 hunk parity

## 4. 验证
- 协议级：五用例 + 50 trial 随机 soak（含每 req 终态对账）全绿；红绿对闭合
  （同一测试打原始 v1.6.1 首用例即崩 `forward at 37, committed 33, pending True` = 生产签名逐字一致）
- 真机级（v100-01/02，1.6.0+fix 生产候选）：N=1..64 全并发零守卫；GSM8K@16 28-29/30；
  C=1 金样回归 +0.8%；C=8 吞吐 1.73× 基线；2h mixed soak **4,004 请求零失败**（14 轮×286，守卫/Xid 全程 0，尾延迟无漂移，证据 /data/logs/evidence/v3-soak-20261212-154851/）

## 5. 预防
- 批式提交路径测试盲区（上游 `_BATCH=False` 零覆盖）已由本 fork 测试补上；
  移植纪律：上游每次 release 用 `V41_MODEL_PY` 红绿自验脚本双向验证后再 rebase
- 测量纪律：切换后弃一测（冷启动 JIT 伪影 ~30%）
- 多 venv 矩阵 + 启动断言四元组（version/pip/fixmarkers/kernels）防错载
