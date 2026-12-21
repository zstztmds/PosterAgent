# 商城封面任务队列

商城队列覆盖综合店 market 的原图封面，沿用商城登录和店铺白名单。只有点击「提交商城封面任务」且 Java 启用了队列，才走这条路径。普通工作台与商城任务共用 Java 管理的已发布模板。

## 一次提交

1. 工作台通过同源代理向 Java 提交需求。Java 校验身份、场景、幂等键，读取已发布的策略。
2. 对新请求，Java 调用 FastAPI 的 `/internal/poster/tasks/prepare`。它仅校验需求、读取商城商品和有效场次、冻结原图及模型配置，既不创建 SQLite 任务，也不调用模型。已绑定的幂等键重放时跳过这个过程。因此 Worker 停机不影响接单，新任务仍需 FastAPI 和商品库在线。
3. Java 在短事务内锁定对应的 sys_user 行，二次检查重复请求，再把任务和待投递消息一起写入 MySQL。返回 HTTP 202。已有任务保留首次绑定的快照。
4. Java 扫描待发消息，经 RabbitMQ 默认交换机向专用持久队列发送持久消息。每条只带任务 ID 和执行轮次。收到 Publisher Confirm 且无 Mandatory Return 后标为 SENT。
5. 每个 Python Worker 同时执行一个任务。通过 Java 的内部接口原子领取，成功后才确认消费。重复或过时消息被确认并丢弃。领取结果不确定时关闭连接，由 RabbitMQ 重投。领取后即使进程退出，也能由租约超时检查恢复。
6. Worker 复用既有 Deep Agents 图，从共享检查点恢复。普通业务数据与角色指令仍分开传递。完成时 Java 校验执行权，把成图、设计和执行记录与成功状态一并保存。工作台继续通过原任务接口轮询和预览。

## 三张表

| 表 | 用途 |
| --- | --- |
| poster_task | 任务、幂等键映射、内容指纹、输入和策略快照、执行轮次、租约、最终作品 |
| poster_task_outbox | 每轮一条投递记录，保存发送次数、确认状态、下次重试时间、最近一次错误 |
| poster_checkpoint | 按任务 ID 与节点名保存结构化结果，保留首次保存的执行轮次 |

同一账号下，原键配不同请求返回 409。不同键命中相同输入与有效策略时复用任务，原键与新键都可追溯。关闭 Skill 后只有该规则变化不会重新计费。请求、商品或运行配置变化会改变指纹。显式重画可创建新任务，但同输入正在运行或已有未确认的生图请求时会返回原任务。

## 失败与恢复

| 情况 | 行为 |
| --- | --- |
| 消息未路由、未确认、连接失败 | Java 更新 next_retry_time。初次发送后最多重试 5 次，间隔为 10、20、40、80、160 秒，分别加 0–4 秒抖动 |
| 发送进程失联 | SENDING 占用时间 30 秒，到期后重试。消息可能重复，领取时校验执行轮次 |
| 投递次数耗尽 | 消息标 DEAD。对应任务仍处于该轮 PENDING 时同步标 DEAD。修复后管理员调用 POST /admin/poster/tasks/{id}/redrive，生成新轮次，旧记录保留 |
| Worker 中断、模型短暂不可用或明确限流 | 退避后重新投递，默认最多自动重试 3 次。业务输入、鉴权、余额等明确错误直接失败 |
| 已明确失败 | 用户可在任务记录中续跑，复用原快照和已存节点 |
| 付费生图已经发起，结果未知 | 标 UNKNOWN，禁止自动、手动续跑和同输入强制重画。须先向供应商核对，当前未实现自动对账 |

默认租约 60 秒。独立线程每 10 秒续约，Java 每 5 秒检查过期任务。每次保存节点、开始生图、提交结果都要求任务 ID、Worker ID、执行轮次、运行状态和租约全部有效。已发出的外部请求无法撤销，系统在请求前记录付费标志，只有该节点结果成功保存或服务明确拒绝时才清除。

## 启用

先完成 [商城策略试点配置](./strategy.md)，再在同一商城库执行 [poster_queue.sql](../../db/poster_queue.sql)。需要 MySQL 8、RabbitMQ 和现有商城依赖。此工作区已建好三张表。生产启用前先让第一阶段旧任务结束并核对未确认的生图请求。切换开关不迁移或合并 SQLite 历史记录，两个入口不跨库查重，请勿在任务进行中切换。

| 配置 | 进程 | 默认值或说明 |
| --- | --- | --- |
| POSTER_QUEUE_ENABLED | Java | 默认关闭。设为 true 后接管商城试点任务 |
| POSTER_AGENT_URL | Java | FastAPI 地址，默认 http://127.0.0.1:8821 |
| POSTER_SERVICE_TOKEN | 三端 | 相同的随机服务凭证，至少 32 字符。只放在服务端环境 |
| POSTER_MARKET_USERS | Java | 试点商城用户 ID，逗号分隔 |
| POSTER_MALL_URL | Vite、Worker | Java 服务地址，例如 http://127.0.0.1:8800 |
| POSTER_WORKER_AMQP_URL | Worker | AMQP 连接地址。与 Java 的 spring.rabbitmq 使用同一个 broker、vhost |
| POSTER_QUEUE_NAME | Java、Worker | 默认 mall.poster.v2。不同部署环境请隔离队列 |
| POSTER_POLL_MS | Java | 默认 1000 毫秒 |
| POSTER_LEASE_SECONDS | Java | 默认 60 秒，最短 15 秒 |
| POSTER_TASK_RETRIES | Java | 默认 3，可设 0–10 |

使用受控内网访问内部接口。远程部署使用 HTTPS、AMQPS。Worker 只需访问 Java、RabbitMQ 和所用模型，无需 MySQL 写权限、共享本地文件或挂载作品 SQLite。

首次验证在 FastAPI 和 Worker 两个终端都设置下列模拟参数，避免本地 .env 的真实模型设置生效。

```powershell
$env:POSTER_AGENT_MODE='local'
$env:POSTER_IMAGE_MODE='trace'
$env:POSTER_VISION_REVIEW='0'
$env:POSTER_MALL_URL='http://127.0.0.1:8800'
```

在 poster-demo 目录启动 FastAPI 和一个或多个独立 Worker。使用已安装 requirements.txt 的环境，本机也可用 .venv 下的解释器。

```powershell
# 终端一
.venv/Scripts/python.exe -m uvicorn app:app --host 127.0.0.1 --port 8821
# 终端二，多个 Worker 时每个终端各执行一次
.venv/Scripts/python.exe queue_worker.py
```

按 [前端启动说明](../README.md) 在独立终端启动 Vue 工作台。商城请求由 Vite 直接转到 Java，Python 仅提供内部准备接口和保留的原有业务。

访问 [综合店工作台](http://127.0.0.1:5186/?shop=market)，点击「提交商城封面任务」。模拟任务仅记录设计与调用，无真实图像。真实模式需显式设置 POSTER_WORKER_ALLOW_PAID=1，且 FastAPI 与所有 Worker 的模型配置需一致。此版本把原图和结果存入 MySQL，单次冻结的输入上限 32 MiB，建议 max_allowed_packet 至少 64 MiB。未设置自动清理历史记录。

## 可重复联调

```powershell
# 在 poster-demo 目录运行
.venv/Scripts/python.exe tests/verify_queue.py
```

需要可用的 Docker、Maven、JDK 17+ 与本机综合店只读目录（商品 50、51）。脚本生成临时凭证并启动独立 MySQL 8、RabbitMQ 3.13、Spring 测试服务和 FastAPI，运行结束后清理测试容器。使用模拟模型，测试强制退出的进程是专用的测试 Worker。实际商城登录、付费生图和线上吞吐量不在此测试范围内。
