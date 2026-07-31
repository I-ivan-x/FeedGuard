# FeedGuard v2 TASK PLAN

> 状态：Proposed / Ready for implementation
>
> 基线：FeedGuard v1，Git commit `8fd3de0`
>
> 核心工期：41–54 人时；含约 15% 缓冲为 47–62 人时
>
> 硬上限：64 人时，单人约 6–8 个专注工作日；达到上限后按本文降级方案收口，不开启 v3
>
> v2 定位：FeedGuard 的最终项目版本。把 v1 的“可训练、可服务、安全修复”升级为一个可展示的、
> 人工参与的商品质量审核工作台，同时补齐反馈、漂移、模型晋级、数据库演进和可信发布闭环。

## 0. 执行摘要

### 0.1 最能增加项目价值的四项升级

1. **可部署的 champion/challenger 模型体系**
   - v1 E1 继续作为 champion；
   - 将现有 Cross-Encoder 导出为 CPU ONNX，并尝试 INT8 量化；
   - 只对少量高价值候选做 rerank，避免把 PyTorch/CUDA 放入服务镜像；
   - challenger 不通过质量、校准、延迟或镜像体积门禁时，只做 shadow/replay，v2 仍可完成。
2. **人工审核与反馈闭环**
   - 增加 ReviewTask、ReviewDecision 和可追溯 label export；
   - 支持 `duplicate`、`not_duplicate`、`unsure`，但任何 duplicate 决策仍不会自动 merge/delete；
   - 用不确定性、模型分歧和 hard-negative 特征排序审核队列。
3. **可见、可演示的审核控制台**
   - 在现有 FastAPI 中增加服务端渲染页面，不引入 Node/React；
   - 展示待审核 pair、证据、模型分数、反馈、patch 审批、漂移和发布状态；
   - 让项目价值不再只能通过 Swagger、JSON 和离线报告理解。
4. **最终版可靠性与发布闭环**
   - Alembic schema migration、SQLite backup/restore；
   - AuditEvent SHA-256 hash chain；
   - Ed25519 artifact signature；
   - 可选 Prometheus/Grafana Compose profile、SBOM 和镜像安全扫描；
   - 实际验证 v1 -> v2 migration、v2 rollback 和备份恢复。

### 0.2 v2 不做什么

v1 早期文档曾把 Router、自然语言入口和真实 Merchant API 泛称为未来方向。v2 明确不实现这些内容：

- 不做 LLM、Agent、Next-Action Router 或自然语言命令入口；
- 不接真实 Merchant Center，不产生外部账户写入；
- 不做自动 merge/delete，不开放 GTIN、price、availability 写入；
- 不做在线学习、自动重训练、自动模型晋级；
- 不做多租户、OAuth/SSO、账单、组织权限；
- 不引入 Kafka、Celery、Airflow、Kubernetes、独立向量数据库或微服务拆分；
- 不做 React/Vue 前端，不增加 Node 工具链；
- 不宣称公网生产就绪、真实线上漂移或真实业务收益。

这些功能对作品集价值的边际收益低于实现与维护成本，并会破坏 FeedGuard 已经形成的垂直主线。

## 1. v2 产品定义与范围预算

### 1.1 一句话定义

**FeedGuard v2 是一个单机部署的人机协同商品 Feed 质量审核工作台：它使用可版本化的
champion/challenger 匹配流水线生成安全的复核队列，记录人工反馈并监测输入/分数变化，同时继续以审批、
幂等、验证、审计和回滚机制只修复有精确主数据证据的缺失 brand。**

### 1.2 固定范围

| 项目 | v2 上限 |
|---|---:|
| 在线 API 服务 | 1 个 FastAPI 进程、1 worker |
| 数据库 | 1 个本地 SQLite，WAL |
| 在线 champion | 1 个 |
| challenger | 最多 1 个；可为 shadow-only |
| Catalog | 1 个只读、版本化 snapshot |
| 新正式模型实验 | 最多 3 个，含量化/消融 |
| 审核角色 | reviewer、operator、admin |
| Web UI | 1 个服务端渲染控制台 |
| 可写商品字段 | 仍只有 `brand` |
| 单批 scan | 最多 100 条 |
| 真实外部副作用 | 0 |
| 新 Python 直接依赖 | 原则上不超过 6 个 |
| 额外容器 | 可选 Prometheus + Grafana，共 2 个 |

### 1.3 v2 完结含义

v2 完成后不再安排 v3。未进入范围的想法只记录在 `docs/LIMITATIONS.md`，不建立新 backlog。
项目最终交付应能在 8–10 分钟内演示：

1. 模型、Catalog、签名和数据库 migration 状态；
2. scan 与 champion/challenger 证据；
3. reviewer 对 uncertain/disagreement pair 给出反馈；
4. feedback quality 与 drift 页面更新；
5. brand patch 的 approve/apply/verify；
6. audit chain 校验；
7. artifact 篡改后 fail-closed；
8. v2 数据卷备份、恢复和镜像回滚。

## 2. 目标架构

```text
ProductInput batch
        |
        v
schema + deterministic validators
        |
        v
B0 frozen candidate retrieval <------ versioned read-only Catalog
        |
        v
E1 champion score + calibrated profile
        |
        +------------------------------+
        |                              |
        | all candidates               | bounded top-K / uncertainty band
        v                              v
review priority                ONNX Cross-Encoder challenger
        |                              |
        +--------------+---------------+
                       v
            policy + abstention decision
                       |
          +------------+-------------+
          |                          |
          v                          v
duplicate review task       deterministic field findings
          |                          |
          v                          v
reviewer decision       safe brand proposal/approval/apply/verify
          |
          v
append-only feedback + replay export
          |
          v
drift / quality windows + MLflow comparison

SQLite + migrations + backup/restore + AuditEvent hash chain
Signed immutable bundle -> CPU-only non-root Docker image
```

### 2.1 关键设计原则

- **模型分数不能越权**：challenger 只能影响复核优先级，不能触发商品写入或 merge/delete。
- **反馈和真值分离**：WDC 原始标签、合成 fixture 和 reviewer feedback 使用不同来源字段和版本。
- **不确定性显式化**：模型分歧、低支持样本、样本不足和漂移不足都返回明确状态，不编造结论。
- **晋级是离线、显式、不可变的**：服务不从 MLflow 动态热加载模型。
- **升级必须可恢复**：schema migration 前自动备份；旧镜像回滚需要匹配的数据库快照。
- **保持单机契约**：v2 不是借机改造成分布式平台。

## 3. 模型与实验计划

### 3.1 实验矩阵

| 实验 | 内容 | 目的 | 是否可上线 |
|---|---|---|---|
| V2-E0 | 原样 replay v1 E1 champion | 建立不可变回归基线 | 是 |
| V2-E1 | E1 + FP32 ONNX Cross-Encoder top-2 rerank | 验证 cascade 质量收益 | 通过门禁后 |
| V2-E2 | E1 + INT8 ONNX Cross-Encoder top-2 rerank | 验证 CPU/体积收益 | 通过门禁后 |
| V2-A1 | 去掉 challenger 或改变 rerank band | 证明收益来自哪里 | 否，消融 |

不增加更大的 Transformer，不重新搜索大量超参数。Cross-Encoder 最多允许一次受控微调补跑；
优先复用 v1 固定 revision/checkpoint。

### 3.2 Cascade 策略

- B0 仍固定为 char 3–5 gram TF-IDF exact cosine top-20；
- E1 对所有 candidate 打分；
- challenger 只处理每个 query 的 top-2，且总 pair 数受 `batch_size * 2` 上限约束；
- 另外记录一个 uncertainty/disagreement 标记：
  - E1 分数接近 `tau_review`；
  - champion 与 challenger 排序或决策不同；
  - brand/model token 冲突；
- 初始模式为 `shadow`：记录 challenger 分数但不改变 API decision；
- 晋级后允许 `cascade` 模式；任何 challenger 异常立即回退 E1，而不是 rules-only；
- champion 本身或完整 bundle 异常时，继续使用 v1 的 `DEGRADED_RULES_ONLY`。

### 3.3 模型评测

继续报告 v1 指标，并新增：

- champion/challenger/cascade 的 paired group bootstrap 差异；
- disagreement rate、uncertainty coverage、review yield；
- ONNX 与原 PyTorch 输出最大/平均绝对误差；
- FP32 与 INT8 排序一致率；
- 冷启动时间、模型大小、RSS、单 pair 和 batch p50/p95；
- 5,000 Catalog、batch=100 的端到端 scan p50/p95；
- shadow fallback 次数和 challenger error rate；
- 按 brand-known/unknown、hard negative、seen/unseen 分层的 queue metrics。

### 3.4 模型晋级门禁

只有全部满足才可从 `shadow` 进入 production cascade：

1. 使用与 v1 相同的 frozen candidate IDs 和独立 calibration/threshold slices；
2. B0 Recall@20 不低于 0.90；
3. 10% sensitivity profile 下 queue precision 不低于 0.90；
4. matched-query recall 不低于 v1 的 0.154，或在固定 budget=10/20 上有明确 paired-bootstrap 改善；
5. unseen PR-AUC 不得比 v1 低超过 0.01；
6. ONNX 与 reference 输出误差、排序一致率通过冻结 tolerance；
7. 开发机 CPU 上端到端 scan p95 不超过 5 秒；
8. CPU 服务镜像不包含 Torch/CUDA，镜像目标不超过 400 MB；
9. artifact、signature、feature schema 和 calibration profile 全部兼容；
10. shadow/challenger 故障不会改变安全策略或留下部分结果。

**降级方案：**任一门禁失败，E1 继续作为最终 champion；ONNX challenger 作为离线 replay/shadow
能力保留。模型没有晋级不构成 v2 失败，隐藏失败或绕过门禁才构成失败。

## 4. 人工审核与反馈契约

### 4.1 新领域对象

- `ReviewTask`
  - `review_task_id`
  - `scan_id`
  - `query_offer_id`
  - `catalog_id`
  - champion/challenger score 和版本
  - `priority_reason`
  - `status = OPEN | DECIDED | SKIPPED`
  - immutable evidence snapshot
- `ReviewDecision`
  - `decision_id`
  - `review_task_id`
  - `label = DUPLICATE | NOT_DUPLICATE | UNSURE`
  - `actor`
  - `reason_code`
  - optional bounded note
  - `label_source = HUMAN_REVIEW`
  - `created_at`
- `FeedbackExport`
  - export schema/version
  - included decision IDs
  - source bundle/data/catalog versions
  - checksum
  - export timestamp
- `DriftWindow`
  - baseline/window versions
  - sample count
  - feature/score/missingness metrics
  - `status = INSUFFICIENT_DATA | OK | WARNING | CRITICAL`

### 4.2 反馈安全规则

- ReviewDecision 是追加式记录；修正使用 superseding decision，不 UPDATE 原记录；
- `UNSURE` 不进入 quality metric 的二分类分母；
- 同一 task 多次提交必须由 idempotency key 去重；
- feedback 不直接训练或替换 production model；
- feedback export 只生成离线候选数据集，必须经过新的实验与 promote 门禁；
- demo feedback、WDC label 和人工 feedback 不混为同一真值；
- duplicate decision 只关闭 ReviewTask，不创建 merge/delete patch；
- reviewer 无权批准或应用 brand patch；operator/admin 权限保持独立。

### 4.3 Review Queue 排序

采用透明、确定性的 priority score，不训练第二个“路由模型”：

1. champion/challenger disagreement；
2. 接近 review threshold；
3. hard-negative 风险信号；
4. 输入缺失或冲突；
5. 创建时间。

每次响应解释排序原因，并支持固定 budget=10/20 的队列视图。

## 5. Web 审核控制台

### 5.1 技术选择

- FastAPI + Jinja2 + 原生 CSS/少量原生 JavaScript；
- 不使用 Node、npm、React、Vue 或前端构建服务；
- 静态资产与服务镜像一起版本化；
- 图表优先使用服务端生成的 SVG/HTML，避免新增大型前端图表依赖。

预计新增依赖：

- `jinja2`
- `python-multipart`
- `itsdangerous`

M0 环境盘点确认已存在时不重复安装；版本在安装前固定。

### 5.2 页面

1. `/ui/`
   - 当前 mode、bundle、Catalog、数据库、未决任务、drift 摘要；
2. `/ui/reviews`
   - OPEN/DECIDED/UNSURE 筛选；
   - budget=10/20 队列；
3. `/ui/reviews/{id}`
   - 左右商品字段对比；
   - champion/challenger score、threshold、证据；
   - duplicate/not duplicate/unsure 操作；
4. `/ui/patches`
   - proposal、approval、apply、verification、rollback 状态；
5. `/ui/monitoring`
   - score/feature/missingness drift；
   - feedback quality 和样本量；
6. `/ui/releases`
   - champion/challenger、signature、source hash、migration 和 rollback 信息；
7. `/ui/audit`
   - hash-chain 验证结果和最近事件，不展示敏感 header。

### 5.3 UI 安全与可用性

- 使用环境 secret 签名的 HttpOnly、SameSite session cookie；
- 登录仍基于本地开发 API key，不新增 OAuth；
- 所有 mutation form 有 CSRF token；
- session 有固定过期时间；
- reviewer/operator/admin 页面与动作分权；
- 页面不使用颜色作为唯一状态提示；
- 支持键盘操作、明确 focus、错误摘要和确认提示；
- 浏览器 E2E 只覆盖关键路径，不追求像素级设计系统。

## 6. Drift、反馈质量与可观测性

### 6.1 Baseline profile

promotion 时生成 `monitoring_baseline.json`，包含：

- 输入缺失率；
- title/description 长度分布；
- brand/currency/availability 已知与未知比例；
- B0 top score 和 candidate count 分布；
- champion/challenger score 分布；
- review decision/coverage 分布；
- schema、data、catalog、matcher 和 baseline version；
- bin edges、样本量和 checksum。

### 6.2 Drift 指标

- 数值/分数分布：PSI；
- 低基数类别：Jensen-Shannon divergence；
- missingness：绝对百分点变化；
- 模型行为：review-candidate rate、disagreement rate、fallback rate；
- feedback quality：在 `DUPLICATE/NOT_DUPLICATE` 样本上计算 queue precision、coverage 和混淆矩阵。

默认约束：

- window 样本数 `< 100`：`INSUFFICIENT_DATA`；
- feedback 二分类样本 `< 50`：不报告稳定质量结论；
- warning/critical threshold 写入版本化配置；
- 所有 drift 结论明确是本地窗口相对冻结 baseline，不冒充线上统计显著性。

### 6.3 Prometheus 指标

新增：

- review tasks/decisions/unsure；
- queue age 和 decision latency；
- champion/challenger disagreement；
- challenger fallback/error；
- drift status 与 window size；
- feedback quality sample size；
- audit chain validity；
- backup age、migration version；
- UI auth/CSRF deny；
- 原有 scan、patch、verification、revision conflict 指标继续保留。

### 6.4 可选观测 profile

`docker compose --profile observability up` 增加：

- pinned Prometheus image；
- pinned Grafana image；
- checked-in scrape config 和最小 dashboard；
- 默认不暴露到公网；
- FeedGuard 核心服务不依赖 Prometheus/Grafana 才能启动。

## 7. 数据库演进、审计与恢复

### 7.1 Alembic migration

- 将当前 v1 schema 固化为基线 revision；
- 新增 ReviewTask、ReviewDecision、DriftWindow、schema metadata；
- AuditEvent 增加 `chain_version`、`previous_hash`、`event_hash`；
- migration 在 throwaway v1 数据库副本上验证；
- migration 可重复检查但不重复执行；
- 服务启动时 schema 过旧或过新都 fail-closed，不静默建表代替 migration。

预计新增依赖：`alembic`。

### 7.2 Audit hash chain

- 使用 canonical JSON + SHA-256；
- event hash 覆盖前一 event hash、event type、actor、entity、before/after、evidence、模型/规则/数据版本和时间；
- v1 历史事件按稳定顺序 backfill 为 chain v1；
- 保留禁止 UPDATE/DELETE trigger；
- `feedguard audit verify` 与 admin API 返回首个断链位置；
- chain 失败时扫描和只读查询可继续，但 approve/apply/rollback fail-closed；
- 文档准确说明 hash chain 能检测应用数据库内篡改，不等同于外部 WORM 或第三方时间戳。

### 7.3 Backup/restore

- `feedguard db backup --output ...` 使用 SQLite online backup API；
- 输出数据库文件、SHA-256、schema revision、bundle version 和时间；
- `feedguard db verify-backup` 在临时只读连接验证 integrity、schema 和 checksum；
- restore 只允许服务停止时执行；
- migration 前自动生成 pre-migration backup；
- 定义并实测：
  - v1 volume -> backup -> v2 migrate；
  - v2 restart 保持数据；
  - v2 application rollback；
  - 需要回到 v1 时恢复 pre-migration database snapshot。

## 8. Artifact、模型注册与可信发布

### 8.1 MLflow registry

- E0/E1/ONNX/INT8/cascade 都记录为可查询 run；
- 注册 `feedguard-matcher`；
- 只使用 `candidate`、`champion` alias，不使用已弃用 stage 语义；
- alias 变化只代表离线晋级决定；
- production image 继续打包不可变 artifact，不在启动时访问 MLflow。

### 8.2 Ed25519 signature

- promotion 先完成现有 checksum/schema/dependency 验证；
- release manifest 使用离线 Ed25519 private key 签名；
- private key 不进入 Git、镜像、MLflow artifact 或日志；
- public key 和 key ID 烘焙进镜像；
- local/CI 使用明确标注的 fixture key，正式 release 使用 CI secret；
- signature 缺失、未知 key ID 或验证失败进入 `DEGRADED_RULES_ONLY`；
- key rotation 仅支持固定的 active + previous public key，不建设密钥服务。

预计新增依赖：`cryptography`。

### 8.3 Release supply-chain evidence

- 生成 CycloneDX SBOM；
- CI 执行 dependency audit 和容器 vulnerability scan；
- CRITICAL 漏洞阻止 release；
- allowlist 必须写原因、CVE、到期日期；
- image label 记录 Git SHA、source-tree SHA、bundle checksum、schema revision；
- release evidence 输出为单一 `reports/v2-release-evidence.json`。

工具必须固定版本。若某安全扫描器在 2 小时内无法稳定复现，保留 SBOM 和 dependency audit，
容器扫描降级为非阻塞报告，不因此引入新的 CI 平台。

## 9. API v2

保留全部 `/v1` API 行为和 schema；新增接口：

- `GET /v2/reviews`
- `GET /v2/reviews/{review_task_id}`
- `POST /v2/reviews/{review_task_id}/decisions`
- `GET /v2/feedback/quality`
- `GET /v2/feedback/exports/{export_id}`
- `POST /v2/feedback/exports`
- `GET /v2/monitoring/drift`
- `GET /v2/model/champion-challenger`
- `GET /v2/audit/verify`
- `GET /v2/system/migrations`
- `GET /v2/system/backups`

约束：

- 所有写接口要求认证、角色、request ID 和 idempotency key；
- list 接口固定分页和最大 page size；
- note/reason 长度有上限；
- feedback export 是本地文件 artifact，不返回任意文件路径；
- OpenAPI 中区分 v1 compatibility 和 v2 additions；
- `/health/ready` 新增 schema、audit、signature、challenger 状态，但仍保持稳定顶层字段。

## 10. 分阶段任务

### M0：冻结基线与 v2 契约（2–3h）

- [x] 从 `8fd3de0` 生成 v1 regression manifest：测试数、覆盖率、模型指标、镜像 digest、DB schema。
- [x] 新建 `configs/policy_v2.yaml`、monitoring config 和 cascade config。
- [x] 固定 ReviewTask/Decision、DriftWindow、artifact v2 和 API schema。
- [x] 盘点 ONNX、Jinja2、Alembic、cryptography 依赖；只安装缺失项。
- [x] 更新环境 lock，但不升级现有 Torch/CUDA。
- [x] 写 ADR-002：为什么选择人机反馈 cascade，而不是 Router/LLM/微服务。
- [x] 创建 v2 release checklist 和 checkpoint 模板。

完成标准：

- v1 全量测试原样通过；
- v1 production artifact 可被 v2 loader 兼容读取；
- 新依赖、数据表、API 和模型预算无待定核心项。

### Checkpoint A：模型可行性止损（累计不超过 11h）

### M1：ONNX challenger 与 cascade 实验（8–10h）

- [x] 固定 Cross-Encoder revision/checkpoint 和 tokenizer checksum。
- [x] 导出 FP32 ONNX，做 reference parity 测试。
- [x] 生成 INT8 量化 artifact，测试输出误差和排序一致率。
- [x] 实现 top-2 bounded reranker 和 offline shadow mode。
- [x] 实现 champion/challenger blend/disagreement 证据与 E1 fallback 决策。
- [x] 运行 V2-E0/E1/E2/A1，记录 MLflow。
- [x] 完成 hard-negative、seen/unseen component、budget、bootstrap 和 calibration 对比；全 cascade split 因独立延迟止损而不冒充已执行。
- [x] 完成 CPU cold start、RSS、model-size 和 p95 benchmark；challenger 未进 production image。
- [x] 根据固定门禁决定 `E1 champion + FP32 offline shadow`，拒绝 INT8。
- [x] 更新 MODEL_CARD_V2 与 EVALUATION_REPORT_V2。

Checkpoint A 审核：

- ONNX parity 是否可靠；
- top-2 是否满足 p95；
- cascade 是否有足够质量收益；
- 不满足时立即锁定 `E1 champion + shadow challenger`，不再增加模型或训练轮次。

### M2：审核反馈与 active-review 队列（5–7h）

- [x] 实现 ReviewTask/ReviewDecision schema 和 repository。
- [x] 实现 deterministic priority、budget=10/20 和分页。
- [x] 实现 reviewer decision、idempotency 和 superseding decision。
- [x] 实现 feedback export、checksum、lineage 和 source separation。
- [x] 实现 feedback quality 的最小样本门禁。
- [x] 将 review event 写入 audit chain。
- [x] 添加 duplicate/no/unsure/disagreement/golden tests。

完成标准：

- scan 可稳定产生可解释 review queue；
- duplicate decision 不创建任何 merge/delete mutation；
- 重复提交和并发 decision 不产生重复 label；
- export 能从 decision ID 追溯到原始模型、Catalog 和证据。

### M3：Web 审核控制台（6–8h）

- [x] 实现 session login、角色映射、CSRF 和 logout。
- [x] 实现 overview、reviews、review detail、patches 页面。
- [x] 实现 monitoring、releases、audit 页面。
- [x] 展示 threshold/profile、champion/challenger、priority reason 和 abstention。
- [x] 为危险操作添加明确确认与结果状态。
- [x] 完成 keyboard/focus/label/contrast 基线检查。
- [x] 添加关键浏览器 E2E：登录、审核、幂等、patch approve/apply、权限拒绝。
- [x] 添加截图并更新 demo 文档。

完成标准：

- 不使用 Swagger 也能走通核心审核与安全修复演示；
- reviewer 不能执行 operator/admin 操作；
- UI mutation 均受 session、CSRF、权限和 idempotency 保护。

### Checkpoint B：产品闭环审核

审核 M2/M3：

- 用户是否能看懂为什么该 pair 被优先审核；
- feedback 是否有可复现 lineage；
- UI 是否错误暗示“模型已经判定重复”；
- 若 UI 超过 8h，砍掉视觉润色和非核心筛选，不增加前端框架。

### M4：Drift 与质量监控（4–5h）

- [x] promotion 生成 monitoring baseline。
- [x] 实现 PSI、JSD、missingness 和行为变化指标。
- [x] 实现 INSUFFICIENT_DATA/OK/WARNING/CRITICAL 状态。
- [x] 实现 feedback quality 和样本量门禁。
- [x] 暴露 API、Prometheus 指标和 UI 摘要。
- [x] 添加 no-drift、synthetic drift、small-window、missing-baseline 测试。
- [x] 明确 synthetic drift 只验证系统响应，不代表真实线上漂移。

完成标准：

- baseline 和 window 均有版本/checksum；
- 样本不足不输出伪精确质量结论；
- drift 失败不阻断规则诊断，但会阻止自动 promote。

### M5：Migration、审计链、备份与签名（7–9h）

- [x] 引入 Alembic，建立 v1 baseline 与 v2 migration。
- [x] migration 前自动备份，并实现 backup verification。
- [x] 实现 AuditEvent hash chain、历史 backfill 和 verify CLI/API。
- [x] 审计断链时阻止 mutation，保持 read-only 可诊断。
- [x] 实现 Ed25519 manifest signing 和 public-key verification。
- [x] 注入 signature/key/schema/migration/audit/backup 故障。
- [x] 实测 v1 DB migration、v2 restart、restore 和 v1 snapshot rollback。
- [x] 更新 threat model 和 operations runbook。

完成标准：

- 任意 migration 失败不破坏唯一可恢复副本；
- 任意 audit/signature 错误可观测且 fail-closed；
- 备份能在新临时 volume 中恢复并通过 integrity/audit 检查。

### Checkpoint C：可靠性审核

必须人工核对：

- migration 前后 row counts、revision、patch、review 和 audit；
- audit chain 第一个断点；
- private key 未进入 Git、镜像和日志；
- rollback 使用与镜像 schema 匹配的数据库 snapshot；
- 所有 destructive test 只作用于 throwaway DB/volume。

### M6：Observability、CI 与不可变发布（5–7h）

- [ ] 增加可选 Prometheus/Grafana profile 和最小 dashboard。
- [ ] CI 增加 migration、ONNX parity、UI E2E、audit/signature 测试。
- [ ] 生成 SBOM 和 dependency audit；按止损规则处理容器扫描。
- [ ] MLflow registry 设置 candidate/champion alias。
- [ ] promotion 生成签名 v2 bundle 和 release evidence。
- [ ] 构建固定 digest、非 root、CPU-only v2 image。
- [ ] container smoke 覆盖 UI、review、drift、patch、audit、backup。
- [ ] 实际执行 v2 restart、v2 rollback 和 v1 snapshot rollback。

完成标准：

- 核心服务在 Prometheus/Grafana 不可用时仍健康；
- image 不包含 Torch、CUDA、MLflow、训练数据或 private key；
- release/rollback digest、DB snapshot 和证据全部可查询。

### M7：最终验收与项目封板（4–5h）

- [ ] 更新 README 为 v2，保留 v1 历史结果。
- [ ] 完成 DATA_CARD_V2、MODEL_CARD_V2、EVALUATION_REPORT_V2。
- [ ] 完成 OPERATIONS_RUNBOOK、THREAT_MODEL、RELEASE_CHECKLIST_V2。
- [ ] 编写 8–10 分钟最终 demo，并保存关键截图。
- [ ] 运行全量 lint、typecheck、unit、integration、safety、UI E2E。
- [ ] 运行性能、migration、backup/restore、container 和 rollback smoke。
- [ ] 对照 Definition of Done 做逐项证据链接。
- [ ] 将未做内容写入 LIMITATIONS，不创建 v3 backlog。
- [ ] 打 immutable `v2.0.0` tag，项目封板。

## 11. v2 Definition of Done

只有同时满足以下条件才算完成：

### 模型与实验

- [ ] v1 E1 baseline 可重复 replay，指标差异在冻结 tolerance 内；
- [ ] FP32 ONNX parity 通过，INT8 有明确通过或拒绝记录；
- [ ] cascade 通过门禁上线，或按门禁明确保留为 shadow-only；
- [ ] V2-E0/E1/E2/A1 均有 MLflow run、数据哈希、参数、指标和 artifact；
- [ ] hard-negative、seen/unseen、budget=10/20、CI、分歧率、延迟和体积均报告；
- [ ] 未根据 test split 或 demo 结果调阈值；
- [ ] 生产服务镜像不包含 Torch/CUDA。

### 人工反馈与产品体验

- [ ] ReviewTask/Decision/Export 有严格 schema、lineage、checksum 和幂等；
- [ ] duplicate/not duplicate/unsure 三条路径通过；
- [ ] duplicate 决策产生的 merge/delete/危险字段写入为 0；
- [ ] reviewer/operator/admin 权限边界通过 API 和 UI 测试；
- [ ] 无 Swagger 条件下可从 Web UI 完成审核和安全 brand 修复；
- [ ] feedback 样本不足时不输出稳定质量声明。

### 监控与可靠性

- [ ] baseline、drift window、threshold 和状态均版本化；
- [ ] no-drift、synthetic drift、small-window 和 baseline failure 测试通过；
- [ ] v1 -> v2 migration、v2 restart 和 backup restore 通过；
- [ ] AuditEvent hash chain 可验证，断链会阻止 mutation；
- [ ] artifact signature、checksum、schema、dependency、profile 任一异常均 fail-closed；
- [ ] private signing key 不存在于 Git、镜像、artifact 和日志；
- [ ] apply 仍满足 approval、idempotency、optimistic lock、transaction、verify/rollback；
- [ ] SQLite 单 worker/WAL/local-volume 契约保持不变。

### 部署与交付

- [ ] 全量质量门禁和覆盖率阈值通过；
- [ ] 5,000 Catalog、batch=100、concurrency=1 的 scan p95 不超过 5 秒；
- [ ] v2 Docker/Compose smoke、持久化 restart 和 rollback 通过；
- [ ] Prometheus/Grafana 为 optional profile，故障不影响核心服务；
- [ ] SBOM、release evidence、image digest、source hash、schema revision 可查询；
- [ ] README、模型卡、数据卡、评测、runbook、threat model 和 demo 一致；
- [ ] 文档不使用“production-ready”“自动合并”“真实线上漂移”等超出证据的表述；
- [ ] 打出 `v2.0.0` immutable tag，工作树干净，项目不再建立 v3。

## 12. 建议目录增量

```text
FeedGuard/
├─ TASK_PLAN_V2.md
├─ alembic.ini
├─ migrations/
├─ configs/
│  ├─ cascade_v2.yaml
│  ├─ monitoring_v2.yaml
│  └─ policy_v2.yaml
├─ artifacts/
│  ├─ production/
│  └─ public_keys/
├─ dashboards/
│  ├─ prometheus.yml
│  └─ grafana/
├─ docs/
│  ├─ DATA_CARD_V2.md
│  ├─ MODEL_CARD_V2.md
│  ├─ EVALUATION_REPORT_V2.md
│  ├─ OPERATIONS_RUNBOOK.md
│  ├─ THREAT_MODEL.md
│  ├─ RELEASE_CHECKLIST_V2.md
│  └─ LIMITATIONS.md
├─ scripts/
│  ├─ export_onnx.py
│  ├─ evaluate_cascade.py
│  ├─ build_monitoring_baseline.py
│  ├─ export_feedback.py
│  ├─ sign_artifact.py
│  └─ verify_release.py
├─ src/feedguard/
│  ├─ feedback/
│  ├─ monitoring/
│  ├─ security/
│  └─ web/
│     ├─ templates/
│     └─ static/
└─ tests/
   ├─ migration/
   ├─ ui/
   └─ recovery/
```

## 13. 依赖与环境预算

### 13.1 优先复用

- 现有 `pytorch_env`、PyTorch CUDA、Sentence Transformers；
- FastAPI、SQLAlchemy、Pydantic、MLflow、Prometheus client；
- scikit-learn、pandas、NumPy、Matplotlib；
- Docker Desktop Linux backend。

### 13.2 预计只补缺失项

| 依赖 | 用途 | 进入服务镜像 |
|---|---|---|
| onnx | 模型导出/校验 | 否 |
| onnxruntime | CPU challenger 推理 | 是 |
| alembic | schema migration | 是 |
| jinja2 | server-rendered UI | 是 |
| python-multipart | login/form | 是 |
| itsdangerous | signed session | 是 |
| cryptography | Ed25519 verify/sign | verify runtime 需要 |

直接依赖预算原则上为 6 个；若 `onnx` 仅训练环境使用，则不计入服务直接依赖。
若已有依赖的子模块足以实现 session 或签名，应优先复用，避免重复包。

不安装：

- Node/npm；
- PostgreSQL/Redis；
- Kafka/Celery/Airflow；
- Kubernetes；
- CUDA Toolkit 或新 PyTorch；
- 前端框架；
- 在线 feature store 或模型服务平台。

## 14. 风险、止损和裁剪顺序

| 风险 | 硬止损 |
|---|---|
| Cross-Encoder ONNX export/parity 不稳定 | 最多投入 4h；失败后 challenger 保留离线，production 继续 E1 |
| INT8 质量下降 | 不调大量量化参数；保留 FP32 shadow 或完全拒绝 INT8 |
| CPU p95 超标 | top-2 降为 top-1；仍失败则 shadow-only |
| 镜像超过 400 MB | 移除非必要 ONNX tooling，只保留 runtime；仍超标则 challenger 离线 |
| UI 工期膨胀 | 8h 封顶；先砍图表交互和视觉润色，不换前端技术 |
| 漂移样本不足 | 返回 INSUFFICIENT_DATA；不制造额外合成“线上”结论 |
| Alembic/历史 backfill 风险 | 只在副本执行；无已验证 backup 不迁移 |
| Audit hash chain 迁移复杂 | 保留新事件 chain，历史事件记录为 verified legacy segment；不修改原业务事实 |
| Grafana/安全扫描不稳定 | optional profile/非阻塞报告；不影响核心 DoD |
| 总工期达到 56h | 停止非核心视觉和 dashboard 工作，只保留 DoD |
| 总工期达到 64h | 按已有证据封板；不新增需求、不创建 v3 |

裁剪顺序：

1. Grafana 视觉优化；
2. 非核心 UI 筛选和图表交互；
3. 容器 vulnerability scan 的阻塞门禁；
4. INT8 challenger；
5. FP32 challenger 在线晋级。

不能裁剪：

- feedback schema/lineage；
- UI 核心审核路径；
- migration/backup；
- audit chain；
- artifact signature；
- fail-closed 和权限测试；
- 文档与最终 demo。

## 15. 最终价值陈述

v2 完成后，FeedGuard 不应被介绍成“又一个模型 Demo”，而应准确表述为：

> 一个以公开商品匹配数据为模型证据、以 champion/challenger 和离线晋级体现实验治理、
> 以人工审核反馈与漂移窗口体现运行闭环、以审批/幂等/验证/审计/恢复体现安全性的
> 单机 ML Systems 参考实现。

这个表述由可查询实验、可操作 UI、可恢复数据库、签名 artifact、容器发布和故障注入共同支持，
不依赖 LLM 包装或无法验证的“生产级”宣传。
