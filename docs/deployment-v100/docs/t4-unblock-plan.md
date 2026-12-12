# T4 解锁计划 v2（v1.5.3 回测 → 源码锁定 → 可移植本地补丁）

- 前置: docs/t4a-batch-failure-analysis.md（RCA：v1.6.0 批式路径 PP4 多请求确定性违约）
- 策略（用户拍板）: 1.6.1 评估（✅ 无修复）→ v1.5.3 隔离实测 → 源码锁 bug → 独立本地分支补丁（随上游版本可移植）
- 独立审核: 已过（4 个 P1 翻车点全部并入：隔离方案改 venv、等价性设防、core dump 看护、吞吐验收）

## B0 前置审计（零 GPU，已完成大半）
- ✅ v1.5.3 含全部 3 个 batch yaml 模板 + 全部批式 env（BATCH/WINDOW_RING/PP_MICRO/BATCH_DEBUG）
- ✅ v1.5.3 守卫同构（同 "batch debug (graph)"），但**无 `_armed_rows_queue`**——提交机械为 v1.5.3..v1.6.0 窗口内重写，与嫌疑清单（#1558/#1565/#1568/#1690）吻合
- ✅ engram_io 设备索引问题在 v1.5.3:291 同样存在（补丁类需按其源码重定位）
- ✅ v1.5.3 有 VLLM_V41K_LIB/V41SK_LIB（v41idx 待核，可能该版无此内核）
- ⏳ torch pin 决议（待 wheel METADATA；规则：patch 级差异→带注继续，minor+→隔离 env 装 pin 版并重建 .so）
- ⏳ NCCL_*/调优 env 对 1.5.3 的适用性审计表

## B 隔离环境（双机）
- B2 `python -m venv --system-site-packages ~/venvs/llm153`（替代 conda clone：MB 级、秒级、结构上不可能误触生产 env）+ `pip install --no-deps` 1.5.3 wheel（venv 层遮蔽 1.6.0，不卸载）
- B3 wheel 平台标签核对（cp312+cu128 ✓ 已知匹配）；`sys.prefix`/`vllm.__version__` 断言
- B4 移植 wheel 侧补丁（sitecustomize memfd；engram_io 设备索引按 1.5.3 重定位，before/after 摘录 + sha256 登记）；**设备索引运行时日志核对**（每 rank 打印实际索引）
- B5 v1.5.3 源码树 `/data/1cat-dev/1Cat-vLLM-v153/`；本地提交逐个 triage（机械类直 pick，语义类先验证 1.5.3 是否同病）；构建 .so **按版本分目录** + 版本戳（git describe+时间）
- B6 冒烟：import + .so 加载 + **最小 PP4×TP4 微跑（1-2 iteration）**
- B-EXIT gate: 标签核对/等价性表/torch pin 决议/.so 戳/双 rank 版本断言/磁盘余量 → 全过才进 C

## C v1.5.3 实测（决策门）
- C0 **C=1 sanity**（起服/出话/GSM8K 抽查 ≥8/10）——排除"本机环境跑不对"导致的误归因
- C1 run_rank 增加 venv 选择参数（默认路径回归验证不动 llm）
- C2 阶梯：预热×4 → N=2/4/8 → GSM8K@16；**ulimit -c 0**（core 看护）；双机 manifest sha256 diff；停机窗口计时
- C3 决策门 v2（三分支 + 前置）：
  - 前置: C0 过 + 等价性审计过 + 补丁重定位验证过，缺一则结论无效
  - **全绿（守卫计数=0 机器判定，N=2 重复 ≥3 次）** → C4 → D
  - **同签名崩**（同 DEBUG=2 槽位-轮次模式）→ 缺陷早于 v1.5.3 → D'（官方求证 + 窗口全量）
  - **异签名崩/部分绿** → 先查环境混杂（补丁/内核/栈），不进 D
- C4 **强烈建议**: v1.5.5+v1.5.6 wheel 同矩阵三点采样，把 232 提交 diff 面砍成子窗口

## D 源码锁定（双路径预置）
- D1 嫌疑面 diff 排序（model.py 提交机械 > gpu_model_runner 步进 > engine core > sched > spec）
- D2 时序实验（**独立 -exp 环境**，严禁入生产 env）：强制 armed queue 在下轮 forward 前同步 drain；**watchdog：无进度 T 分钟即 kill 记 FAIL**；DEBUG=2 轮次序号区分时序 vs 顺序；覆盖 N=2/4/8 而非单点；时限半天
- D2 不成立 → **revert 阶梯**: v1.6.0 源码逐个 revert #1690→#1568→#1558→#1565（每步时限 + 同判据），不留无定义路径
- D3 根因报告（现象/根因/修复/预防）

## E 本地分支修复（可移植补丁）
- E0 **决策门**: 部署工件拍板 v1.6.0+patch（最小生产 delta）vs v1.6.1+patch（回归须覆盖其 scheduler 差异）
- E1 分支 `local/batch-pp-fix`（基底随 E0）
- E2 验收（可机判）: 守卫=0 + 阶梯全绿 + GSM8K@16 ≥28/30 + 前缀一致 + C=1 回归（167.7 tok/s 基线，≥3 次中位数，±2% 容差）+ **C=8 吞吐 ≥1.5× 基线**（业务数值可调）+ E1 官方表全矩阵 C=1..64 对照
- E3 `git format-patch` 入 deploy 仓 + **自验脚本**（未修复版必红/修复版必绿）+ 随版本 rebase 流程说明
- E4 上游 PR/issue（发布需用户确认）

## F 收尾
- CHANGELOG / decision-log / runbook（env 矩阵、切换流程、回退） / 独立审计 / 实验资产退役清理（venvs/源码树标注+回收）

## 全局纪律（含回滚触发器）
- 生产 C=1 保持可切回；每次实测快照 active.env；一次一键；证据落 /data/logs/evidence + bench JSON
- **回滚触发器（任一即停并恢复生产）**: 磁盘 >85% / 生产 GPU Xid / 切回超时 >10min / core 写入失控
- 嫌疑提交序: #1690 > #1568 > #1558 > #1565（重写幅度×独立性排序）

---

## 计划 v3：T0 独立审核意见合并（全部 P1 采纳）
- **提交协议规格先行**（T3 前置一页）：行键=(req_id, generation)；恰一次账本含墓碑语义（排水先提交→迟到 counts 识别墓碑静默丢弃并计数）；对齐失败=协议违规硬失败（优先改造广播 payload 携带 req-id 向量，对齐由构造保证）；完结 flush 定义净负差值终结路径；**缺席 delta=0 引理**（缺席=无哈希=重现时 delta 可观测）显式化并加测试
- **sync 模式按行排水**（队头阻塞反例修复）：当前批中每个 pending 行 forward 前单独解决提交；条目仅为簿记，出队不再是唯一通道；async 维持队头消费（counts 有序广播）——两路径分开实现分开描述
- **v41_release/abort 全链清尸**：队列条目行、快照环槽位、_deferred、pending 修正项
- **T2 第一步产出 commit 状态全部消费者清单**（C2 state_batch、_commit_batch 双通道共账本）
- **快照环深度硬失败**（≤环深-headroom；触顶=队头阻塞信号）
- F4 重复武装断言提为必做；F2 改 turn-keyed 查找+一致性断言；counts 按稀疏处理
- **验收四门**：守卫=0（含 run 终止后 flush 一次 check_errors + 双步号日志）+ (a)跨 stage (req,turn,count) 序列逐条相等 + (b)每 req 终态 count 总和==实际生成数 + (c)提交链重放自验
- **E1 口径预置**：bitwise 门限 C=1 定形批；跨配置走四门+质量门
- V1 加 N=4 腿（N=2×3+N=4×1）；V1/V2 间插 2 节点小规模集成（跨机 counts 广播真实路径）；PP_MICRO 加 N=2 冒烟腿
- **金样本时点**：打补丁前于 1.6.0 C=1 采集归档（不可补）
- wheel overlay：RECORD 再生+文件模式保留+启动 import 探针打印补丁标记；内核构建显式 TORCH_CUDA_ARCH_LIST=7.0+ABI 自检
- 队列深度/年龄运行时指标；回滚触发器补"提交链自验失败/队列深度超限"
- T1 撞车检查扩大：扫 v1.6.1 后 upstream main 三文件新提交
