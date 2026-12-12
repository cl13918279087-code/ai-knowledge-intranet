# API 契约与版本管理

## 为什么把契约入库

集成方过去只能靠口头约定与阅读源码来对接，端点改了对方不知道。现在 `app/openapi.json` 是**受版本控制的契约**，任何改动都必须与代码同时提交。

## 唯一生成方式

```bash
cd app
python tools/export_openapi.py          # 覆盖 app/openapi.json
python tools/export_openapi.py --check  # 只比对，不一致退出码 1
```

不要手工编辑 `openapi.json`。它是导出产物，手改会在下一次导出时被覆盖，且 CI 会失败。

## CI 门禁

`app-ci.yml` 在六个平台矩阵上都执行两步检查：

1. `pytest tests/test_contract.py` — 契约与安全策略一致性、公开端点白名单、无调试残留端点。
2. `python tools/export_openapi.py --check` — 契约漂移检查。

## 新增或修改端点的完整流程

1. 在 `app/src/routers/` 下实现端点。
2. 在 `app/src/security_policy.py` 的 `POLICY_RULES` 登记策略（不登记即默认拒绝）。
3. 运行 `python tools/export_openapi.py` 更新契约。
4. 补测试，提交时 `app/openapi.json` 与代码同一个 commit。

漏掉第 2 步：请求会被 `SecurityMiddleware` 以 `ENDPOINT_NOT_MAPPED` 拒绝，`test_contract.py` 直接失败。
漏掉第 3 步：CI 的漂移检查失败。

## 版本号规则

1. `app/src/api_server.py` 中的 `FastAPI(version=...)` 是契约版本，改动端点后递增。
2. 破坏性变更（删除端点、修改必填参数、收窄枚举）必须升次版本号并在 `docs/00-治理/变更记录.md` 标注。
3. 纯新增端点可只升修订号。

## 已知限制

1. 契约只覆盖 HTTP 接口，不含前端调用约定与 WebSocket 语义。
2. 响应体中的动态字段（如 `task_id`、时间戳）在契约中只有类型，没有取值约束。
3. 契约不含权限要求。权限以 `security_policy.POLICY_RULES` 为准，两者由 `test_contract.py` 保证不脱节。
