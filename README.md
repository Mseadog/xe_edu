# xe_edu 教育智能客服

Windows项目沿用`xe`的`ai-service/`、`customer-service/`和`frontend/`三个模块。教育业务API与数据库部署在虚拟机`192.168.88.88`的`/root/app/edu`。开发和验收以[教育需求说明](../尚硅谷大模型项目实战之电商小二/1.资料/教育/需求说明.md)为准。

## 当前进度

| 阶段 | 对应需求与验收 | 状态 |
| --- | --- | --- |
| 基线与端口 | 保留原Agent入口、工具、校验器和客服worker。分别核对两个教育库、Redis和教育API的连接。 | 已完成 |
| 教育身份与只读接口 | §3.1、§4.1–4.3。用服务端认证的学员身份查询课程、本人订单和学习进度，区分本人和他人记录。 | 已完成 |
| 教育问答 | §3.1、§3.4、§5.1、§5.4。沿用原Harness实现课程、订单、进度、FAQ和政策工具。普通文本能回答、澄清并承接下文、拒答或转人工。 | 待开发 |
| 多轮办理 | §3.2–3.3、§4.4–4.5、§5.3。保存已收集字段，支持插问、暂停、恢复、取消。确认后凭业务回执返回退款或工单编号。 | 待开发 |
| 页面与实时反馈 | §5.1–5.3、§6。支持班次和订单卡片，SSE只推真实工具和校验状态，正文通过校验并落库后整条展示。重连回放已有事件。 | 待开发 |

各阶段的开发顺序和验收用例见[PLAN.md](PLAN.md)。当前学员端可直接使用课程、学习和订单页面。下一阶段在原Agent中接入无卡教育问答。

## 目录与调试入口

| 模块 | 入口 | 地址或用途 |
| --- | --- | --- |
| `customer-service/` | `src/app/worker/ai.py` | `127.0.0.1:8100`，管理会话和人工接管，调用AI的`POST /internal/v1/agent/runs` |
| `ai-service/` | `src/app/routers/run.py` → `src/agent/harness/run/execute.py` | `127.0.0.1:8102`，从原Agent执行器进入技能、工具及校验器 |
| `frontend/` | `start.ps1`、`stop.ps1` | 学员端`127.0.0.1:5183`，管理端`127.0.0.1:5184` |
| 虚拟机`/root/app/edu/` | `compose.yaml` | 教育API `8101`，PostgreSQL `55432`，Redis `56379`，MySQL由教育API在容器网络内访问 |

在虚拟机的`/root/app/edu`下运行`docker compose up -d`。Windows上两个后端分别打开终端，在各自服务目录下执行：

```powershell
uv sync --frozen
uv run --frozen python -m src.main
```

每个后端从自己的私有`.env`读取配置。`DATABASE_URL`分别指向`edu_customer`和`edu_ai`。客服还需要教育实例的`REDIS_URL`。两端使用同一组`JWT_SECRET`、`JWT_ALGORITHM`和`INTERNAL_SERVICE_TOKEN`，模型凭据只在AI服务配置。已有数据库继续使用原凭据和数据卷，历史表如需变更，使用增量迁移。

在`frontend/user-frontend`和`frontend/admin-frontend`各执行一次`npm ci`，之后在`frontend`目录下运行`./start.ps1`或`./stop.ps1`管理两个页面。

## 试用阶段1

1. 在`customer-service/.env`设置`DEMO_LOGIN_ENABLED=true`、`API_HOST=127.0.0.1`、`EDU_BASE_URL=http://192.168.88.88:8101`和教育部署对应的`EDU_SERVICE_TOKEN`。演示登录仅在本机开放，令牌有效期为一小时。过期后刷新页面即可重新选择账号。
2. 按上面的命令启动服务。打开学员端`http://127.0.0.1:5183`，可在右上角切换两位演示学员。选择“我的订单”查看实付、支付时间和班次。选择“我的学习”查看考勤、视频、作业、考试。账号来自虚拟机的演示名册。
3. 打开管理端`http://127.0.0.1:5184`。选择“演示客服”查看人工队列，选择“演示管理员”查看运行记录和知识库。在Windows上用`python -m src.main`入口启动两个后端，以便PostgreSQL驱动使用项目配置的事件循环。
4. 各学员的请求只使用服务端签名的身份。在`customer-service`目录执行`uv run --frozen python -m pytest -q src/test/test_education_portal.py`可单独验证登录、过期及订单归属。
