# 企业内网 AI 知识库（ai-knowledge-intranet）

面向公司内网的 AI 知识库与协作工作区：沉淀架构方案、研发规范、业务知识与项目案例，供团队与 AI 助手共同检索、复用与演进。

## 项目定位

1. 对内：统一技术决策与研发规范的"唯一事实来源"。
2. 对 AI：为内网 AI 助手提供结构化、可追溯的上下文语料。
3. 对团队：以社区共建方式持续更新，避免知识散落在个人文档与聊天记录中。

## 目录结构

```
.
├── AGENTS.md                # AI 助手工作区约定
├── SOUL.md / IDENTITY.md    # AI 助手人格与身份
├── USER.md / TOOLS.md       # 使用者与环境说明
├── CONTRIBUTING.md          # 社区共建模型与贡献流程
├── app/                     # 跨平台知识库服务代码（Windows / Linux / macOS）
├── tools/                   # 文档校验脚本
├── docs/
│   ├── 00-治理/             # 共建规范、变更与决策记录
│   ├── 01-架构/             # 系统架构、技术选型、集成方案
│   ├── 02-研发规范/         # 编码规范、分支策略、发布流程
│   ├── 03-知识库/           # 业务知识、产品知识、FAQ
│   ├── 04-案例/             # 项目复盘、故障案例、最佳实践
│   └── templates/           # 条目模板
└── .github/                 # Issue / PR 模板
```

## 快速开始

1. 阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 了解共建模型。
2. 从 `docs/templates/知识条目模板.md` 复制模板新建条目。
3. 开 Issue 提案 → 切分支 → 提交 → 发 PR → 评审合并。

## 运行服务

`app/` 为跨平台服务代码，三平台命令一致：

```bash
python manage.py init && python manage.py check && python manage.py serve
```

容器方式：`docker compose -f app/deploy/docker-compose.yml up -d`。部署要点与平台差异见 [跨平台部署手册](docs/03-知识库/跨平台部署手册.md)。

## 共建方式

本项目采用"社区共建模型"：贡献者提案、评审者把关、维护者合并、领域 Owner 负责专业质量。详见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 安全红线

严禁提交客户数据、账号口令、密钥证书、内网地址与生产配置。详见 CONTRIBUTING 第 7 节。

## 许可

本项目为**专有软件**，版权所有，保留一切权利（All Rights Reserved）。源码公开仅为便于评估与学习，不构成开源授权。

1. 未经书面许可，不得复制、修改、分发、公开传播，不得用于商业目的或内部生产部署。
2. 允许为评估与学习目的阅读源码；阅读不构成任何使用授权。
3. 不得移除版权声明与权利标识。
4. 依赖的第三方组件适用其各自许可，不受本条款影响。
5. 如需授权，请联系权利人取得书面许可。

完整条款见 [LICENSE](LICENSE)。
