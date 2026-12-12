# CHANGELOG

## v0.2.0 — 2026-12-11
- T5：configs/serve-native-pp4-2n.yaml（PP4×TP4 双机本机化：/data 路径、engram_path、dspark 路径、DSpark5、16K 首启档）。
- T5：scripts/run_rank.sh（上游 run_pp4.sh 适配：nnodes=2、IPoIB 192.168.100.1/2、NCCL_IB_HCA=mlx5_0:1、CUDA 12.9、conda llm env、PYTHONPATH 源码树、VLLM_V41K_LIB）。
- T5：env/apikey 秘钥管理（0600、gitignore、仅 rank0 注入 VLLM_API_KEY）。
- T5：docs/bringup-runbook.md（启动顺序/就绪判据/验证集/回滚）。
- 事实修正：部署路线为双机 PP4×TP4（nnodes=2，每节点 2 stage，层切分 8,12,12,8），非 PP2×TP4（后者为上游 GGUF 量化单机路线）。
- 上游补丁：1Cat-vLLM 仓 bb5ce448（build.py 守卫 6→7，复审记录见提交信息）。

## v0.1.0 — 2026-12-11
- T1：工作区落位；上游源码基线 main-d04898a6-baseline（8421 文件与 Mac 镜像字节级核验一致）；deploy 仓骨架。
- 事实订正：接管期源码 tarball 非 v1.6.0 tag，实为 main@d04898a6（= v1.6.1 + 1 docs commit）；wheel 1.6.0 与源码版本错配符合上游集群实践（上游 = main 源码 + 1.5.2 wheel），维持现组合。

## v1.0.0 — 2026-12-12（双机部署达成）
- T7：双机 PP4×TP4 首次拉起成功（第 10 次尝试，8 项根因全部修复留痕；SM70 Ready @ 01:55:55）。
- T8 gate 全过：162.8 tok/s（上游口径，DSpark 3.692 tok/round）；GSM8K 28/30（/data/logs/gsm8k-30q-20261212.log）；14,571 tok 长文本 5.9s。
- T9 独立审计"有条件通过"→ 6 项整改闭环（175W 功耗墙、GSM8K/CRC 证据落盘、哈希登记、TD-A..F 技术债、HEAD 口径订正）。
- engram CRC 双机回读 PASS 且逐位一致（0xd78301f6 / 0x328391d5）。
- 当前档位：max_num_seqs=1 / 16K / kv 1GiB（首启档，并发调优见 runbook §7）。

## 2026-12-12（调参轮）
- T4a RCA 落档 docs/t4a-batch-failure-analysis.md：v1.6.0 VLLM_V41_BATCH 在 PP4 多请求下确定性崩溃（单轮在飞违约，守卫必要不可关）；C=1 档不受影响。T4b-d/T5a-b 挂起待解锁路径决策。
- fix(run_rank) 000ee5f：V41_CONFIG 生效（原硬编码基线 yaml，T4a 首跑因此为错误组合）；V41_ARGS 可覆盖 async 默认。
- 基础设施硬化：双机 /etc/hosts IPoIB 静态条目、base 互授集群密钥+known_hosts（switch_profile 不再依赖 Mac agent 转发）。

## 2026-12-12（T4 解锁 B/C 阶段）
- B 阶段完成：v1.5.3 wheel（sha256 三方一致）+ 双机 venv 隔离 + 补丁移植 + v41k/sk/q8 内核（cb97f37 戳）+ B-EXIT gate 全绿。
- C 阶段定案：C0 sanity 过（GSM8K 8/10）；阶梯矩阵：1.5.3 N=2 通过、N=4 同签名崩（starts 13/committed 9/pending 1）；PP_MICRO 两版皆更糟。**缺陷早于 v1.5.3，竞态定性；E1 全绿为其拓扑时序未触发**。
- D 阶段病灶（v1.6.0）：model.py commit(accepted_counts) 解码路径读死变量 _armed_rows（全仓无赋值方，半成品重构遗留）——采样计数提交从未执行，仅剩调度器进度排水一条腿，流水线深度下必失守。
- 工具链：run_rank 参数化 V41_PY/V41_REPO（含两次顺序修正）、core guard、版本断言；Mac 下载+scp 传轮（主机直连 GitHub 不稳）。

## 2026-12-12（T4 解锁·T4 部署）
- T2/T3：fork GeerMrc/1Cat-vLLM fix/batch-pp-commit（722ccc7+3441177+4820649）——seq 标记/级联限位/按行排水/清尸/环保护；五用例+50 trial soak 全绿；红绿对闭合（原始 v1.6.1 直出生产同签名 33/37）。
- T4：wheel_overlay.py 管线（RECORD 再生/模式保留/版本 +cu128l1/五指纹清单）→ 双机 llm161p venv 冒烟全绿。

## 2026-12-12（T5 验证 + T6 沉淀）
- T5 全门通过：V0 sanity（GSM8K 8/10）；V1 async+micro 阶梯全绿守卫 0；V2 GSM8K@16 28-29/30、C=8=309.7 tok/s(1.73×基线)、C=1 回归 +0.8%、C=16/32/64 全绿；V3 soak 286/286 零失败（2h 窗口补满中）。
- 测量协议缺陷发现与修正：切换后首测=冷启动伪影(~125)，弃一测后金样 179.8 复现；曾据此误判"1.6.1 回退 31%"/"修复回归"，三点归因+连测证伪。
- 生产候选定案：1cat_vllm-1.6.0+cu128l1（sha 4061d5d6，venv llm160p）。
- T6：profiles/README.md（env 矩阵+档位+测量纪律）、docs/new-host-provision.md（同硬件快速复用清单）、docs/t4-batch-rca-final.md（RCA 终版四段）。
