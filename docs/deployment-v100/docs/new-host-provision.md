# 新 v100 对主机接入清单（同硬件 8×V100-SXM2-32G ×2 快速复用）

适用：复刻当前双机 PP4×TP4 DS-V4.1-Flash-1017 服务栈到一对新主机。

## 1. 系统层
- [ ] ubuntu-base-env 标准化接管（驱动 ≥ 本栈验证版本、CUDA 12.9、IPoIB mlx5_0:1）
- [ ] /etc/hosts 静态互解（两台互写对方 IPoIB IP + 自身，防实验室 DNS 抖动）
- [ ] base 用户互授 ed25519 集群密钥 + known_hosts 预填（双向自通）
- [ ] 175W 功耗墙 + -lgc 1450 锁频（-lmc 不支持，HBM 已 877）
- [ ] nvidia-smi persistence-mode on

## 2. 存储与数据
- [ ] /data 分区 ≥1.5T（40% 水位起步）
- [ ] 模型三件套：DeepSeek-V4.1-Flash-1017（含 engram/ + sidecar + index 追加，sha 见 local-patches.md）、ds41-1017-dspark
- [ ] deploy 仓 clone（v100-01 为唯一编辑点，02 为镜像）

## 3. Python 栈
- [ ] conda env llm（python3.12 + torch 2.10.0+cu128 + triton 3.6.0）
- [ ] venv 矩阵（见 profiles/README.md）：llm160p（生产候选）= venv --system-site-packages + pip install --no-deps overlay 轮
- [ ] overlay 轮来自 fork tools/wheel_overlay.py（Mac 本地构建 → scp 上机，勿主机直连 GitHub）

## 4. 内核
- [ ] 1Cat-vLLM 源码树（99d6994 基线）→ benchmarks/deepseek_v41/v41k/build.py 构建 v41k/sk/q8（PATH 带 llm env bin、CUDA_HOME=/usr/local/cuda-12.9）
- [ ] 双机 sha256 一致 + STAMP 文件

## 5. 服务与验收（逐门过，证据入 /data/logs/evidence/）
- [ ] 启动断言四元组正确（version/pip/fixmarkers/kernels）
- [ ] V0：C=1 sanity（起服 130-160s、出话、GSM8K≥8/10）
- [ ] V1：批式 async 阶梯 N=2×3+N=4+N=8，守卫计数=0（机器判定）
- [ ] V2：GSM8K@16 ≥28/30、C=8 ≥1.5×基线、C=1 金样 ±2%（弃一测协议）
- [ ] V3：2h mixed soak 零失败零守卫零 Xid
- [ ] 回滚触发器戒备：磁盘>85% / Xid / 切回>10min / 守卫非零

## 6. 已知边界
- pkill 远端命令勿与自身命令行同模式（自匹配杀会话）
- 切换后首测为冷启动伪影（~125 tok/s），弃之
- C=64 解码超出图上限 192 跑 eager（宽度/微批优化另立）
