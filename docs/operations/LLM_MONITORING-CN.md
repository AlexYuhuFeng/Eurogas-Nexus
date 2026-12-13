# DeepSeek 实时监控与交互

## 目的

Eurogas Nexus 将 DeepSeek 作为确定性监控结果之上的受控分析层。价差发现、
管容可行性、路径成本、价差研究、数据质量和风险判断由后端确定性引擎完成，
并以 PostgreSQL 为唯一运行时事实来源。DeepSeek 只负责解释、关联和回答用户
问题，不负责产生事实数据，也不能执行任何业务动作。

当前固定使用 **DeepSeek V4 Flash**，API 模型 ID 为
`deepseek-v4-flash`。后端使用 `https://api.deepseek.com` 及其兼容 OpenAI
的 Chat Completions 接口；客户端不得覆盖模型或供应商 Base URL。

固定工作流如下：

1. 后端把报价、机会、告警、数据更新记录、证据、假设和警告写入 PostgreSQL。
2. `monitoring-worker` 每 10 秒扫描一次数据库。
3. 当前有效条件按稳定指纹归一化写入 `monitoring_alerts`。
4. 新告警、重新出现的告警或严重度升级的告警可以调用真实 DeepSeek API 生成解释。
5. Web 客户端每 10 秒通过 API 读取告警，并在顶部“告警”中心展示。
6. 用户可以确认告警，或针对该告警向 DeepSeek 继续提问；只有点击“发送”才会调用。

所有结果都要求人工复核。大模型不能下单、提交提名、预订管容、审批合同或修改源数据。

## 配置 DeepSeek API Key

实时大模型功能需要服务器能够访问 `https://api.deepseek.com`。API、PostgreSQL
和 `monitoring-worker` 必须处于运行状态。

1. 打开 **Workspace > Operations > Data Sources（数据源）**。
2. 选择 **LLM** 分类和 **DeepSeek LLM** 数据源。
3. 供应商选择 `DEEPSEEK`。
4. 输入不含秘密的标签，例如 `operator-default`。
5. 在密码输入框中输入客户自己的 DeepSeek API Key。
6. 点击 **保存凭据**。
7. 点击 **测试实时连接**。
8. 确认状态变为 `connection_test_success`。

客户端只向后端提交一次明文。后端加密后写入 `provider_credentials`；API 只返回
脱敏预览和测试状态。密钥不得写入 Git、提交到仓库的 `.env`、命令历史、截图、
报告、工单或客户端本地存储。

Server 安装会生成 `EUROGAS_NEXUS_SECRET_KEY`，用于保护数据库中的供应商
凭据。该加密密钥丢失后，原有凭据行无法解密，应在恢复运行时后轮换供应商密钥。

## worker 服务身份（决策 D7）

告警补充分析以部署命名的服务身份运行，而不是部署令牌或匿名进程。在加载任何凭据或
调用提供方之前，worker 会从运行时数据库重新读取 `EUROGAS_NEXUS_WORKER_PRINCIPAL`
指定的身份，并要求它是 **ACTIVE 的 SERVICE 主体**（不允许人工 `USER` 身份），且持有
`analysis.query`（`ANALYST` 角色即可授予）。该身份在每次补充分析尝试时都会重新
读取，因此停用、禁用或降权无需重启 worker 即时生效。

身份缺失或不可用时，启动行会输出 `enrichment: refused`，每次扫描会以声明的原因输出
`llm_enrichment_refused`（`service_principal_not_configured`、
`service_principal_unknown`、`service_principal_inactive`、
`service_principal_human_identity`、`service_authority_not_granted`），并把拒绝写入
审计轨迹（`governance.ai_authority` / `monitoring.enrichment.refused`），且不写入
凭据内容。告警保持未分析（`pending`），不会在无人授权的情况下消耗提供方调用；扫描与
持久化继续进行。被允许的调用会归属到同一个持久化主体
（`governance.ai_authority` / `monitoring.enrichment.provider_call`）。

请在 `monitoring-worker` 环境中把 `EUROGAS_NEXUS_WORKER_PRINCIPAL` 设置为已配置的
身份名称。当前 `deploy/runtime/compose.yaml` 尚未把该变量传入 worker 容器，因此
compose 部署在完成该部署接线前会拒绝补充分析；该接线与真实撤销演练仍属未完成的部署
工作。

## 调用频率与费用控制

worker 不会每 10 秒对同一条件重复调用 DeepSeek：

- 新告警：调用一次；
- 同一告警且严重度未变化：不重复调用；
- 严重度升级：重新调用一次；
- 已解决告警再次出现：重新调用一次；
- 供应商调用失败：最早五分钟后重试；
- 每次 worker 扫描：最多补充分析三条告警；
- 用户追问：每次点击“发送”调用一次；
- Review 分析或组合报告：用户明确提交后调用一次。

告警稳定指纹不包含报价 ID 和扫描 ID，因此连续重新计算的同一价差不会每个 tick
都创建新告警。

## 可见状态

顶部告警中心展示：

- 活动、已确认、严重和警告数量；
- 确定性引擎生成的中英文标题和证据摘要；
- 分类、更新时间、出现次数和模拟价格输入标记；
- DeepSeek 状态及双语解释；
- 确认按钮；
- 每条告警独立的 DeepSeek 对话输入框。

大模型状态含义：

| 状态 | 含义 | 操作建议 |
| --- | --- | --- |
| `success` | DeepSeek 已返回结果。 | 对照证据和来源人工复核。 |
| `pending` | 新告警或升级告警等待分析。 | 等待下一次 worker 周期。 |
| `missing_credential` | 无法取得已启用的 DeepSeek/LLM 凭据。 | 在数据源页面保存并测试密钥。 |
| `provider_http_error` | 供应商拒绝、鉴权失败或限流。 | 检查账户、额度和服务状态。 |
| `provider_call_failed` | 网络、超时或响应解析失败。 | 检查服务器出站 HTTPS/DNS，五分钟后重试。 |

同一数据源连续三次更新失败后，告警从 warning 升级为 critical。即使 DeepSeek
不可用，市场机会和告警事实仍由数据库中的确定性结果持续展示。

## API

所有客户端只使用稳定的 `/api`：

- `GET /api/monitoring/alerts`
- `GET /api/monitoring/summary`
- `POST /api/monitoring/alerts/{alert_id}/acknowledge`
- `POST /api/monitoring/alerts/{alert_id}/analysis`
- `POST /api/credentials/DEEPSEEK/connection-test`
- `POST /api/analysis/query`
- `POST /api/reports/portfolio`

`POST /api/monitoring/alerts/{alert_id}/acknowledge` 属于受治理写操作：需要
`GOVERNED` 权限（ANALYST 下限），且仍在商业数据边界内，因此仅有平台管理角色的
身份无法调用。确认人取自请求身份解析出的已认证主体，绝不采用请求体字段。状态
迁移与其审计记录在同一事务中写入；审计记录包含主体、资源
（`monitoring_alert:<alert_id>`）与请求关联 ID，可通过既有 `GET /api/audit`
接口（`audit.read`/ADMIN）查询。重复确认保留最初的确认人与时间戳；已解决的告警
不会被重新打开或确认。

客户端不得直连 PostgreSQL，也不得直接调用 DeepSeek。

Python SDK 从 `eurogas_nexus_sdk.monitoring` 导入：

```python
from eurogas_nexus_sdk.monitoring import (
    analyze_monitoring_alert,
    fetch_monitoring_alerts,
    fetch_monitoring_summary,
)

alerts = fetch_monitoring_alerts("https://nexus.example")
summary = fetch_monitoring_summary("https://nexus.example")
analysis = analyze_monitoring_alert(
    "https://nexus.example",
    alerts[0].alert_id,
    question="交易台下一步应复核哪些证据？",
    language="zh-CN",
)
```

SDK 只调用同一后端 API，不接收 DeepSeek API Key。

## 运维验证

以下命令不包含密钥。禁止把 API Key 作为命令行参数：

```powershell
docker compose --env-file .env -f compose.yaml --profile monitoring ps
docker compose --env-file .env -f compose.yaml logs --tail 100 monitoring-worker
```

通过数据源页面录入密钥并执行实时连接测试，通过顶部告警中心执行一次真实问答。
确认 `provider_status` 为 `success`、结果可见，并确认 API 响应和日志中没有密钥。

自动化测试会替换供应商 callable，不会访问 DeepSeek。
