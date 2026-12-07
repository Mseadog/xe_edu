# xe_edu 教育智能客服

Windows项目沿用`xe`的`ai-service/`、`customer-service/`和`frontend/`三个模块。教育业务API与数据库部署在虚拟机`192.168.88.88`的`/root/app/edu`。开发和验收以[教育需求说明](../尚硅谷大模型项目实战之电商小二/1.资料/教育/需求说明.md)为准。

## 当前进度

| 阶段 | 对应需求与验收 | 状态 |
| --- | --- | --- |
| 基线与端口 | 保留原Agent入口、工具、校验器和客服worker。分别核对两个教育库、Redis和教育API的连接。 | 已完成 |
| 教育身份与只读接口 | §3.1、§4.1–4.3。用服务端认证的学员身份查询课程、本人订单和学习进度，区分本人和他人记录。 | 已完成 |
| 教育问答 | §3.1、§3.4、§5.1、§5.4。沿用原Harness实现课程、订单、进度、FAQ和政策工具。普通文本能回答、澄清并承接下文、拒答或转人工。 | 已实现，已用模拟模型验证链路 |
| 多轮办理 | §3.2–3.3、§4.4–4.5、§5.3。保存已收集字段，支持插问、暂停、恢复、取消。确认后凭业务回执返回退款或工单编号。 | 已实现，已在虚拟机核对受理记录及同键重放 |
| 页面与实时反馈 | §5.1–5.3、§6。支持班次和订单卡片，SSE只推真实工具和校验状态，正文通过校验并落库后整条展示。重连回放已有事件。 | 已实现，已验证HTTP事件帧与浏览器展示 |

开发顺序与验收用例见[PLAN.md](PLAN.md)，各节点的代码变更与验证记录见[开发日志](DEVELOPMENT.md)。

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

## 试用阶段2

按上文启动两个后端和前端。学员端选择`161`，打开“客服对话”，输入“查一下ORD0000000534的实付金额”。该订单在演示库中实付2999元。在管理端选择“演示管理员”，打开“运行记录”可查看本次`get_order`参数、返回值和耗时。

输入“我想看学习进度，先列出我报名的班次让我选”，待候选出现后回复“第二个”，将答复与“我的学习”中同一班次的详情对照。在对话最后输入“请帮我转人工”，在管理端切到“演示客服”查看排队会话。

页面询问会使用`ai-service/.env`中的模型配置。默认`EDU_VERIFIER=model`，由配置的主模型选技能并审核答复。AI服务还需配置与教育API相符的`EDU_SERVICE_TOKEN`和`EDU_BASE_URL`。FAQ来自管理员上传的PDF，查到规则时可核对答复中的文件名。

如需离线复核，在`ai-service`目录执行`uv run --frozen python -m unittest discover -s tests -p "test_edu_*.py"`。该命令使用模拟模型响应和模拟业务数据，验证原Agent图及校验器。

## 试用阶段3

重启Windows上的客服服务和AI服务，在学员端选择`161`，进入「客服对话」。客服服务首次启动时在`edu_customer`增量创建`education_tasks`。

1. 输入「订单ORD0000000657里班次737的视频我学了多少？我还想退课」。演示库中该班次有30个视频，播放过8个，已完成3个。回复下的办理面板会显示已收集字段，提示下一项所需信息。
2. 插问「这笔订单实付多少？」。实付为3999元，回复后办理面板继续显示同一项退款任务。提供「时间冲突，周末需要加班，申请退1元」。按页面提示补全字段，核对订单明细657、金额、类型和原因。
3. 在点击「确认办理」前刷新页面，或重启客服进程再刷新。应显示同一张确认卡。点击「取消办理」可以演练取消。点击「确认办理」会在虚拟机演示库创建真实测试申请并显示业务编号。如果页面显示「提交结果待确认」，点击「重查提交结果」按原操作号查询。教育端会保存申请，后续用同一明细重复新建可能提示已有处理中申请。
4. 输入「帮我为这笔订单开退款工单，我想查询申请进度」。选本人申请的编号，核对关联退款编号后确认，页面显示另一个工单编号。办理中也可提出投诉或售后要求，使用「恢复办理」切换回暂存的任务。待办处理完即可点击「新建会话」。

阶段3自动验收使用模拟模型，页面手动对话会使用本机配置的模型。以下定向检查可以重复运行。客服事务测试需要虚拟机PostgreSQL，使用连接级临时表并模拟教育写入。直接在两个服务各自的目录运行。

```powershell
# ai-service
uv run --frozen python -m unittest discover -s tests -p "test_edu_conversation.py"
# customer-service
uv run --frozen python -m pytest -q src/test/test_education_operations.py src/test/test_task_transactions.py
```

## 试用阶段4

按上文启动两个后端和前端。AI向`CUSTOMER_SERVICE_URL`回传工作状态，默认地址为`http://127.0.0.1:8100`。客服和AI使用原有内部令牌。虚拟机沿用现有Compose和数据库。

1. 学员端选择`161`，进入「我的订单」，打开`ORD0000000657`，点击「咨询订单」。核对附上的订单卡，输入「这笔订单实付多少？」并发送。参考实付金额为3999元。「我的学习」中的班次737也有「咨询班次」入口，可以发送同类进度问题。
2. 在浏览器开发者工具的Network中打开路径以`/events`结尾的请求，查看EventStream。一次订单查询可观察到`get_order`开始、结束和答复校验。`progress`帧仅含会话、轮次、步骤、可选工具名及中文标签。最终`message`帧含完整回复和消息ID，刷新后可在`/api/v1/chat/history`中核对相同ID和内容。
3. 在查询期间把浏览器网络短暂设为Offline，再恢复Online。重连接口使用GET并携带`Last-Event-ID`，页面按消息ID合并结果。同一消息的发送POST应只有一次。切换到`162`后可查看新会话订阅，原订阅应关闭。
4. 若要稳定复现重新校验和断线，分别运行下面两组定向检查。第一组使用模拟模型。第二组在本机启动临时HTTP端口，读取实际SSE帧，使用虚拟机PostgreSQL临时表和真实教育只读接口。

```powershell
# ai-service
uv run --frozen python -m unittest discover -s tests -p "test_edu_conversation.py"
# customer-service
uv run --frozen python -m pytest -q src/test/test_chat_stream.py
```
