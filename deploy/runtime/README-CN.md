# 服务器运行时部署包

本目录是 `Server` 角色使用的服务器运行时定义。Windows 服务器应运行
`Deploy-EurogasNexus.ps1`；Linux 服务器则基于 `env.server.example` 准备 `.env` 后，使用
Docker Compose 启动 `compose.yaml`（并按需叠加 `compose.scale.yaml` 与/或
`compose.timescale.yaml`），避免绕过预检和受控升级流程手工逐个启动服务。

服务包括 PostgreSQL 16、一次性配置预检、一次性 Alembic 迁移、一次性参考管网加载
（`reference-seed`：随产品交付的西北欧管网包，无需联网；已有 ENTSOG 实时参考数据时跳过）、FastAPI、
Caddy HTTPS 网关和可选公开数据采集。客户交付不包含模拟价格或预览种子服务。
PostgreSQL 与 API 仅
绑定回环地址，客户通过 HTTPS 网关访问。目录中不包含任何密钥。

`env.server.example` 是本技术栈的环境变量模板，由
`src/eurogas_nexus/core/config_contract.py` 经
`python scripts/ci/generate_env_template.py` 生成，覆盖产品实际读取的全部变量；
请勿手工编辑。

**环境配置错误时技术栈拒绝启动。** `config-check` 服务在迁移与 API 之前运行
`scripts/ops/check_config.py`：缺少凭据加密密钥、OIDC 配置不完整、变量名拼写
错误、或 release 部署中残留开发专用开关，都会在启动阶段被拦下，而不是在用户
首次使用时表现为 503 或一个被静默忽略的设置。error 阻断启动，warning（密钥
无法刻意轮换、未声明受信代理跳数）仅报告并交由运维判断。部署前可单独运行：

```bash
python scripts/ops/check_config.py --env-file <你的环境文件> --strict
```

`--strict` 将 warning 也视为错误，发布门禁应使用该形式。

由 `Dockerfile.api` 构建的 API 镜像还包含 Python 运行时锁定依赖的许可证/
声明文本，位于 `/usr/share/licenses/eurogas-nexus/python-license-texts`
（`manifest.json` 与 `texts/`），在构建时从镜像自身的 site-packages 依据
`requirements-runtime.lock` 收集；收集缺失或不完整会导致镜像构建失败。
这些是技术性声明，不构成法律结论。可用
`docker run --rm --entrypoint cat <镜像>` 加上上述 `manifest.json` 路径查看。

可用
`docker run --rm --network none <镜像> python scripts/release/verify_python_license_texts.py`
校验镜像内交付的证据；该工具默认使用上述路径和镜像自身的
`requirements-runtime.lock`，发现篡改、不完整、多余或缺失证据时以非零状态退出，
属于技术性校验，不构成法律结论。发布 `container-acceptance` 作业在写入 G19
PASS 之前，会在 linux/amd64 镜像摘要内执行同一命令；arm64 条目仅核对清单是否
存在，不在其中执行。

完整流程见 `docs/deployment/DEPLOYMENT_ROLES-CN.md`。

API wheel 排除可执行市场模拟器；镜像只复制
`scripts/release/runtime_artifact_policy.json` 中列出的脚本，保留启动、公开数据
采集、灾难恢复及许可证校验工具。构建时校验实际 wheel 与已安装镜像内容；
容器验收在不可变 amd64 摘要中再次执行
`python scripts/release/verify_customer_artifact.py`。Docker 构建上下文排除本地
`.dnx*` 工作数据。这些内容检查不证明已有数据库没有模拟行；客户数据验收
仍需单独核查数据库来源信息。

## 多个 API 进程（生产形态）

`compose.yaml` 默认只运行一个 API 进程，不使用共享缓存。生产服务器请叠加
`compose.scale.yaml`：它在内部网络上启动一个带密码的 Valkey，并运行共享该缓存的四个 API 进程
（须在环境文件中设置 `VALKEY_PASSWORD`）：

    docker compose -f compose.yaml -f compose.scale.yaml --env-file .env up -d

没有共享缓存时，预检会拒绝多于一个 API 进程。每个进程运行自己的实时更新轮询器；调度器和其他
工作进程仍各为单个容器（调度器另持有数据库锁），数据库升级仍是下文的受控步骤。连接池容量计算、监控指标以及 Valkey 不可用时的行为见
`docs/operations/API_SERVING_AND_SHARED_CACHE.md`。

## 可选 TimescaleDB Community Edition

默认使用纯 PostgreSQL 16（`EUROGAS_NEXUS_TIMESCALE=off`）。如需为 `raw_payload_archives`、
`market_quotes`、`market_trades` 开启 TimescaleDB 社区版超表压缩，可叠加
`compose.timescale.yaml`（可与 `compose.scale.yaml` 同时使用）：

    docker compose -f compose.yaml -f compose.timescale.yaml --env-file .env up -d

该覆盖文件会将 `postgres` 切换为 `timescale/timescaledb:latest-pg16` 并为 `config-check`、
`migrate` 与 `api` 传入 `EUROGAS_NEXUS_TIMESCALE=require`。许可证与备份恢复要求见
`docs/deployment/TIMESCALEDB.md`。

## 外部数据源与模型凭据

在该生产栈中，第三方凭据（GIE、EIA、ENTSO-E、LLM 密钥）通过 `Admin -> Data Sources` 存入由
`EUROGAS_NEXUS_SECRET_KEY` 加密的数据库凭据库，而不是在 `compose.yaml` 中以明文环境变量注入。

## 升级与监控

- **数据库升级**是受控的运维步骤，本栈启动时绝不自动升级：登记备份后执行
  `docker compose run --rm migrate python scripts/ops/upgrade_database.py upgrade --operator
  "<姓名>"`（见 `docs/operations/DATABASE_UPGRADE.md`）。`migrate` 服务在本栈只做检查：
  数据库需要升级时阻止 API 启动。
- **指标**：设置 `EUROGAS_NEXUS_METRICS_SCRAPE_TOKEN` 和/或
  `EUROGAS_NEXUS_METRICS_ALLOWED_NETWORKS`，从监控网络抓取 `http://<api>:8000/metrics`；
  网关对 `/metrics` 返回 404。所有 API 进程把样本写入同一个共享目录（`PROMETHEUS_MULTIPROC_DIR`，
  `api` 容器内的 tmpfs），一次抓取即得到所有进程之和，包括 `compose.scale.yaml` 下的连接池与实时更新指标。告警规则位于 `deploy/monitoring/prometheus/`
  （见 `docs/operations/MONITORING.md`、`docs/operations/ALERT_RESPONSES.md`）。
- **日志**为标准错误输出上的 JSON 行，由 Docker 轮转（每个容器 5 x 20 MB）。
