# 海报工坊 · Poster Agent

面向独立商家和带货达人的电商海报生成工具。一次选品，生成活动封面和分组详情页。支持个人 IP 参考图、多轮局部修改和封面盲评。

**[快速开始](poster-demo/README.md#快速开始)** · [系统架构](poster-demo/README.md#系统架构) · [工作台与接口](poster-demo/docs/guide.md) · [策略发布](poster-demo/docs/strategy.md) · [异步队列](poster-demo/docs/queue.md)

## 从一句需求到一套图

> 周末烧烤专场，突出半壳生蚝免撬壳，画面用海蓝色。

父 Agent 将卖点和配色分别交给相关角色。已指定卖点时跳过市场分析。文案和视觉并行设计，父 Agent 从三个创意中择一，或把修改意见退回对应角色。封面传达活动主题，具体商品和价格留在后续详情页。

修改时可以直接说「第二页的生蚝放大」。系统审核字段变化，只重绘涉及的页面。

## 从哪里读代码

| 目录 | 职责 |
| --- | --- |
| [poster-demo/](poster-demo/) | Python 工作流、FastAPI 接口、任务恢复、评测与 Vue 工作台 |
| [mall-server/](mall-server/) | Java 策略版本、任务幂等、Outbox 投递与 Worker 租约 |
| [db/](db/) | 策略和任务表、可选的商城演示数据 |

### 本地体验

安装 Python 3.12 依赖后，运行 [demo.py](poster-demo/demo.py) 可验证首轮生成和按页修改。离线模式输出设计稿，不调用付费模型。查看可交互工作台还需 Node.js 22.12+。

### 接入商城

这里提供从 [mall](https://github.com/quuuuj/mall) 提取的海报模块，省略其他交易业务和本机启动配置。在 `mall-server` 中执行 `mvn test` 可独立编译和测试模块，需 JDK 17 和 Maven。部署时由宿主 Spring Boot 应用提供启动类、组件扫描、Sa-Token 登录与角色校验、商城数据源及调度支持。将 [poster 包](mall-server/src/main/java/com/qiujie/poster/) 接入宿主时复用已有响应类和枚举，避免重复引入。队列可按需启用。

真实生图需要配置 Java 发布策略与模型服务。示例 SQL 依赖商城基础表，请按指南在开发库执行。仓库只保留 [12 条评测需求](poster-demo/datasets/market-12/questions.json)，商品图、个人照片和历史作品需另行准备。

## 来源

基于 [quuuuj/mall](https://github.com/quuuuj/mall) 扩展并整理，沿用 [GPL-3.0](LICENSE)。海报视觉规则参考来源见 [说明](poster-demo/workflow/skills/ecom/README.md)。
