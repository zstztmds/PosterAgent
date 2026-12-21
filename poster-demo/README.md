# 海报工坊 · Poster Agent

面向独立商家和带货达人的电商海报工具。选好商品、活动类型和可选的个人 IP，生成一张活动封面，或一套「封面 + 商品详情」。例如，输入「周末烧烤，主打免撬壳」，封面传达活动主题，详情页分组展示生蚝、鱿鱼等商品的规格和价格。后续可单独修改某一页。

[工作台与接口](docs/guide.md) · [提示词管理](docs/strategy.md) · [队列与故障恢复](docs/queue.md) · [12 条评测需求](datasets/market-12/questions.json)

## 快速开始

使用 Python 3.12。首次安装需要联网，安装后可以用内置商品离线演示，无需商城、数据库服务或模型密钥。从仓库根目录运行下面的命令。

```bash
cd poster-demo
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# macOS 或 Linux 改用 source .venv/bin/activate
python -m pip install -r requirements.txt
python demo.py
```

示例生成一套耳机促销设计稿，再把第二页的耳机放大。终端会打印封面文案、修改后的商品尺寸和封面是否沿用。**离线模式只生成方案与调用记录，不生成真实图片。**

### 打开工作台

以下命令用于全新环境。已有本地配置时，先核对 [运行模式](docs/guide.md#运行模式)，避免意外调用付费模型。

```bash
# 终端一，在激活了虚拟环境的 poster-demo 目录
python -m uvicorn app:app --host 127.0.0.1 --port 8821
```

```bash
# 终端二，从仓库根目录开始，使用 Node.js 22.12+
cd poster-demo/web
npm ci
npm run dev
```

打开 [工作台](http://127.0.0.1:5186/) 或 [开发者中心](http://127.0.0.1:5186/#developer)。离线体验请选择内置数码店。开发者中心可以浏览同类、混合商品在促销和节日两种场景下的需求。复用这些选品需要先导入[综合店数据](docs/guide.md#商城目录)。

## 系统架构

```mermaid
flowchart LR
    UI["Vue 工作台"] -->|常规创作| API["Python · FastAPI"]
    API --> Local["SQLite 任务与作品"]
    API --> Agent["Deep Agents 工作流"]
    UI -->|策略管理或商城封面| Java["Java · Spring Boot"]
    API -->|读取发布版| Java
    Java -->|准备商城输入| API
    Java --> DB["MySQL 策略、任务与检查点"]
    Java -->|Outbox 投递| MQ["RabbitMQ"]
    MQ --> Worker["Python Worker"]
    Worker -->|领取、心跳与结果| Java
    Worker --> Agent
    Agent --> Tool["图像生成或模拟记录"]
```

| 入口 | 任务归属 | 适用场景 |
| --- | --- | --- |
| 普通工作台 | Python 接收请求，SQLite 持久化 | 图集、仅封面、个人 IP、按页修图 |
| 商城封面 | Java 绑定策略快照，MySQL 记录任务，RabbitMQ 分发给 Python Worker | 需要商城登录及店铺权限的异步封面任务 |
| 开发者中心 | Java 管理策略，Python 读取样本和评测作品 | 版本发布、独立评分、A/B 盲评 |

真实模型调用需要接入 [Java 发布策略](docs/strategy.md)。单独使用普通工作台无需启动消息队列。商城队列模式还需要 MySQL 8、RabbitMQ 和 Worker。Java 模块依赖商城账号、商品表和鉴权环境。

## 一套图集如何生成

1. **确定需求**　有个性化要求时，父 Agent 将约束分给相关角色。用户明确提供卖点时，跳过市场分析。没有真实榜单时，市场参考使用演示摘要。
2. **分析与设计**　商品分析提取事实，市场分析按需补充卖点。随后文案与视觉并行工作，视觉提交三个候选方案。
3. **审核与出图**　父 Agent 选稿或将意见退回对应角色。封面可选用商品原图和 IP 参考图，详情按商品分组。生图工具按页执行。
4. **增量修改**　根据页码和反馈生成字段补丁，审核后合并并重绘相关页。未涉及的页面沿用原图。同一页重绘仍可能出现视觉差异。

## 代码导航

| 想了解的内容 | 从这里开始 |
| --- | --- |
| HTTP 接口与队列消费 | [app.py](app.py) · [queue_worker.py](queue_worker.py) |
| 父子 Agent、结构化输出、视觉 Skill 与生图 | [workflow/engine.py](workflow/engine.py) · [workflow/](workflow/) |
| 任务去重、检查点、作品存储与策略快照 | [runtime/](runtime/) |
| 商品目录、达人橱窗、个人 IP 与商城适配 | [services/](services/) |
| Vue 工作台与开发者中心、评测静态页 | [web/](web/) · [static/](static/) |
| 评测逻辑与样本 | [cover_eval/](cover_eval/) · [datasets/](datasets/) |
| Java 策略与任务模块、数据库脚本 | [poster/](../mall-server/src/main/java/com/qiujie/poster/) · [db/](../db/) |
| 回归和联调 | [tests/](tests/) · [Java 测试](../mall-server/src/test/java/com/qiujie/poster/) |

在 `poster-demo` 下执行 `python -m unittest discover -s tests`。依赖商城数据的用例默认跳过。前端在 `web` 下执行 `npm run build`。队列故障测试的条件见 [可重复联调](docs/queue.md#可重复联调)。

## 发布范围

代码基于 [mall](https://github.com/quuuuj/mall) 扩展，保留仓库 [LICENSE](../LICENSE)。视觉规则来源见 [Skill 说明](workflow/skills/ecom/README.md)。商品图片、个人 IP、历史作品和评测记录由使用者在本地维护。请勿提交服务令牌、模型密钥、连接配置或本地数据库。演示和评测入口限本机使用。
