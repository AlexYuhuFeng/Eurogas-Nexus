# Eurogas Nexus

[English](README.md) · **简体中文**

[![CI](https://github.com/AlexYuhuFeng/EurogasNexus/actions/workflows/ci.yml/badge.svg)](https://github.com/AlexYuhuFeng/EurogasNexus/actions/workflows/ci.yml)
[![Build and Release](https://github.com/AlexYuhuFeng/EurogasNexus/actions/workflows/release.yml/badge.svg)](https://github.com/AlexYuhuFeng/EurogasNexus/actions/workflows/release.yml)
[![Release](https://img.shields.io/github/v/release/AlexYuhuFeng/EurogasNexus?include_prereleases&label=release)](https://github.com/AlexYuhuFeng/EurogasNexus/releases)

**面向欧洲天然气交易团队的决策支持工作台。** 交易员、分析师、风控、管理层与合规人员在同一处查看
价格、基本面、头寸与研究结果；使用交易台惯用单位（p/th、EUR/MWh、MWh/d），数据来自客户自有的
授权行情。

软件包版本：`1.0.0-beta` · 渠道：`beta` · 状态：供客户验收的 Beta 版本，尚非生产或正式（GA）版本；验收通过后发布 1.0.0。

本页与英文说明采用同一产品事实基线。客户操作说明从下方使用指南进入。

## 客户使用文档

首次使用，请从[客户使用指南](docs/guides/README-CN.md)、[首次登录](docs/user/QUICK_START-CN.md)及
[数据口径](docs/user/DATA_STATUS_AND_PROVENANCE-CN.md)开始。
实施团队使用[客户上线与交接](docs/guides/CLIENT_ONBOARDING-CN.md)，日常问题按
[技术支持与版本更新](docs/guides/SUPPORT_AND_UPDATES-CN.md)处理。

## 功能概览

| 领域 | 主要内容 |
|---|---|
| **市场** | NBP、TTF、THE、PEG、ZTP、PSV 的枢纽行情板与报价阶梯（WD、DA、WE、BOM、月度、季度、季节、年度）；对 TTF 价差；合约条带；单位与汇率换算；储气量对照欧盟目标；流量与容量网络图 |
| **基本面** | ENTSOG 流量与容量，GIE 储气与 LNG，ECB/BoE/纽约联储利率，ECMWF 气温，英国需求，ENTSO-E 电力（负荷、风电、光伏、燃气发电、电价），燃气发电（剩余负荷、火花/暗价差、燃料转换）；REMIT 停运消息 |
| **研究** | 价差实验室与声明式规则回测；基本面（储气、LNG、平衡、气电）；船货净回值；市场报告；覆盖价格、电力、储气、LNG 与流量的时点一致（point-in-time）训练数据集，含滞后、滚动特征与前推（walk-forward）折叠；Python SDK |
| **组合与风险** | 头寸阶梯（按枢纽与月份的实物与金融头寸、对冲比例），基于远期曲线的盯市，指示性 VaR，路径经济性，容量计费，使用 SONIA/€STR/SOFR 的提前回款估值 |
| **决策** | 有证据支撑的决策案例与四眼审批，可选 LLM 解释的预警，完整审计轨迹 |
| **平台** | 单点登录（OIDC），带商业数据范围的角色权限（RBAC），个人偏好与组织默认值，中英文界面，浅色/深色，绿涨或红涨的盈亏配色，键盘优先导航 |

**边界：**本产品不下单、不执行交易、不提名、不结算。市场和组合分析进入复核与决策记录；交易执行、提名申报和结算处理沿用公司的业务系统。
授权行情通过公司获准的数据源或导入流程接入，测试观测保留模拟标识。

## 使用者

| 角色 | 主要工作 | 中文指南 |
|---|---|---|
| 交易员 | 交易台 → 今日、价格；交易项目 → 机会、合同 | [docs/guides/TRADER-CN.md](docs/guides/TRADER-CN.md) |
| 分析师、量化 | 研究 → 基本面、价差、货物与净回值 | [docs/guides/ANALYST_QUANT-CN.md](docs/guides/ANALYST_QUANT-CN.md) |
| 风控、财务 | 交易账簿 → 限额与损益 | [docs/guides/RISK_AND_FINANCE-CN.md](docs/guides/RISK_AND_FINANCE-CN.md) |
| 管理层 | 交易账簿 → 头寸；研究 → 报告 | [docs/guides/MANAGEMENT-CN.md](docs/guides/MANAGEMENT-CN.md) |
| 法务、合规 | 交易项目 → 复核 | [docs/guides/LEGAL_COMPLIANCE-CN.md](docs/guides/LEGAL_COMPLIANCE-CN.md) |
| IT 管理员、数据运维 | 管理 → 数据源中心、运行状态、访问与身份 | [docs/guides/ADMIN_AND_OPERATIONS-CN.md](docs/guides/ADMIN_AND_OPERATIONS-CN.md) |

## 数据流向

```mermaid
flowchart LR
    subgraph SRC["数据来源"]
        PUB["公开数据<br/>ENTSOG · GIE AGSI/ALSI · ECB<br/>英格兰银行 · 纽约联储 · ECMWF<br/>National Gas · ENTSO-E · EEX 文件"]
        LIC["授权数据（客户自有许可）<br/>Trayport · ICE · EEX 导出<br/>WM/Reuters · BFIX"]
        OPS["运维导入文件<br/>合同 · REMIT 消息 · TSO 费率"]
    end

    subgraph SRV["服务器部署"]
        ING["数据运维调度<br/>与采集<br/>重试 · 时效目标"]
        PG[("PostgreSQL<br/>观测值 · 合同<br/>头寸 · 研究 · 审计")]
        API["FastAPI /api<br/>单点登录 · RBAC · 数据范围 · 审计"]
        ANA["分析<br/>远期曲线 · 头寸阶梯 · VaR<br/>价差实验室 · 燃气发电<br/>天气需求 · 训练数据集"]
        LLM["LLM 适配层<br/>仅作参考"]
    end

    subgraph CLI["客户端"]
        WEB["网页"]
        DSK["桌面端<br/>Windows · Linux"]
        SDK["Python SDK · 命令行"]
        MCP["MCP 工具"]
    end

    PUB --> ING
    LIC --> ING
    OPS --> ING
    ING --> PG
    PG --> API
    API <--> ANA
    API -.-> LLM
    API -- HTTPS --> WEB
    API -- HTTPS --> DSK
    API -- HTTPS --> SDK
    API -- HTTPS --> MCP
```

每个来源都连同单位、来源引用与可得时间写入 PostgreSQL。只有 API 读取数据库；每一行都经过调用者
的数据范围检查，供应商凭据从不离开服务器。分析结果与来源说明、警告一并返回，系统不下单、不提名、
不结算。详见 [ARCHITECTURE.md](docs/architecture/ARCHITECTURE.md)（英文）。多办公室部署（英国、
加拿大、新加坡；中国独立部署）见 [GLOBAL_DEPLOYMENT.md](docs/architecture/GLOBAL_DEPLOYMENT.md)（英文）。

## 部署

两种角色：**服务器**（PostgreSQL 16、API、HTTPS 网关、采集任务，运行于 Docker Compose）与
**客户端**（Windows 或 Linux 桌面安装包，或浏览器）。可选服务器扩展：**TimescaleDB Community Edition**
压缩超表（`compose.timescale.yaml`，默认关闭，见 [TIMESCALEDB.md](docs/deployment/TIMESCALEDB.md)）与
**Valkey** 多进程共享缓存（`compose.scale.yaml`）。

### 部署形态选择

| 适用场景 | 编排目录 | 数据库与可选叠加 | 说明 |
| --- | --- | --- | --- |
| **单机测试 / 演示服务器** | [deploy/demo](deploy/demo/compose.yaml)（[指南](docs/deployment/SELF_HOSTED_DEMO.md)） | PostgreSQL 16 + 可选 [compose.timescale.yaml](deploy/demo/compose.timescale.yaml) | 单端口 8080 集成 API 与 Web 前端，含演示台账与可选实时公开源/AI；非客户生产栈。 |
| **小型交易台（单台 Linux 主机）** | [deploy/small-desk](deploy/small-desk/compose.yaml) | PostgreSQL 16 + Caddy | 由 `deploy/small-desk/nexus` 管理，`release` 模式、本地账号+MFA、无演示数据。 |
| **标准生产服务器** | [deploy/runtime](deploy/runtime/README-CN.md) | PostgreSQL 16 + 可选 [compose.scale.yaml](deploy/runtime/compose.scale.yaml)（Valkey）+ [compose.timescale.yaml](deploy/runtime/compose.timescale.yaml) | 客户生产运行时栈，受控数据库升级与 Caddy HTTPS 网关。 |
| **高可用数据库拓扑** | [deploy/ha](deploy/ha/compose.yaml) | 主备 PostgreSQL 16 | 支持自动故障转移。 |

> **根目录 `docker-compose.yml` 说明**：根目录的 [docker-compose.yml](docker-compose.yml) 仅用于内部本地验收数据库验证（依赖预置外部卷），标准部署请使用上述 `deploy/` 目录下的对应编排。

1. 服务器：按 [DEPLOYMENT_ROLES-CN.md](docs/deployment/DEPLOYMENT_ROLES-CN.md) 操作。Windows
   服务器使用 `Deploy-EurogasNexus.ps1 -Role Server`；Linux 服务器见
   [deploy/runtime](deploy/runtime/README-CN.md)（如需 TimescaleDB 或多进程 Valkey，可叠加
   `-f compose.timescale.yaml` / `-f compose.scale.yaml`）。配置来自 `deploy/runtime/env.server.example`，
   启动时校验（`python scripts/ops/check_config.py --strict`）。
2. 登录：在身份提供方配置 OIDC（[OIDC_ACCESS_TOKEN.md](docs/operations/OIDC_ACCESS_TOKEN.md)），
   再分配角色与数据范围。
3. 数据：填入 GIE 与 ENTSO-E 密钥，启用公开数据源的调度，接入或导入授权价格
   （[LIVE_PRICE_SOURCES.md](docs/operations/LIVE_PRICE_SOURCES.md)）。
4. 客户端：安装桌面端并指向 `https://<server>/api`，或直接打开网页地址。
5. 运维：备份与恢复演练、数据保留、健康检查与指标（[docs/operations](docs/operations)）。

## 开发

固定工具链（`.python-version`、`.nvmrc`、`rust-toolchain.toml`）：Python `3.11.12`（需 3.11+）、Node.js `24.13.1`、PostgreSQL 16；仅构建桌面端时需要 Rust `1.94.0`。

```bash
python3.11 -m venv .venv && source .venv/bin/activate
# 推荐使用与 CI 一致的哈希锁定安装（或使用 `python -m pip install -e ".[dev]"`）：
python -m pip install --require-hashes -r requirements-build.lock -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
alembic upgrade head                       # 需设置 RUNTIME_STORE_DATABASE_URL
uvicorn apps.api.main:app --host 127.0.0.1 --port 8000
npm --prefix clients/web ci && npm --prefix clients/web run dev
```

推送前（可安装为 `.git/hooks/pre-push`）：

```bash
bash scripts/ci/pre_push_check.sh          # ruff check .、快速 pytest、网页测试
pytest -q tests                            # 全量测试
npm --prefix clients/web run build
```

CI 另外运行 PostgreSQL 集成测试、中英文浏览器验收与无障碍检查、原生桌面构建、SDK 验收，以及许可证
与漏洞审计。见 [CI and branch protection](docs/engineering/CI_AND_BRANCH_PROTECTION.md)（英文）。

## 版本与发布

遵循[语义化版本](https://semver.org/lang/zh-CN/)：供客户验收的 Beta 版本标记为 `vX.Y.Z-beta.N`，候选版本标记为
`vX.Y.Z-rc.N`，二者均作为 GitHub 预发布（pre-release）发布，正式版本标记为 `vX.Y.Z`。`main` 分支的预览构建只作为工作流产物保存，不
作为发布。变更内容见[更新日志](CHANGELOG.md)，发布流程见
[RELEASE_CHANNELS.md](docs/release/RELEASE_CHANNELS.md)（英文）。

## 文档导航

- [按角色的指南](docs/guides/README-CN.md)（英文）
- [架构](docs/architecture/ARCHITECTURE.md) ·
  [决策](docs/DECISIONS.md)（英文）
- [数据来源条款](docs/legal/DATA_SOURCE_TERMS.md) ·
  [依赖许可证](docs/legal/DEPENDENCY_LICENSE_REVIEW.md)

## 安全与许可

专有软件，源码可见。不得提交凭据、授权供应商数据、客户合同或部署细节。漏洞报告方式见
[SECURITY.md](SECURITY.md)；贡献规则见 [CONTRIBUTING.md](CONTRIBUTING.md)；许可条款见
[LICENSE](LICENSE)。
