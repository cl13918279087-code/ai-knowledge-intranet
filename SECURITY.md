# 安全策略

本文件描述通用知识库服务**当前实现**的安全边界。它不是目标，是代码事实；与代码不一致时以代码为准，并请提 Issue。

## 默认拒绝

1. 服务默认要求认证。只有显式设置 `AIKB_AUTH_MODE=permissive` 才会放行匿名请求，且启动时会在日志中打印告警。
2. 未在 `app/src/security_policy.py` 的 `POLICY_RULES` 中登记的端点一律拒绝（`ENDPOINT_NOT_MAPPED`），不会因为"忘了加规则"而变成公开接口。
3. 认证模块加载失败（例如缺少 PyJWT）时进程直接启动失败，不做匿名降级。

## 身份与凭据

1. 密码使用 PBKDF2-HMAC-SHA256，默认 210000 次迭代，每个用户独立盐值；旧版 `salt$sha256` 格式一律拒绝校验。
2. 代码中不内置任何账号。初始管理员密码来自 `AIKB_ADMIN_PASSWORD`；未提供时随机生成并仅在首次启动时打印一次。
3. 令牌签名密钥优先取 `AIKB_JWT_SECRET`，否则在 `$AIKB_HOME/data/jwt_secret` 生成并持久化（权限 0600）；两者都不可用时使用临时密钥，重启后旧令牌失效。

## 授权模型

角色与权限、密级与可见范围均定义在 `security_policy.py`：

1. 角色：`viewer` / `editor` / `admin`
2. 密级：`public` / `internal` / `confidential` / `restricted`
3. 可见上限：viewer→internal，editor→confidential，admin→restricted
4. 上传上限：viewer→public，editor→confidential，admin→restricted；超限上传会被降级并记录，不会静默接受

## 检索过滤

过滤在检索**之前**执行，不是检索后再脱敏：

1. 每个 chunk 入库时写入 `classification`、`acl_roles`、`owner`。
2. 向量检索把可见范围翻译成存储层过滤条件后再查询；无主体时过滤条件为空集，返回零结果。
3. BM25 索引按可见范围分片构建，不再维护全量语料索引。
4. 过滤器不可用（缺少 Qdrant 客户端）时直接报错，不会退化为无过滤检索。

## 文件访问

1. `/api/files/{path}` 只允许访问 `$AIKB_HOME/generated` 与 `$AIKB_HOME/tts`，使用路径包含判断而非字符串前缀判断。
2. 生成文件名若带 `<owner>__` 前缀，则只允许属主本人与管理员读取；不带前缀的历史文件对任意已认证用户可读（待后续统一命名后收紧）。
3. 上传按魔数校验文件类型，扩展名与内容不符即拒绝。

## 审计

1. 拒绝事件与敏感操作写入 `$AIKB_HOME/logs/audit.log`（JSONL），含时间、用户、角色、方法、路径、状态码、拒绝原因、来源 IP。
2. 日志按大小轮转。

## 报告漏洞

请勿在公开 Issue 中提交可利用细节。通过仓库 Issue 提交概要，并说明需要私下沟通的联系方式。
