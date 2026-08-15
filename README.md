# FeedGuard

FeedGuard v2 是一个面向电商商品 Feed 质量的轻量、完整 ML Systems / MLOps 参考项目。
它把可复现的商品匹配实验、人工审核队列、安全字段修复、质量与漂移监控、数据库恢复，以及带签名的不可变发布证据，收敛在一个单实例服务中。

系统不会自动合并或删除商品。唯一允许写入的商品字段是缺失的 `brand`，并且必须同时满足精确主数据证据、操作员审批、乐观锁、事务性应用、应用后验证和审计记录等条件。

## 项目体现的能力

- **模型能力：** 冻结的 E1 TF-IDF/结构化特征 Champion、FP32 ONNX Cross-Encoder Challenger、ONNX parity 与 INT8 量化测试、hard-negative/unseen 切片、校准、bootstrap 区间和显式 abstention。
- **实验治理：** 固定数据哈希和候选 ID、MLflow runs 与 Registry alias、冻结晋级门禁；当 Challenger 不满足延迟或队列质量要求时，诚实地保留 `online champion + offline shadow` 决策。
- **系统能力：** 扫描、审核、可追溯的修正审核、反馈导出、安全 Patch approve/apply/verify/rollback，以及确定性的质量与漂移窗口。
- **部署能力：** 签名 CPU-only 镜像、非 root 运行、Alembic 迁移、可验证 SQLite 备份/恢复、可选 Prometheus/Grafana、SBOM、依赖审计和基于 digest 的回滚证据。
- **可靠性：** artifact 与审计检查 fail-closed、CSRF/session/RBAC 边界、幂等、乐观锁、短 SQLite 事务、SHA-256 审计链、故障注入和 schema 匹配的回滚快照。

## 架构概览

```text
ProductInput batch (<=100)          frozen Catalog + B0 top-20 retrieval
          |                                      |
          +-------------------+------------------+
                              v
                    calibrated E1 champion
                              |
                bounded FP32 challenger evidence
                    (offline shadow only)
                              |
                 deterministic review priority
                              |
              ReviewTask -> append-only decisions
                              |
                 feedback export + quality/drift

missing brand + exact MasterRecord -> proposal -> approve -> apply -> verify
                                                               |
                                                       failure -> rollback

SQLite WAL + Alembic + verified backups + AuditEvent hash chain
signed artifact -> non-root CPU-only image -> optional observability profile
```

SQLite 是运行时约束：一个 Uvicorn worker、WAL、5 秒 busy timeout、短事务，以及本地磁盘或 Docker local volume。不支持网络盘和同步文件系统。

## 快速开始

复用已有 Conda 环境：

```powershell
conda activate pytorch_env
python -m pip install -e . --no-deps
python -m feedguard.cli migrate --db-url sqlite:///data/feedguard.db
python -m feedguard.cli serve --host 127.0.0.1 --port 8000
```

打开 <http://127.0.0.1:8000/ui/login>。本地演示密钥为：

- reviewer：`dev-reviewer-key`
- operator：`dev-operator-key`
- admin：`dev-admin-key`

以上密钥仅用于本地演示。共享或部署服务前，必须替换所有角色密钥和 `FEEDGUARD_SESSION_SECRET`。Swagger 地址为 <http://127.0.0.1:8000/docs>，完整的审核和安全修复流程也可以通过服务端渲染的 UI 操作。

通过 API 扫描内置 fixture：

```powershell
$headers = @{"X-API-Key" = "dev-operator-key"}
$products = Get-Content -Raw data/fixtures/demo_products.json | ConvertFrom-Json
$body = @{products = $products; dry_run = $true} | ConvertTo-Json -Depth 10
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/scans `
  -Headers $headers -ContentType "application/json" -Body $body
```

审批、应用、审核决策、反馈导出和回滚都是独立的认证操作。每个写操作都要求 `Idempotency-Key`，UI 表单额外启用 CSRF 防护。

## 最终模型决策

生产服务保留 `e1-tfidf-lr-v1` 作为在线 Champion。FP32 ONNX 与 PyTorch 参考实现的最大绝对误差为 `4.62e-7`，但独立 Top-2 p95 为 `6.88s`，超过冻结的 5 秒门限；同时没有候选阈值满足队列质量门限。INT8 将 artifact 从约 91 MB 压缩到 23 MB，但 Top-20 排名集合一致性只有 `0.90`，低于要求的 `0.98`。

最终、由证据支持的决策是：

```text
E1 online champion + FP32 offline shadow; INT8 rejected
```

Champion 和 Challenger 都可以在本地 MLflow Registry 中查询；运行时镜像不连接 MLflow，也不会动态加载模型。

## 复现实验

```powershell
python scripts/download_data.py
python scripts/prepare_data.py
python scripts/train.py --models e0,e1,e2
python scripts/train_cross_encoder.py --epochs 1 --micro-batch 4 --gradient-accumulation 8
python scripts/export_onnx.py
python scripts/evaluate_cascade.py
python scripts/build_monitoring_baseline.py
python scripts/register_models.py
```

WDC 原始和派生行数据被有意排除在 Git 之外。下载地址和 SHA-256 已固定。WDC benchmark 标签、作者编写的合成 fixture，以及本地人工审核反馈会作为不同来源单独存储和报告。

## 容器部署

```powershell
docker compose up -d --build
docker compose ps
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

启动可选的本地观测组件：

```powershell
docker compose --profile observability up -d
```

这会启动固定版本的 Prometheus 和 Grafana，端口分别为 `9090` 和 `3000`。核心服务不依赖这两个组件，即使停止它们也应保持健康。

V2 服务镜像以非 root UID `999` 运行，并且不包含 Torch、CUDA、MLflow、ONNX 工具链、训练 Parquet、包安装器或签名私钥。已验证的本地镜像 digest 记录在 `reports/v2-release-evidence.json` 中；在其他 Docker 引擎上重建可能得到不同 digest，需要重新生成发布证据。

## 验证

```powershell
python -m ruff check src tests scripts migrations
python -m ruff format --check src tests scripts migrations
python -m mypy src
python -m pytest --cov=feedguard --cov-report=term-missing --cov-fail-under=80
python scripts/benchmark_service.py
python scripts/sign_release.py verify `
  --manifest artifacts/production/manifest.json `
  --public-registry configs/trusted_public_keys.json
docker compose config --quiet
docker compose --profile observability config --quiet
```

最终本地运行通过 83 个测试，综合 statement/branch coverage 为 81.48%。在 Catalog=5,000、batch=100、concurrency=1 的基准下，p50 为 `2.46s`，p95 为 `2.63s`，最大值为 `2.73s`，低于 `5s` 门限。

容器启动、重启、备份/恢复、V2 回滚，以及 schema 匹配的 V1 快照回滚都实际执行过，而不是只写在文档中。

## 重要限制

- 仅覆盖英文和声明过的商品 schema。
- 使用静态本地开发密钥和签名 session，不包含 OAuth、SSO 或多租户。
- 只允许基于精确 `source_product_id` 主数据证据修复一个字段：`brand`。
- 重复评分和审核标签是审核证据，不会自动变成事实，也不会自动修改商品。
- Calibration profile 是敏感性场景，不代表真实线上流量比例。
- 漂移报告将本地窗口与冻结 baseline 比较；合成漂移测试只证明检测器行为。
- 审计链可以检测应用数据库内部的变化，但不是外部公证或不可变存储。
- 这是单实例本地 Linux 容器部署，不包含真实商户接入、分布式 worker、在线学习或自动模型晋级。

更多信息请阅读：[架构](docs/ARCHITECTURE.md)、[API/UI 指南](docs/API_GUIDE.md)、[V2 数据卡](docs/DATA_CARD_V2.md)、[V2 模型卡](docs/MODEL_CARD_V2.md)、[V2 评估报告](docs/EVALUATION_REPORT_V2.md)、[运维手册](docs/OPERATIONS_RUNBOOK.md)、[威胁模型](docs/THREAT_MODEL.md)、[发布证据](docs/RELEASE_EVIDENCE_V2.md) 和 [限制说明](docs/LIMITATIONS.md)。

原始 V1 证据仍保留在 `docs/DATA_CARD.md`、`docs/MODEL_CARD.md`、`docs/EVALUATION_REPORT.md`、`docs/RELEASE_CHECKLIST.md` 和 `reports/` 中。V1 以 42 个测试、81.32% coverage 和 2.10 秒 p95 完成；V2 在不改写历史证据的前提下扩展了它。
