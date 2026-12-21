# 海报提示词管理

Java 读取当前生效版本，随请求把完整模板快照传给 Python。Python 把快照绑定到任务，按原来的顺序执行父子 Agent。修改已支持的模板、发布、回滚都可以在线完成。改输出 Schema、添加新工具或新变量仍需发布代码。

普通工作台从 Python 提交任务，Python 经受保护的 Java 内部接口读取发布版。商城封面入口由 Java 直接绑定相同策略。普通工作台不需要商城管理权限。两种入口共用提示词管理，任务存储各自独立。启用 [第二阶段任务队列](./queue.md) 后，商城试点的任务、检查点和作品由 Java 统一写入 MySQL。

## 首次启用

1. 在商城数据库依次执行 [poster_strategy.sql](../../db/poster_strategy.sql) 和 [poster_prompts_v2.sql](../../db/poster_prompts_v2.sql)。第二个脚本只自动升级未修改过的促销、节日初始版本，保留原有历史和手工发布记录。已有自定义版本时请在平台核对差异。目录数据继续使用 [market 测试店](../../db/poster_market.sql) 和本地只读商城连接。
2. 为两个服务配置同一个随机的 `POSTER_SERVICE_TOKEN`，至少 32 个 ASCII 字符，建议随机生成 32 字节并转十六进制。只放在服务进程环境，避免写入脚本、网页、Git 或日志。Java 读取进程环境，Python 也可读本地 .env。
3. 在已配置商城依赖与登录的环境启动 mall-server。仅使用商城封面入口时需在 Java 端设置 `POSTER_MARKET_USERS` 为授权测试账号的数字 ID，多个用逗号隔开。留空时全部拒绝。默认 `POSTER_AGENT_URL=http://127.0.0.1:8821`。管理员接口仍需商城 admin 角色。
4. 在 poster-demo 目录启动 Python。首次验证建议使用独立 SQLite，避免与旧工作台同时写同一个库。下面用 PowerShell 启动模拟模式，前提是已经设置共享凭证。

```powershell
$env:POSTER_MALL_URL = 'http://127.0.0.1:8800'
$env:POSTER_DB = '.local/mall-pilot.sqlite'
$env:POSTER_CATALOG = 'mysql'
$env:POSTER_AGENT_MODE = 'local'
$env:POSTER_IMAGE_MODE = 'trace'
$env:POSTER_VISION_REVIEW = '0'
python -m uvicorn app:app --host 127.0.0.1 --port 8821
```

完整 mall 仓库的 Windows 本地演示可用 PowerShell 7.4+ 运行 `./start-managed.ps1 -Live -Verify` 同时启动两个服务。先在 mall-server 运行 `mvn "-Dtest=PosterStrategyTest" test` 编译并生成依赖清单，确保 8800、8821 空闲，商城依赖、Python 虚拟环境和模型配置可用。脚本仅监听本机，随机生成进程间凭证，使用本地开发配置，关闭 OSS 和成图质检。`-Live` 使用原工作台库并启用付费生成，省略时使用独立模拟库。`-Verify` 仅从 Java 读取模板并在临时库模拟生成和修图，不调用模型。脚本不启动 Vue，前端按 [启动说明](../README.md) 另开终端运行。

进入「开发者中心 → 策略管理」。更改模板后保存为新版本，再设为生效版本。普通生成无需选择策略。通用规则与各活动独立发布和回滚。历史任务续跑使用当时的模板，发起新修图使用当前发布版。旧版未记录完整策略的中断任务不能混用新提示词续跑，需先核实计费状态。

登录商城后，用同一浏览器和相同主机名打开 [综合店工作台](http://127.0.0.1:5186/?shop=market)。不要混用 localhost 和 127.0.0.1。工作台只转发商城登录 Cookie `mall`，服务间令牌由 Java 单独附加。跨机器部署需使用受保护的内部网络和 HTTPS。

需要商城任务时，选择商城原图，关闭个人 IP，点击「提交商城封面任务」。任务记录显示版本、Skill 开关、进度、错误及可用的封面。模拟模式没有图片，接口返回 204。登录失效或服务异常时不会回退到直连生图。普通图集、上传、IP、手工改图与橱窗由 Python 向 Java 请求策略快照。

## 只给节日封面加一条规则

以下 PowerShell 命令针对本地 Java，需在进程环境预先设置管理员的商城登录令牌 `MALL_ADMIN_TOKEN`。它与服务间凭证用途不同。先读当前模板，追加一句话，保存新版本。changes 中每个字段传入完整替换文本，其余字段从基础版本继承。

```powershell
$root = 'http://127.0.0.1:8800/admin/poster'
$headers = @{mall=$env:MALL_ADMIN_TOKEN}
$scene = "$root/scenes/holiday.cover"
$old = (Invoke-RestMethod $scene -Headers $headers).data
$rule = $old.prompts.cover_skill + "`n至少一套构图通过人物与商品的互动表达节日气氛。"
$body = @{scene='holiday.cover';baseVersion=$old.version;changes=@{cover_skill=$rule}} | ConvertTo-Json
$draft = (Invoke-RestMethod "$root/strategies" -Method Post -Headers $headers -ContentType 'application/json;charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))).data
```

此时任务仍使用旧版。发布后用新键提交节日任务，促销仍用自身版本。

```powershell
$body = @{version=$draft.version;revision=$old.revision} | ConvertTo-Json
$live = (Invoke-RestMethod "$scene/active" -Method Put -Headers $headers -ContentType 'application/json' -Body $body).data
```

回滚时提交旧版本号和发布后返回的修订号。409 表示有其他人已经发布，先重新读取并检查变更。

```powershell
$body = @{version=$old.version;revision=$live.revision} | ConvertTo-Json
Invoke-RestMethod "$scene/active" -Method Put -Headers $headers -ContentType 'application/json' -Body $body
```

## 可修改内容

| 键 | 生效位置 |
| --- | --- |
| planning、art_review | 有个性化要求时的需求分配、艺术总监审核 |
| product、market、copy、visual | 四个子 Agent 的角色指令 |
| task_product、task_market、task_copy、task_visual | 四个子 Agent 的业务任务说明 |
| cover_skill | 仅启用 Skill 时加入视觉输入 |
| quality、patch_copy、patch_visual、patch_review | 成图质检、手工修图和自动回改 |
| 通用规则 | 子 Agent 公共要求、卖点、详情 Skill、IP 出镜、图集及单图生图和修图 |
| 校验与评测 | IP 素材入库校验、封面评分、A/B 盲评补充，不支持活动变量 |

每项非空、最多 8000 个字符。活动和通用模板支持 `${poster_type}` 和 `${product_count}`，例如 `为 ${product_count} 款商品设计一张活动封面`。商品事实、用户要求、榜单与上游输出按原流程作为 JSON 数据传递，用户原文不能直接拼进系统指令。结构化输出约束和重试上限仍由 Python 控制。本地规则模拟可验证输入与版本，判断文案或画质需要另行启用真实模型。

## 查重与恢复

- 同一用户和幂等键重复提交原请求返回首次任务。换参数返回 409。响应丢失后在原标签页保持原参数重试，工作台保留原键。
- 新键按商品快照、请求、模型配置和绑定后的模板摘要查重。只改封面 Skill 时，关闭 Skill 的同一请求不会多生成一次。显式重画使用新键和 force=true。
- 任务记录支持续跑失败或中断任务。原策略快照和阶段结果保留在 Python 任务库。生图请求结果未知时禁止自动续跑，先核对实际计费与结果。
- Java 只决定版本并转发。Python 持有任务状态和私有作品，服务间请求携带商城用户标识。试点仍使用单进程任务执行器，同一 SQLite 库只启动一个工作进程。
- 常规回归在 mall-server 目录运行 `mvn "-Dtest=PosterStrategyTest" test`，在 poster-demo 目录运行 `python -m unittest discover -s tests`。Java 的跨服务用例默认跳过，仅用于独立的本地模拟实例，需另设 POSTER_SMOKE_SEED 指向导出的 v1 prompts_json 文件，并使用 18821 端口和相同服务令牌。用例使用综合店商品 50–53 和有效场次 112–115，过期后需换用有效场次。
