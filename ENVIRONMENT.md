# FeedGuard v2 Environment

> 目标：优先复用现有 GPU PyTorch，只补缺失依赖；开发、训练、实验和 API 使用同一个
> Conda 环境，部署使用不含 Torch/CUDA/ONNX 的 CPU-only Linux 容器。

## 1. 当前机器盘点

| 项目 | 当前状态 | 结论 |
|---|---|---|
| OS | Windows 11 10.0.22631 | 满足 |
| CPU | AMD Ryzen 5 5600H | 满足 |
| RAM | 15.9 GB | 满足；训练时不要同时运行高内存任务 |
| GPU | NVIDIA GeForce RTX 3050 Ti Laptop GPU，4 GB VRAM | 满足受限 MiniLM Cross-Encoder 微调 |
| NVIDIA Driver | 566.03 | 满足 CUDA 12.x minor compatibility |
| 工作盘剩余空间 | D: 约 70 GB | 满足；建议始终保留至少 20 GB |
| Git | 2.52.0.windows.1 | 已安装 |
| Conda | `C:\ProgramData\anaconda3` | 已安装 |
| Docker Desktop | 29.4.1 | 已安装 |
| Docker Compose | v5.1.3 | 已安装 |
| WSL | WSL 2 + Ubuntu | 已安装 |
| Docker Linux Engine | 已启动并通过 `hello-world` | 满足 |
| VS Code | 已安装 | 可选 |
| uv / Make / GitHub CLI | 未安装 | v1 不需要，不安装 |

## 2. Python 与 GPU PyTorch

必须使用：

```text
C:\Users\LEGION\.conda\envs\pytorch_env\python.exe
```

或先执行：

```powershell
conda activate pytorch_env
```

已验证：

```text
Python                 3.11.14
torch                  2.5.1+cu121
torchvision            0.20.1+cu121
torchaudio             2.5.1+cu121
torch.cuda.is_available() = True
CUDA runtime           12.1
GPU                    NVIDIA GeForce RTX 3050 Ti Laptop GPU
sentence-transformers  5.3.0
transformers            4.57.1
accelerate              1.11.0
```

系统 PATH 中的普通 Python 3.11.3 没有 PyTorch，因此：

- 不要用未激活环境的 `python` 训练；
- 不要使用裸 `pip`，它当前可能指向 Conda base；
- 统一使用 `python -m pip ...` 或 `conda run -n pytorch_env python ...`。

本项目使用 PyTorch 预编译 CUDA wheel，不从源码编译，所以 v1 不要求单独安装：

- CUDA Toolkit；
- cuDNN SDK；
- Visual Studio Build Tools / MSVC；
- NVIDIA Container Toolkit。

## 3. 已存在且直接复用的 Python 依赖

| 类别 | 依赖 |
|---|---|
| GPU/训练 | torch、torchvision、torchaudio、accelerate |
| Transformer | sentence-transformers、transformers、safetensors、huggingface-hub |
| 数据/ML | numpy、scipy、pandas、pyarrow、scikit-learn、joblib |
| 分析 | matplotlib、seaborn |
| 基础 | pydantic、PyYAML、httpx、prometheus-client |

这些包不应为了 FeedGuard 无故升级或重装。M0 先记录精确版本，再生成 lock 文件。

## 4. 已补齐的 FeedGuard Python 依赖

以下依赖已安装到现有 `pytorch_env`，没有升级或重装 torch、transformers 和 sentence-transformers。

| 分组 | 依赖与当前版本 | 用途 |
|---|---|---|
| 数据训练 | datasets 4.8.5 | CrossEncoderTrainer 数据集 |
| 实验 | mlflow 3.14.0 | 参数、指标、artifact、signature 和训练曲线 |
| API | fastapi 0.141.1、uvicorn 0.52.0 | HTTP 服务 |
| 持久化 | sqlalchemy 2.0.51 | SQLite 数据访问与事务 |
| 日志 | structlog 26.1.0 | JSON structured logging |
| 匹配基线 | rapidfuzz 3.14.5 | E0 fuzzy baseline |
| 测试 | pytest 9.1.1、pytest-cov 7.1.0、pytest-asyncio 1.4.0 | unit/integration/safety |
| 工程质量 | ruff 0.16.0、mypy 1.20.2、types-PyYAML 6.0.12.20260724 | lint、format、typecheck |
| ONNX 实验 | onnx 1.22.0、onnxruntime 1.28.0 | challenger 导出、parity、量化和离线 benchmark |
| v2 Web/迁移/签名 | Alembic 1.18.5、Jinja2 3.1.6、python-multipart 0.0.32、itsdangerous 2.2.0、cryptography 48.0.1 | schema migration、服务端 UI、session 和 Ed25519 |
| 供应链 | pip-audit 2.10.1、cyclonedx-bom 7.3.1 | 依赖审计和 CycloneDX SBOM |

本次安装遵循：

- 只安装缺失项；
- 使用 `--upgrade-strategy only-if-needed`；
- 不把 torch、transformers、sentence-transformers 放进补包命令；
- 安装后已执行 `python -m pip check` 和 GPU 回归 smoke。

由于安装时直接调用了环境内解释器，pip 可能提示部分命令行脚本目录不在 PATH。这不影响项目；激活 `pytorch_env` 后统一用 `python -m pytest`、`python -m ruff` 和 `python -m mypy` 即可。

## 5. Cross-Encoder 的本机安全预算

默认模型：

```text
cross-encoder/ms-marco-MiniLM-L6-v2
```

默认训练限制：

```text
max_train_pairs    20,000
epochs             <= 2
max_length         256
micro_batch        4
gradient_accum     8
effective_batch    32
mixed_precision    fp16
formal_runs        <= 3
total_time_budget  <= 8 hours
```

若发生 CUDA OOM：

1. 将 `micro_batch` 从 4 降到 2，再降到 1；
2. 相应提高 gradient accumulation，尽量保持 effective batch；
3. 不升级模型规模、不延长 epoch；
4. 记录 OOM 和最终峰值显存，不隐藏失败 run。

v2 的 Cross-Encoder 未通过模型晋级门禁，最终只保留为离线 shadow evidence。生产服务不
加载 Cross-Encoder 或 ONNX Runtime，默认 Docker 镜像为 CPU-only。

## 6. Docker 一次性准备

Docker Desktop 已安装并已通过 Linux `hello-world` smoke。机器重启后如 engine 未运行，执行：

```powershell
Start-Process "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe"
docker version
docker compose version
docker run --rm hello-world
```

运行约束：

- Uvicorn `workers=1`；
- SQLite 文件挂载到 Docker local volume；
- 不把 SQLite 放到 SMB/NFS/OneDrive 等网络或同步目录；
- 建议 Docker 可用内存至少 6 GB、CPU 至少 4 核；
- 保留至少 20 GB 可用磁盘。

## 7. 网络与端口

首次准备和训练需要访问：

- `pypi.org`、`files.pythonhosted.org`；
- `huggingface.co`、Hugging Face 模型文件域名；
- `download.pytorch.org`，仅在现有 Torch 需要恢复时使用；
- `webdatacommons.org`、`data.dws.informatik.uni-mannheim.de`；
- Docker Hub / `ghcr.io`。

本地端口：

- `8000`：FeedGuard API；
- `5000`：MLflow UI，仅训练/实验时启动。
- `9090`：Prometheus，仅 `observability` Compose profile；
- `3000`：Grafana，仅 `observability` Compose profile。

## 8. 不需要安装

- Node.js / npm；
- Java / Maven / Gradle；
- Make；
- GitHub CLI；
- uv；
- CUDA Toolkit / cuDNN SDK；
- Visual Studio C++ Build Tools；
- PostgreSQL / Redis；
- Kafka / Celery / Airflow；
- Kubernetes / Minikube；
- React 或其他前端工具链。

## 9. 安装后统一验证

2026-07-31 已完成：

- `pip check`：无损坏或冲突依赖；
- CUDA：可用，实际完成 256 × 256 GPU 矩阵乘法；
- Sentence Transformers：`CrossEncoder` 导入成功；
- MLflow：导入及 `infer_signature` 成功；
- FastAPI、Uvicorn、SQLAlchemy、Structlog、RapidFuzz：导入成功；
- Ruff、Mypy、Pytest：命令行启动成功；
- Docker Linux engine：`hello-world` 成功。
- ONNX/ONNX Runtime：FP32 parity 和 INT8 量化评测完成；
- Alembic：v1 -> v2 -> audit head `0003_audit` migration/restore 完成；
- pip-audit：39 个服务依赖中 0 个已知漏洞；
- CycloneDX SBOM：已生成 `reports/sbom-service.cdx.json`。

以后更换环境或升级依赖时，在 `pytorch_env` 中重新执行：

```powershell
python -m pip check

python -c "import torch; print(torch.__version__, torch.version.cuda); print(torch.cuda.is_available(), torch.cuda.get_device_name(0))"

python -c "import sentence_transformers, transformers, datasets, sklearn, pandas, pyarrow, mlflow, fastapi, sqlalchemy, onnx, onnxruntime, alembic, cryptography; print('python dependencies: OK')"

python -c "from sentence_transformers import CrossEncoder; print('CrossEncoder import: OK')"
```

Docker 启动后执行：

```powershell
docker version
docker compose version
docker run --rm hello-world
docker compose config --quiet
docker compose --profile observability config --quiet
```

当前状态快照见 `environment_report.json` 和 `environment_runtime_check.json`。以下可复现
环境文件均已生成：

- `environment.yml`；
- `requirements-lock.txt`；
- `environment_report.json`；
- GPU 与 CPU smoke 输出摘要。

这些验证已全部通过；v2 只额外安装了缺失依赖，未重装或升级现有 Torch/CUDA。最终环境和
安装边界以 `environment.yml`、`requirements-lock.txt`、`requirements-service.txt` 为准。
