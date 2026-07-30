# FeedGuard v1 TASK_PLAN

> 状态：v1 Completed（2026-07-31）
>
> 目标工期：核心任务约 59–72 人时，预留约 20% 数据/依赖缓冲后为 71–86 人时；单人约 9–12 个专注工作日
>
> v1 定位：一个可训练、可评测、可部署、可审计、可回滚的电商商品 Feed 质量服务，而不是一个“大而全”的 Agent Demo

## 0. 本轮修改意见取舍

| 修改意见 | 决定 | 落地方式 |
|---|---|---|
| 增加 Cross-Encoder 微调 | 接受 | 增加有固定样本、epoch、显存和时间预算的 E3；不强制上线 |
| 必须手写 PyTorch 训练循环 | 不接受 | 使用 Sentence Transformers `CrossEncoderTrainer`，显式配置 loss、采样、梯度累积、checkpoint 和评测，减少自定义训练循环错误 |
| 冻结 Blocking 算法 | 接受 | B0 固定为 char 3–5 gram TF-IDF exact cosine top-20；所有 matcher 使用同一候选集 |
| 增加 MiniLM 语义 Blocking | 部分接受 | B1 仅作为有时间上限的对照实验，不作为 v1 完成条件 |
| 1%/5%/10% 先验敏感性分析 | 接受 | 同一 validation 候选池重采样/重加权，输出带 `calibration_profile` |
| 明确 `tau_low` | 接受更保守方案 | 取消“无重复”结论和 `tau_low`；低于复核阈值统一表述为 `insufficient_duplicate_evidence` |
| Apply 后重新验证 | 接受 | 增加 VERIFIED/VERIFICATION_FAILED 状态、finding resolution 和失败补偿回滚 |
| SQLite 单实例硬化 | 接受 | 单 worker、WAL、busy_timeout、短事务、并发 apply 测试、禁止网络文件系统 |
| 启动时校验完整 artifact bundle | 接受 | checksum、signature、schema、版本和 calibration profile 任一不兼容即 rules-only |
| Audit hash chain | 暂不接受 | v1 用触发器禁止 UPDATE/DELETE，并准确称为 application-enforced append-only；hash chain 放 v1.1 |
| Bootstrap 置信区间 | 接受 | 固定 seed、group/paired bootstrap；只覆盖核心指标 |
| 固定人工复核预算 | 接受 | 每 100 query 分别评测 budget=10 和 budget=20 |
| 调整工期 | 接受 | 改为 59–72 核心人时，含 20% 缓冲为 71–86 人时 |

## 1. v1 的范围决策

### 1.1 一句话定义

**FeedGuard v1 接收小批量英文商品 Feed，将其与一个只读、版本化商品目录比较，使用经过校准的商品匹配模型发现疑似重复商品，同时用确定性规则诊断关键字段问题，并通过审批、幂等、审计和回滚机制安全地应用有限修复。**

范围预算固定为：**同一版本只部署 1 个 matcher、1 个 API 服务、1 个 SQLite、1 个只读 Catalog Snapshot、1 套公开数据、1 个可写字段（brand）、单批最多 100 条、0 个真实外部写入。** E0–E3 可以产生多个实验 artifact，但 production manifest 只能引用一个 matcher。任何需要第二个在线模型、第二个服务或第二套存储的需求默认进入 v2。

### 1.2 为什么 v1 选择“商品匹配”作为唯一核心 ML 任务

原构想同时包含 Next-Action Router、类目预测、属性抽取、商品匹配、Agent 编排和完整 MLOps，实际相当于多个项目。

v1 只保留商品匹配模型，原因是：

- 有公开、真实的 WDC Products 基准；它提供 seen/unseen 测试维度，并在 pair-wise 数据中标记 hard negatives；
- 模型能力可以通过候选召回、pair matching、概率校准和拒绝区间被清楚验证；
- 规则诊断、审批与回滚可以围绕同一批商品形成完整业务闭环；
- 避免把程序生成的“下一动作标签”当成最核心的模型证据；
- 训练、服务和部署可以在单机 CPU、SQLite 和一个 Docker 容器内完成。

自然语言入口、Next-Action Router 和真实 Google Merchant API 都放到 v2。

### 1.3 v1 只支持的能力

| 能力 | v1 行为 | 是否允许写入 |
|---|---|---|
| 疑似重复商品 | Blocking 召回 + 校准后的 pair matcher，输出证据和复核优先级 | 禁止自动合并、删除 |
| 缺失 `brand` | 仅当可信内部主数据存在唯一 `canonical_brand` 时生成 patch proposal；只有 manufacturer 时仅诊断 | 必须审批后写入 |
| 无效 `gtin` | 字符、长度、校验位检查；不生成、不猜测 GTIN | 禁止写入 |
| 无效 `price` / `availability` | 只做格式、币种和枚举检查 | 禁止写入 |
| 未知字段或不支持的问题 | 标记为 `unsupported` 并升级人工 | 禁止写入 |

### 1.4 明确不做

- 不接真实 Merchant Center 账号，不产生真实外部副作用；
- 不做商品自动合并、批量删除或账户级操作；
- 不训练 Router、类目模型、属性生成模型或 LLM Agent；
- 不做落地页爬取，因此不声称能检测真实页面价格/库存不一致；
- 不做多渠道、多语言或全品类规则系统；
- 不引入 Kafka、Celery、Airflow、Kubernetes、独立向量数据库；
- 不做复杂前端；Swagger/OpenAPI 即为 v1 操作界面；
- 不虚构线上流量、在线学习、生产 canary 或统计漂移结论；
- 不比较同一批次内部商品，不在线更新 Catalog/索引；这些都进入 v1.1；
- 不把 Linux 容器 smoke test 描述成公网生产部署；远程云部署进入 v1.1。

## 2. 完成后的能力证据

| 能力维度 | v1 必须留下的可检查证据 |
|---|---|
| 模型能力 | 真实 WDC 标签；固定 Blocking；传统 ML、冻结表示与 Cross-Encoder 微调；hard negative/unseen 测试；校准与选择性输出 |
| 实验能力 | 至少 4 个可比实验；固定切分；消融；训练曲线；Bootstrap CI；MLflow 记录；评测报告；失败实验也保留 |
| 系统能力 | Scan → Finding → Proposal → Approval → Apply → Verify / Rollback 的显式状态机与持久化 |
| 部署能力 | CPU Docker 镜像；持久卷；健康检查；CI 构建和 smoke test；在一个 Linux 容器环境实际部署 |
| 可靠性意识 | fail-closed、RBAC、Evidence Gate、幂等、乐观锁、事务、审计、故障注入、模型/数据版本追踪 |

## 3. 最小系统架构

```text
Merchant-style ProductInput batch (<= 100)
                    |
                    v
        Schema + deterministic validators
                    |
                    v
        Candidate blocking / top-k retrieval  <--- read-only Catalog Snapshot
                    |
                    v
        Calibrated pair match score
                    |
                    v
      Findings + deterministic policy gate
                    |
          +---------+----------+
          |                    |
          v                    v
 duplicate review       brand patch proposal
 (never auto-merge)             |
                               v
                    approve -> apply -> verify
                                          |
                                  failure v
                                       rollback
                               |
                               v
            SQLite + application-enforced append-only audit events
```

### 3.1 运行时组件

- `FastAPI + Pydantic`：HTTP API 与输入输出契约；
- `scikit-learn`：Blocking、传统模型、Platt 校准和指标；
- `PyTorch + Sentence Transformers`：冻结 Embedding 与受限 Cross-Encoder 微调，固定模型 revision；
- `SQLite + SQLAlchemy`：单实例持久化；
- `MLflow`：本地实验追踪和模型产物登记；
- `prometheus-client` + JSON logs：基础指标和结构化日志；
- `Docker`：CPU 单容器运行，数据库文件位于持久卷；
- `pytest`：单元、集成和安全不变量测试。

MLflow 只出现在训练/评测环境中，不在服务镜像内启动 MLflow Server。

### 3.2 数据实体

- `ProductInput`：运营提交、可变更的原始 Feed 记录；
- `MasterRecord`：按 `source_product_id` 精确读取的可信内部主数据证据；不通过模糊匹配推断；
- `Scan`：一次最多 100 条商品的同步扫描；
- `Finding`：重复、字段错误、未知问题等诊断结果；
- `PatchProposal`：只允许修改白名单字段的结构化提案；
- `Approval`：操作者、角色、时间和决定；
- `PatchExecution`：apply/rollback 记录及幂等键；
- `AuditEvent`：由应用与数据库 trigger 强制只追加的事件，包含 before/after、证据和版本。

这种“可写 ProductInput + 只读扫描结果”的语义参考 Merchant API，但 v1 只实现本地 adapter。

### 3.3 Blocking、Catalog 与索引契约

- Catalog 是随模型发布的只读 snapshot，最多 5,000 条商品；
- B0 是唯一正式 Blocking：规范化 `title + brand + model tokens`，使用 character 3–5 gram TF-IDF、L2 normalization 和 exact cosine top-20；
- Catalog 只有 5,000 条，无需 ANN 或向量数据库；Catalog 稀疏矩阵离线构建，每次 scan 只向量化 query；
- B1 可选：冻结 MiniLM，预计算 Catalog Embedding，exact cosine top-20；只比较 Recall@K、延迟和候选质量；
- 所有 E1/E2/E3 matcher 必须使用冻结后的同一版 B0 top-20 候选集；B1 不得混入 matcher 主对比；
- Blocking 失败和 matcher 失败分别归因并分别报告；
- Blocking artifact 包含 catalog version、normalization config、vocabulary、IDF、Catalog matrix、feature schema、preprocessor version 和 checksum；
- 一次 scan 只比较“输入 batch vs Catalog”，不比较 batch 内部商品；
- 输入中的 `offer_id` 与 Catalog ID 相同则排除 self-match；
- 候选 pair 以 `(query_id, catalog_id)` 去重；
- ProductInput 和 brand patch 只写 SQLite，不修改 Catalog 或索引；
- brand proposal 只允许使用 `source_product_id -> MasterRecord.canonical_brand` 的精确证据；模糊 duplicate match 不能作为补 brand 依据；
- 新 Catalog 必须重新构建 artifact 和镜像，不支持运行时热更新；
- WDC loader 与运行时 ProductInput schema 使用独立 adapter，不能直接复用数据类。

### 3.4 Artifact bundle 启动契约

生产镜像中的 bundle 必须同时包含并相互引用：

- Blocking config、vocabulary、IDF、Catalog matrix/embeddings；
- matcher、calibrator、profile-specific thresholds；
- MLflow model signature 和 input example；
- feature schema、runtime input schema、ruleset version；
- Python 与关键依赖版本；
- 每个文件的 SHA-256 和 bundle manifest checksum。

服务启动时完整验证 checksum、schema、版本和组件兼容性。任一项不匹配时禁止加载 matcher，进入 `DEGRADED_RULES_ONLY`，并在 readiness body 与 metrics 中报告 `artifact_incompatible`；不得尝试“尽量加载”。

## 4. 数据与模型协议

### 4.1 数据源

主数据使用 WDC Products 官方 benchmark：

- Pair-wise 80% corner-case 数据：用于训练和评测 pair matcher；
- Multi-class 80% corner-case 数据：用于重建商品实体和评测 Blocking Recall@K；
- 官方 additional validation multi-class 数据：先运行与服务相同的 Blocking，再构造 calibration/threshold 候选对；
- 固定使用 medium development split；
- 主测试集使用 100% unseen products，另报告 seen test 作为诊断；
- 原始压缩包不提交 Git，只提交下载脚本、来源、许可核查结果、文件哈希和派生 manifest。

Demo 只展示消费电子商品；正式 benchmark 保留跨品类数据，避免因过度筛选导致样本过少和结论失真。

### 4.2 数据切分与防泄漏

- 不重新随机打散官方 train/validation/test；
- 同一 offer 不得跨 split；
- 原始 pair-wise validation 只用于特征、超参数和模型选择；
- additional multi-class validation 先按固定参考流量比例构造有匹配/无匹配 query，再运行 Blocking；产出的候选对按 cluster/offer 连通分量拆成 calibration 与 threshold 两部分；
- 任何派生特征、词表、标准化器和阈值只能在 train/validation 上拟合；
- 不得根据 test 结果重新选择模型、特征或阈值；工程修复后的重复执行必须保留原因；
- 规则异常 fixture 与真实匹配标签分开报告，不能把合成异常描述成真实标注；
- CI 使用不含完整 benchmark 的小型合成 fixture。

Blocking 的 Catalog/query 实验是“从 WDC Products 构造的自定义小规模召回实验”，不是官方 WDC Block benchmark：

- 对一部分 cluster 保留一个 catalog anchor，其余 offer 作为“Catalog 中有匹配”的 query；
- 对另一部分 cluster 不放入 anchor，所有 offer 作为“Catalog 中无匹配”的 query；
- 基础参考流量固定为 10% 有匹配 query、90% 无匹配 query，并在 manifest 中记录采样 seed；
- 另以重采样或重要性加权构造 1%、5%、10% 三个 calibration profile，不重新训练 matcher；
- Recall@K 只在确有 catalog match 的 query 上计算；
- 全部 query 同时报告 false alerts / 100 queries、复核队列大小和 queue precision。

### 4.3 模型实验矩阵

| 实验 | 目的 |
|---|---|
| E0：规范化标题 + token/Jaccard/fuzzy 阈值 | 可解释的非学习基线 |
| E1：字符/词 TF-IDF 相似度 + Logistic Regression | 轻量监督基线 |
| E2：冻结 MiniLM Embedding + 结构化相似特征 + Logistic Regression | 候选主模型 |
| E3：MiniLM Cross-Encoder 监督微调 | 证明受限深度模型微调能力，并评估效果/成本 |
| E4：去除 brand、price、model-token 或 hard-negative 采样的消融 | 判断性能来自哪里 |
| E5：未校准分数与 Platt calibration 对比 | 获得参考候选分布下可用于阈值选择的分数 |

结构化相似特征限定为：

- 标题与描述的向量余弦相似度；
- 字符 n-gram 与 token overlap；
- brand exact/unknown/conflict；
- model-like token overlap；
- price 相对差与 currency 是否一致；
- 字段缺失模式。

E3 使用 `cross-encoder/ms-marco-MiniLM-L6-v2` 或同量级、约 20M–50M 参数的固定 revision，预算不可突破：

- 只使用官方 medium development split；
- 最多 20,000 个训练 pair、2 个 epoch、`max_length=256`；
- 4GB VRAM 上优先 `micro_batch=4`、FP16、gradient accumulation 得到 effective batch 32；OOM 时只降低 micro batch，不扩大硬件；
- 使用 `BinaryCrossEntropyLoss`，显式记录正负样本和 hard-negative 采样比例；
- 每个 epoch 在 validation 评测并保存 best PR-AUC checkpoint；
- 记录 loss/eval 曲线、随机 seed、训练时间、峰值显存、checkpoint checksum；
- E3 总执行时间上限 8 小时，最多 3 次正式 run；
- E3 不因模型类型更复杂而自动晋级；若增益不足、CPU 延迟超预算或产物过大，部署仍选 E1/E2。

### 4.4 决策区间

模型输出 `calibrated_match_score`。它只在固定 Blocking 和指定 profile 下经过校准，不能解释为任意流量中的绝对概率。每个响应必须包含：

- `score`；
- `calibration_profile`，例如 `match_prevalence_10pct_v1`；
- `blocking_version`、`matcher_version`、`threshold_version`；
- `decision`。

示例：

```json
{
  "score": 0.93,
  "calibration_profile": "match_prevalence_10pct_v1",
  "blocking_version": "b0-tfidf-char3-5-v1",
  "matcher_version": "e2-minilm-lr-v1",
  "threshold_version": "review-threshold-v1",
  "decision": "review_candidate"
}
```

只保留一个业务阈值 `tau_review(profile)`：

- `score >= tau_review`：输出 `review_candidate`，进入人工复核；
- `score < tau_review`：输出 `insufficient_duplicate_evidence`，仅表示证据未达到复核阈值，绝不表述为“不是重复商品”；
- 模型不可用、输入缺失严重或特征异常：`model_unavailable_or_unsupported`，fail-closed。

无论分数多高，v1 都不自动合并或删除商品。

### 4.5 指标

模型指标：

- Blocking Recall@5 / @20；
- Pair PR-AUC、match-class Precision / Recall / F1；
- hard-negative false-positive rate，以及“全部 positive + hard negatives”挑战子集 F1；
- seen 与 100% unseen product 的独立结果；
- Brier Score、ECE、reliability diagram；
- Precision-Coverage / Risk-Coverage 曲线；
- 1%/5%/10% profile 下的 queue precision、false alerts / 100 queries、queue size、Brier 和固定预算召回；
- review budget=10/20 pairs per 100 queries 下的 Precision@Budget、Recall@Budget、找到的真实重复数；
- PR-AUC、queue precision、false alerts / 100 queries 的 95% group bootstrap CI，以及 E1/E2/E3 paired bootstrap 差异；
- 模型大小、冷启动时间、单批推理耗时。

系统与业务指标：

- 每批候选对数量和候选压缩率；
- 每 100 条商品的复核队列大小；
- false alerts / 100 queries 与 queue precision；
- scan p50/p95 延迟和错误率；
- patch proposal、审批、应用、回滚计数；
- policy deny、unsupported、model fallback 计数；
- 重复写入和部分写入次数。

### 4.6 模型晋级规则

以下为发布门禁，不强迫实验得到“漂亮结果”：

1. 所有候选模型必须在相同官方 split 上比较；
2. 选择校准器、profile 和阈值只使用互相独立的 validation/calibration/threshold slices；
3. Blocking Recall@20 在“Catalog 中有匹配”的 threshold slice 上须达到 0.90；
4. matcher 至少须在 threshold slice 上达到 queue precision 0.90 且覆盖不少于 10% 的真实匹配 query，才允许标记为 `review_candidate`；
5. 候选模型须在 PR-AUC 或固定复核预算下的 Precision 上，相对 E1 有实质改善；
6. 校准后的 Brier/ECE 不得劣于未校准版本，并必须声明对应的 prevalence profile；
7. 性能验收固定为：5,000 条 Catalog、batch=100、并发=1、预热 3 次后测量 30 次，参考硬件为本项目开发机 CPU，scan p95 不超过 5 秒；
8. 模型产物必须包含代码版本、数据哈希、Blocking bundle、MLflow signature、feature schema、preprocessor/model/calibrator revision、Catalog checksum、calibration profiles、阈值和指标；
9. 如果 E2 没有形成稳定收益，可回退到 E1；如果 E1 也未达到最低效用门槛，artifact 标记为 `experimental`，运行时进入 rules-only，不能发布重复复核结论。

安全不变量与模型分数无关，任何模型都不能绕过 policy gate。

## 5. 安全策略

### 5.1 字段风险矩阵

| 操作 | 风险 | v1 策略 |
|---|---:|---|
| 从可信内部主数据的唯一 `canonical_brand` 补 `brand` | 低 | 自动生成 proposal；operator 审批后才可 apply |
| 只有 manufacturer，没有 canonical brand/mapping | 中 | 只诊断并请求人工提供 brand |
| 修改或生成 GTIN | 高 | 永久禁止 |
| 修改 price / availability | 高 | 永久禁止 |
| 合并、删除重复商品 | 高 | 永久禁止，只输出复核 finding |
| 未知字段、未知 issue | 未知 | fail-closed，升级人工 |

### 5.2 必须实现的防护

- API 默认 `dry-run`；
- Patch 字段白名单，额外字段直接拒绝；
- `operator`、`admin` 两种最小角色；使用环境变量配置的开发 API key，不实现 OAuth；
- Evidence Gate：proposal 必须保存证据来源、原值、新值和规则版本；
- 状态机只允许 `PROPOSED -> APPROVED -> APPLIED -> VERIFIED`，或 `APPLIED -> VERIFICATION_FAILED -> ROLLED_BACK`；
- apply 使用 `Idempotency-Key`；
- 商品 revision 乐观锁，过期 proposal 不得覆盖新数据；
- apply 与 audit event 在同一事务内提交；
- apply 提交后重新读取最新 ProductInput，以同一版本 brand validator 复检；通过后关闭原 finding 并记录 `resolved_by_patch_id`；
- verification 失败时不得返回“修复成功”，若 revision 未发生新变化则执行补偿回滚；
- rollback 只有在当前 revision 等于该次 apply 产生的 after-revision 时才允许恢复 before snapshot，否则返回 conflict；
- 读操作可有限重试；写操作不做无幂等保障的自动重试；
- 模型加载失败时服务进入 `DEGRADED_RULES_ONLY`：规则诊断继续，readiness 返回 200 但 body/指标明确 `model_available=false`，不生成模型型 finding；
- 未知顶层 JSON 字段由 Pydantic 以 422 拒绝；`additional_attributes` 中未支持的业务字段生成 `unsupported_attribute` finding；
- GTIN、currency、availability validator 必须声明所依据的规范 snapshot 和明确支持的子集；
- AuditEvent 表用 SQLite trigger 禁止 UPDATE/DELETE，并以测试直接验证；README 只能称其为 `application-enforced append-only audit log`；
- 日志不得记录 API key 或完整敏感 header。

### 5.3 SQLite 单实例运行契约

- Uvicorn 固定 `workers=1`，不得通过环境变量静默增加 worker；
- SQLite 开启 WAL，连接设置 `busy_timeout`，写操作保持短事务；
- 数据库文件只允许本地磁盘或 Docker local volume，禁止 SMB/NFS/其他网络文件系统；
- 至少覆盖两个并发 apply、读写并发和 checkpoint 期间的集成测试；
- `SQLITE_BUSY` 只能在幂等键保护下有限重试；不得无条件重放写事务；
- README 将“单实例”标为运行时不变量，而不只是架构说明。

### 5.4 Post-apply 验证指标

- Proposal acceptance rate；
- Apply transaction success rate；
- Post-apply verification pass rate；
- Finding resolution rate；
- Verification-triggered rollback rate；
- Revision conflict rate。

## 6. API v1

- `POST /v1/scans`：同步扫描，单批最多 100 条；
- `GET /v1/scans/{scan_id}`：读取 findings、证据和模型版本；
- `POST /v1/patches/{patch_id}/approve`：operator/admin 审批；
- `POST /v1/patches/{patch_id}/apply`：带幂等键执行；
- `POST /v1/patches/{patch_id}/rollback`：admin 回滚；
- `GET /v1/model`：当前模型、数据、阈值和规则版本；
- `GET /health/live`；
- `GET /health/ready`；
- `GET /metrics`。

## 7. 分阶段任务

### M0：范围、契约与工程基线（4–5h）

- [x] 初始化 Git、Python 3.11 项目、`pyproject.toml` 和锁文件。
- [x] 建立 `src/`、`tests/`、`configs/`、`scripts/`、`docs/`、`data/` 目录。
- [x] 固化本文档中的 scope、non-goals、字段风险矩阵和状态机。
- [x] 定义 Pydantic schema、错误码和 API 示例。
- [x] 添加 Ruff、mypy、pytest 基线。
- [x] 按 `ENVIRONMENT.md` 完成 Windows/GPU/Docker/网络/磁盘 smoke check，生成 `environment_report.json`。
- [x] 复用现有 `pytorch_env` 的 GPU PyTorch，只补缺失包；记录安装前后版本并提交 `environment.yml` 与精确 `requirements-lock.txt`，不得无故重装 Torch/CUDA。
- [x] 写 ADR-001：为什么 v1 选择商品匹配而不是 Agent Router。

完成标准：

- 新环境能安装依赖并运行空测试；
- OpenAPI schema 能生成；
- CPU、CUDA 和 Linux container 三类 smoke check 均有明确结果；GPU 不可用时记录 CPU fallback，而不是静默继续；
- 风险字段与允许状态迁移有机器可读配置；
- 不存在“实现时再决定”的核心范围问题。

### M1：可复现数据流水线（8–10h）

- [x] 编写 WDC 80% pair-wise/multi-class/additional-multi-validation 下载脚本，固定 URL、文件名和 SHA-256。
- [x] 核查数据许可与再分发限制，补充 `DATA_CARD.md`。
- [x] 将官方 medium split 物化为 Parquet，并生成 `data/manifest.json`。
- [x] 从 multi-class 数据按固定 10%/90% 参考流量构造有匹配/无匹配 query 和只读 Catalog Snapshot。
- [x] 在 additional validation 上运行实际 Blocking，并按 offer/cluster 连通分量构造 calibration 与 threshold split。
- [x] 固定 B0 normalization、char 3–5 gram TF-IDF、exact cosine top-20，并持久化 vocabulary/IDF/Catalog matrix。
- [x] 生成 1%/5%/10% calibration profile 的可复现采样或权重 manifest。
- [x] 按官方文件语义保留评测字段：pair-wise 的 `is_hard_negative`，multi-class 的 `unseen`，以及两者的 `cluster_id`。
- [x] 创建约 20 条消费电子 demo 输入、可信 master fixture 和规则异常 fixture。
- [x] 添加泄漏测试、schema 测试、数据哈希测试和 deterministic seed 测试。

完成标准：

- `download -> prepare -> validate` 可单命令复现；
- 官方 split 未被破坏；
- 同一 offer 不跨 split；
- Catalog、索引、feature schema 和 preprocessor 均有版本与 checksum；
- 数据许可未确认时，不提交派生样本或对外发布 artifact；
- 完整数据不进入 Git，CI fixture 可独立运行。

停止条件：

- 数据下载、许可或官方 split 语义在一个完整工作日内仍无法稳定复现时，先交付 data spike 报告并降级数据方案；禁止一边猜字段一边继续后端。

### M2：Blocking、匹配、微调、校准与实验追踪（18–22h）

- [x] 实现 B0 评测；B1 为可选项，v1 未执行。
- [x] 冻结 B0 candidate IDs；所有 E1/E2/E3 主实验读取同一候选文件。
- [x] 实现 E0 规则与字符串相似度基线。
- [x] 实现 E1 TF-IDF + Logistic Regression。
- [x] 实现 E2 MiniLM + 结构化特征候选模型。
- [x] 实现 E3 Cross-EncoderTrainer、BinaryCrossEntropyLoss、采样配置、FP16、梯度累积和 best-checkpoint 保存。
- [x] 按固定预算完成 E3，记录训练曲线、峰值显存、训练时间、seed 和 checkpoint checksum。
- [x] 执行至少一个关键消融实验。
- [x] 在 Blocking 产生的独立 calibration 候选对上执行 Platt calibration。
- [x] 为 1%/5%/10% profile 冻结 `tau_review`，输出中携带 profile/version。
- [x] 分别评测 hard-negative FPR、挑战子集 F1、seen 和 unseen 数据。
- [x] 报告 Recall@K、false alerts / 100 queries、队列大小、queue precision 与 budget=10/20 指标。
- [x] 运行固定 seed 的 group/paired bootstrap，生成核心指标和模型差异的 95% CI。
- [x] 对 false positive、false negative、hard negative 和 unseen case 做分层错误分析。
- [x] 将参数、数据哈希、环境、指标、图表和 artifact 记录到 MLflow。
- [x] 生成 `EVALUATION_REPORT.md`、模型卡和 production manifest。

完成标准：

- E0/E1/E2/E3 至少 4 个实验可由命令复现，E3 即使失败也保留失败原因和资源记录；
- 不根据 test 结果调整模型、特征或阈值；
- 最终模型选择同时考虑性能、校准、延迟和产物大小；
- 未达最低效用门槛的模型只能标记 `experimental`，服务以 rules-only 模式发布。

### M3：诊断、安全修复与验证闭环（11–13h）

- [x] 分别实现 WDC adapter、Merchant-style runtime adapter 和商品 revision。
- [x] 实现按 `source_product_id` 精确读取的 MasterRecord evidence adapter。
- [x] 实现字段 validator：brand、GTIN、price、availability、unknown。
- [x] 实现只读 Catalog/索引加载、self-match 排除、pair 去重与 Blocking + matcher scan pipeline。
- [x] 实现 Finding、PatchProposal、Approval、PatchExecution、AuditEvent 持久化。
- [x] 实现 Patch 状态机、字段白名单和 Evidence Gate。
- [x] 实现 operator/admin 静态 API key 权限检查。
- [x] 实现幂等 apply、乐观锁和事务性 audit。
- [x] 实现 apply 后 brand validator 复检、finding resolution 与 verification evidence。
- [x] 实现 verification failure 的补偿回滚，以及带 after-revision 冲突检查的手动 rollback。
- [x] 准备 12 个 golden E2E 场景。

完成标准：

- 一批 demo 商品能完整走通 scan、复核、brand proposal、approve、apply、verify，以及失败补偿 rollback；
- 重复商品只生成 finding，不产生 merge/delete patch；
- 任何应用或回滚都能追溯到操作者、证据、模型、规则和数据版本。

### M4：服务化、SQLite 契约与可观测性（6–7h）

- [x] 实现 API v1、统一错误结构和 request/trace ID。
- [x] 实现 JSON structured logging 与敏感字段过滤。
- [x] 暴露延迟、错误、模型分数分布、policy deny、patch 状态等指标。
- [x] 实现 liveness、readiness 和 model-info。
- [x] 模型与 Blocking 索引在启动时加载；模型失败时进入 `DEGRADED_RULES_ONLY`。
- [x] 强制单 Uvicorn worker、SQLite WAL、busy_timeout、本地卷和短事务。
- [x] 添加 API contract、集成、两个并发 apply、读写并发和 `SQLITE_BUSY` smoke tests。

完成标准：

- 5,000 Catalog、batch=100、并发=1、预热 3 次后运行 30 次，本地 CPU scan p95 不超过 5 秒；
- API 返回中包含所用模型、阈值、规则和数据版本；
- metrics 包含 post-apply verification、finding resolution、rollback 和 SQLite lock/conflict；
- 服务故障不会留下无审计的部分写入。

### M5：可靠性与不可变发布门禁（7–9h）

- [x] 将安全不变量写成独立测试套件。
- [x] 注入模型加载失败、超时、重复请求、过期 revision、SQLite 事务失败。
- [x] 验证所有故障路径 fail-closed。
- [x] 为 AuditEvent 建立禁止 UPDATE/DELETE 的 trigger，并用直接非法 SQL 测试验证。
- [x] 实现 promote：构建前生成只读 production manifest，将模型、Catalog、索引和 manifest 烘焙进镜像。
- [x] 写入 MLflow signature/input example，并在启动时校验 bundle checksum、schema、关键依赖和组件兼容性。
- [x] 注入 model/catalog/index/calibrator/threshold 不兼容，验证 `artifact_incompatible -> DEGRADED_RULES_ONLY`。
- [x] 实现 rollback：不做运行时热切换，回退到上一不可变镜像 tag。
- [x] CI 直接使用已限制为 8 条 Catalog 的小型不可变 production bundle，避免维护一份易漂移的重复二进制 fixture，并验证 checksum。
- [x] 添加 CI：lint、typecheck、unit、integration、safety、Docker build、container smoke。

完成标准：

- 安全测试中自动 merge/delete/GTIN/price/availability 写入次数为 0；
- 相同幂等键不会重复修改；
- 模型不可用时不会触发模型型写操作；
- `DEGRADED_RULES_ONLY` 响应和指标可识别；
- AuditEvent 的 UPDATE/DELETE 会被数据库 trigger 拒绝；
- 可以部署上一镜像 tag 并通过 smoke test。

### M6：Linux 容器部署与项目交付（5–6h）

- [x] 构建非 root、CPU-only Docker 镜像，锁定基础镜像和依赖。
- [x] 将 SQLite 放到 `/data` 持久卷，模型产物按 checksum 固定。
- [x] 提供 Docker Compose 开发/单机部署配置。
- [x] 在 Docker Desktop 的 Linux container backend 完成部署 smoke，验证持久卷、重启和上一镜像回滚。
- [x] 编写 README：问题、架构、快速开始、实验结论、限制、演示步骤。
- [x] 编写 5 分钟可复现 demo。
- [x] 输出最终模型卡、数据卡、评测报告和 release checklist。

完成标准：

- 从干净环境按 README 可启动服务并运行 E2E demo；
- 容器重启后审计和 patch 状态仍存在；
- 部署环境能访问 health、ready、model-info 和 metrics；
- 文档明确该验收是单机 Linux 容器部署，不是公网生产环境；
- 文档明确区分真实标签、合成 fixture、本地模拟渠道和未来能力。

## 8. 项目级 Definition of Done

只有同时满足以下条件，FeedGuard v1 才算完成：

- [x] `data -> train -> calibrate -> evaluate -> promote -> serve` 全链可复现；
- [x] E0/E1/E2/E3 至少 4 个模型实验和 1 个消融实验有可查询记录；
- [x] hard-negative FPR、挑战子集、seen、unseen 与自定义 Blocking 结果分别报告；
- [x] 1%/5%/10% calibration profile、budget=10/20 和核心指标 95% CI 分别报告；
- [x] 不根据 test 结果调整模型、特征或阈值；
- [x] 每个 production artifact 均有数据哈希、代码版本、Blocking bundle、MLflow signature、feature/preprocessor schema、Catalog checksum、profile、阈值和指标；
- [x] 12 个 golden E2E 场景全部通过；
- [x] 未审批 patch、危险字段写入和重复写入均为 0；
- [x] 模型故障、低置信度和未知输入均 fail-closed；
- [x] 任一已应用 brand patch 都完成 post-apply verification；失败时不声称成功且可补偿回滚；
- [x] SQLite 单 worker/WAL/busy_timeout/本地卷契约与并发 apply 测试通过；
- [x] AuditEvent UPDATE/DELETE 会被数据库 trigger 拒绝；
- [x] 任一 artifact bundle 不兼容都会进入可观测的 `DEGRADED_RULES_ONLY`；
- [x] Docker build、health/readiness、smoke 和持久化重启测试通过；
- [x] 实际完成一次不可变镜像 promote 和上一镜像 rollback；
- [x] README 不使用“production-ready”“自动合并”等超出证据的表述。

## 9. 建议仓库结构

```text
FeedGuard/
├─ pyproject.toml
├─ environment.yml
├─ requirements-lock.txt
├─ TASK_PLAN.md
├─ ENVIRONMENT.md
├─ README.md
├─ configs/
│  ├─ model.yaml
│  ├─ policy.yaml
│  └─ ruleset.yaml
├─ data/
│  ├─ README.md
│  ├─ manifest.json
│  └─ fixtures/
├─ docs/
│  ├─ DATA_CARD.md
│  ├─ MODEL_CARD.md
│  ├─ EVALUATION_REPORT.md
│  └─ adr/
├─ scripts/
│  ├─ download_data.py
│  ├─ prepare_data.py
│  ├─ check_env.py
│  ├─ train.py
│  ├─ train_cross_encoder.py
│  ├─ evaluate.py
│  ├─ bootstrap_ci.py
│  └─ promote.py
├─ src/feedguard/
│  ├─ api/
│  ├─ domain/
│  ├─ matching/
│  ├─ validators/
│  ├─ policy/
│  ├─ persistence/
│  └─ observability/
├─ tests/
│  ├─ unit/
│  ├─ integration/
│  ├─ safety/
│  └─ e2e/
├─ Dockerfile
├─ compose.yaml
└─ .github/workflows/ci.yml
```

## 10. 最终演示脚本

输入一批约 20 条消费电子商品，其中包含：

- 同型号不同写法的耳机、SSD 和键盘；
- 两组 hard negative：型号只差一个字符或容量不同；
- 缺失 brand 但内部 master 有唯一 canonical_brand 的商品；
- 只有 manufacturer、没有 canonical brand 的反例；
- 无效 GTIN；
- 非法 price / availability；
- 一个未知字段；
- 一个重复提交的 apply 请求。

演示顺序：

1. 提交 scan，展示 B0 top-20、候选压缩率、模型分数、`calibration_profile`、阈值和证据；
2. 展示 `review_candidate` 与 `insufficient_duplicate_evidence`，确认后者没有被描述成“非重复”且系统没有自动合并；
3. 查看字段 findings；
4. 对唯一允许的 brand proposal 执行 approve/apply，展示 post-apply verification 与 finding resolution；
5. 重复同一幂等请求，确认没有二次写入；
6. 注入 verification failure，展示不返回成功并执行补偿 rollback；
7. 尝试 UPDATE/DELETE AuditEvent，展示数据库 trigger 拒绝；
8. 使用不兼容 artifact bundle 启动，展示 `artifact_incompatible`、`DEGRADED_RULES_ONLY` 与 fail-closed；
9. 回退到上一镜像 tag，展示 E0–E3 MLflow 实验、训练曲线、模型版本、容器 health/metrics。

## 11. 风险与止损

| 风险 | 止损措施 |
|---|---|
| WDC 数据字段、许可或 split 语义变化 | M1 最多投入一个完整工作日做 data spike；固定 SHA；保留小 fixture；仍不稳定则先降级数据方案 |
| pair 随机切分导致泄漏 | 使用官方 split；添加 offer/cluster 泄漏测试 |
| 随机负样本使指标虚高 | 主报告 hard-negative 和 100% unseen 结果 |
| MiniLM 增益不足或部署太重 | 达标时回退校准后的 TF-IDF；未达最低效用门槛则 rules-only |
| Cross-Encoder OOM 或训练耗时失控 | micro-batch 可降到 1；最多 2 epoch/20k pairs/3 runs/8 小时，超限即停止并保留失败记录 |
| benchmark pair 比例导致校准失真 | 只在实际 Blocking 生成的候选对上校准和选阈值 |
| 1%/5%/10% profile 被误解为真实线上分布 | 输出强制携带 profile；README 明确它们是敏感性分析而非业务流量事实 |
| 规则 fixture 被误当成真实标签 | 数据卡和报告分表呈现 |
| SQLite 被误解为多实例生产架构 | 明确 v1 为单实例参考部署，并记录扩展边界 |
| 项目重新膨胀成 Agent 平台 | Router、LLM、真实 API、类目模型、UI 一律进入 v2 backlog |

## 12. v1 之后再考虑

- v1.1：Cross-Encoder ONNX/量化推理和更大训练预算；
- v1.1：isotonic calibration、Hypothesis 属性测试与更多统计检验；
- v1.1：AuditEvent hash chain 或外部 WORM 审计存储；
- v1.1：离线 drift detector contract test 与 reference profile；
- v1.1：batch 内匹配、Catalog 在线更新与远程云部署；
- v1.1：viewer/operator/admin 三角色与更完整认证；
- v1.1：极简人工复核页面；
- v2：Contextual Next-Action Router 与自然语言运营请求；
- v2：类目预测和属性抽取；
- v2：真实 Merchant API sandbox adapter；
- v2：PostgreSQL、多实例任务队列和真实在线 drift/canary。

## 13. 规范与数据参考

- WDC Products benchmark：<https://webdatacommons.org/largescaleproductcorpus/wdc-products/>
- Merchant API Products 概览：<https://developers.google.com/merchant/api/guides/products/overview>
- Merchant API 商品与问题读取：<https://developers.google.com/merchant/api/guides/products/list-products-data-issues>
- Google Merchant 商品数据规范：<https://support.google.com/merchants/answer/7052112>

## 14. 环境依赖

完整的一次性准备、当前机器盘点、依赖分组、安装和验证命令见 `ENVIRONMENT.md`。

当前确定的环境策略：

- 开发/训练统一使用现有 Conda `pytorch_env`，不重复安装 GPU PyTorch；
- 当前 GPU 栈为 Python 3.11.14、PyTorch 2.5.1+cu121、CUDA available、RTX 3050 Ti 4GB；
- Cross-Encoder 使用现有 CUDA 栈，服务镜像仍为 CPU-only；
- 不要求本机 CUDA Toolkit、MSVC、Node.js、Java、Make、Kubernetes 或 PostgreSQL；
- Docker Desktop/Compose 已安装，但开始 M6 前必须启动 Linux engine 并通过 container smoke；
- 新增 Python 依赖只补缺失项，安装后必须执行 `pip check`、CUDA smoke 和现有 Torch 版本回归检查；
- 项目对外发布前提交精确的 `environment.yml`、`requirements-lock.txt` 和 `environment_report.json`。
