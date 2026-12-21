# 工作台使用与接口说明

真实模型调用统一使用 [Java 与 MySQL 的已发布策略](./strategy.md)。仅不带服务凭证的纯本地模拟支持离线运行。服务启动时调用一次 `create_deep_agent`，注册商品分析、市场分析、文案、视觉四个原生子 Agent。首轮、修图和质检回改复用同一张父 Agent 图。启动默认模式无需密钥。

商城试点支持 [Java 任务调度与 RabbitMQ Worker](./queue.md)，默认关闭。

## 提示词管理

[开发者中心](http://127.0.0.1:5186/#developer) → 策略管理。用商城管理员账号登录。选择活动或「通用规则」「校验与评测」，编辑后点击「保存为新版本」，确认后点击「设为生效版本」。新任务使用已发布版本，旧任务续跑沿用原快照。工作台创作记录显示本页使用的活动和通用版本。

个人 IP 露脸要求在「通用规则 → IP 出镜要求」统一修改。角色提示词和图集任务说明按活动管理。IP 入库校验、开发者封面评分和盲评在「校验与评测」修改。模型模式读取失败时停止受理新任务，不回退到本地模板。

## 启动 Vue 工作台

使用 Python 3.12、Node.js 22.12+。以下两个终端都从 `poster-demo` 目录开始。示例显式选择模拟模式，避免已有的 .env 配置触发生成费用。

```powershell
# 终端一，使用安装好项目依赖的虚拟环境
$env:POSTER_CATALOG='fixture'
$env:POSTER_AGENT_MODE='local'
$env:POSTER_IMAGE_MODE='trace'
.venv/Scripts/python.exe -m uvicorn app:app --host 127.0.0.1 --port 8821
```

```powershell
# 终端二，首次运行执行 npm ci
Set-Location web
npm ci
npm run dev
```

打开 [工作台](http://127.0.0.1:5186/) 或 [开发者中心](http://127.0.0.1:5186/#developer)。配置商城目录时默认进入综合店，无商城时可使用 `POSTER_CATALOG=fixture` 的数码店。抖音入口为 `/?shop=douyin`。同一页面切换工作台和开发者中心保留当前草稿。

- 在 Vite 启动前可设置 `POSTER_MALL_URL`、`POSTER_AGENT_URL`，默认分别是 http://127.0.0.1:8800 和 http://127.0.0.1:8821。浏览器使用同源路径，Vite 将 `/portal/poster/tasks` 和 `/admin/poster` 转到 Java。没有 Python 商城转接层，前端不接触服务令牌，也不代理内部接口。
- 普通生成自动使用已发布策略，无需勾选。「提交商城封面任务」是综合店原图封面的单独任务入口，需要同一主机名下的商城登录及店铺权限。任务状态与成图在「任务记录」里查看。策略管理要求商城管理员权限，保存和发布是两步操作。
- 其他工作流仍使用 Python，包括普通图集、修图、个人 IP、商品列表、抖音和本机评测。测试数据集展示 12 条历史需求与封面，可预填当前商城商品，需手动确认生成。批量回放实验尚未接入。
- 在 web 目录执行 `npm run build` 后，`npm run preview` 可在同端口验证构建结果，需先关闭开发服务器。构建后重新启动 FastAPI 也可直接在 8821 使用独立模式，此时不开放 Java 管理与商城任务。不要将本机评测服务代理到公网。
- 运行 `npm test` 可使用本机 Edge 测试页面流程。需运行有综合店数据的 Python 服务，测试自动创建临时模拟商城接口，不会发布真实策略或调用生图。可用 `BROWSER_CHANNEL=chrome` 切换浏览器。

## 开发者封面评测

在本机进入「开发者中心」并点击「封面评测」，或直接打开同一服务的 `/dev/eval`。选中封面后核对输入，点击「开始评测」并确认才发送模型请求。选择 A/B 盲评时，按勾选顺序每两张为一组，每批最多 20 张。可在右上角查看当前浏览器身份的最近 30 个网页评测批次。页面默认排除私有作品，勾选后只额外显示当前身份可访问的私有作品。开发入口仅供本地回环访问，请勿代理到公网。

也可在 `poster-demo` 目录运行 `python -m cover_eval`。该工具只读访问作品库，独立于工作台与生图流程。只选择图集或仅封面模式中已经生成图片的首图。旧单图、详情页和模拟图片不参加评测。

先列出可选作品，使用 `作品ID@版本号` 核对样本。以下命令不调用模型。

```powershell
python -m cover_eval list --shop seafood
python -m cover_eval preview 2390b29c82254bfca7bf5f3ed54575de@1
```

预览显示活动、商品事实、首版个性化要求、历次封面修改及图片哈希。评分时会把封面和需要核验的 IP 参考图原图发给评审服务。只选择允许用于评测的开发样本。默认排除私有作品。已获授权的私有样本可通过环境变量 `POSTER_EVAL_OWNER` 精确限定归属，缺失历史 IP 照片时拒绝评测。归属过滤用于本地开发选样，不能替代用户授权。不要把访客标识或凭证写入仓库。

未单独配置评审模型时，网页与命令行均可复用 `api.deepseek.com` 的 `deepseek-flash` 和 `POSTER_TEXT_KEY`。要单独指定评审服务，请在本地 `.env` 或环境变量中同时配置以下三项。请使用支持图片输入和 JSON 输出的多模态模型，接口兼容 Chat Completions。

| 变量 | 用途 |
| --- | --- |
| `POSTER_EVAL_BASE_URL` | 模型服务根地址，程序在末尾追加 `/chat/completions` |
| `POSTER_EVAL_MODEL` | 多模态评审模型 ID |
| `POSTER_EVAL_KEY` | 评审模型 API 密钥 |

下列 `run` 和 `compare` 会发送数据并可能产生费用。`report` 只读取本地结果。

```powershell
python -m cover_eval run 2390b29c82254bfca7bf5f3ed54575de@1
python -m cover_eval compare "作品甲ID@1" "作品乙ID@1"
python -m cover_eval report "评测批次ID"
```

- `run` 可追加多个样本，每张请求一次。`compare` 每两个相邻样本请求一次，要求商品、活动、用户要求及 IP 参考图相同。随机打乱展示顺序，统计时将 `first` 和 `second` 还原到命令行输入顺序。模型给出的盲评偏好与按分数判定的合格率分别统计。
- 评分标准见 [judge.py](../cover_eval/judge.py)。每项 0–10 分，权重依次为注意力 25%、创意 20%、构图 20%、文案 15%、营销表达 10%、需求遵循 10%。存在明确硬性错误或低于 70 分时返工。其余封面达到 85 分通过，未达到 85 分建议优化。无法核实的细节不扣分。权重和阈值是初始设置，尚未经过人工校准。
- 数据集、输入快照、配置和逐条结果保存在 `.local/evaluation.sqlite`，可用 `POSTER_EVAL_DB` 改路径。快照保存文本和图片哈希，原图仍在作品库中。失败的请求单独记录，不重试、不计入评分。命令返回非零退出码时可按批次 ID 查看已完成的结果。

## 后台任务与断点续跑

同一份 SQLite 数据库只启动一个服务进程。工作台提交任务后可以关闭网页，服务会在后台继续运行。用原浏览器打开同一店铺即可查看进度或结果。「我的作品」提供任务列表和续跑入口。清除浏览器 Cookie 会丢失访客身份。

- 常规生成会复用同一身份下输入、商品资料、原图、个人 IP 版本及模型配置相同的最近任务。「重新生成」可另存新作品。运行中或生图结果未知时不会重复创建同一任务。
- 服务重启后，未完成的普通任务标记为 `INTERRUPTED`，再次提交相同请求或点击「继续任务」即可恢复。明确失败的任务可手动续跑。续跑沿用原选品快照，价格变化后应按新价格重新提交。个人 IP 变更或原作品版本过期会阻止旧任务继续。
- 已保存的子 Agent 输出、父 Agent 审核、各页生图和质检可分别复用。付费生图请求发出前先记录调用状态，超时或重启后无法确定结果时标记为 `UNKNOWN`，需确认可能重复计费才能重试。尚未保存的文本调用可能重做。
- 作品版本和任务成功状态在同一个事务中提交。成功后清除输入快照和检查点内容，保留完成标记。未完成的任务保留原图等恢复数据。没有心跳或跨进程接管机制。

工作台通过 `POST /tasks` 和 `POST /projects/{project}/tasks` 提交生成及修改请求。均需 `Idempotency-Key` 请求头，同一个键对应不同请求会返回 409。主动重画使用新键和 `?force=true`。通过 `GET /tasks?shop=seafood` 查看最近 30 条任务，`GET /tasks/{id}` 查看单条任务，`POST /tasks/{id}/resume` 继续执行。仅在确认重试生图时追加 `?confirm=true`。旧的同步创建、编辑和对照接口不提供任务恢复。

## 营销图集与个人 IP

新版工作台默认生成活动封面和自动分页的商品详情，也可选择仅封面。每次最多选 18 款商品。封面从零张到全部商品图自由选材，不逐个标价。详情按选品顺序分组，每页最多 6 款。真实模式按页面调用生图服务，整套成本会随页数增加。单张旧版项目可继续查看和修订。

在「管理个人 IP」填写名称、介绍和类型，上传 1–12 张本人有权使用的参考图并指定主图。人物 IP 请使用同一个人的单人照，每张只能有一个人，正脸或侧脸清晰可见。多人合照不通过。宠物照片允许多只宠物。封面人物默认清晰露脸，如需背影或局部出镜，可在个性化要求中指定。

图片校验需要 `POSTER_AGENT_MODE=model`、`POSTER_TEXT_MODEL=deepseek-flash`、`POSTER_TEXT_BASE_URL=https://api.deepseek.com`（可带 /v1）和 `POSTER_TEXT_KEY`。保存时将主体类型、图片序号和最长边不超过 1024 像素的 JPEG 缩略图一次发送给 DeepSeek，按量计费。检查类型匹配、主体清晰度和人物照片的单人要求，不核对跨图身份，不生成标签。所有照片通过才写入。任一张未通过、校验服务不可用或结果不完整时，整次保存失败，原档案保持不变。

同类型的已校验档案只检查新增照片，仅编辑介绍、备注或主图不会调用模型。变更类型或首次保存旧版未校验档案时检查全部保留图片和新增图片。浏览旧档案或生成海报不会触发入库校验。

本地 IP 库保存在项目 SQLite，未连接抖音时由浏览器 Cookie 隔离，清除 Cookie 将无法再次访问对应 IP 和关联项目。抖音登录时使用授权身份。删除 IP 会移除库中原图及档案，保留已有项目和成图。视觉设计及父模型审核只接收 IP 档案与备注。真实生图时封面只传入主图、选中的辅助图及商品图，详情仅用对应商品图。可选的远程视觉质检也会收到本页参考图和成图。

接口可在 `/docs` 查看。首次 `POST /ips` 使用 name、kind、description、uploads（图片 data URL 数组）、main（从零开始的主图下标）。更新用 `PUT /ips/{id}` 携带 revision、保留的照片 ID 列表 keep 和新增 uploads，先保留再追加。校验通过后返回 `verified=true`。照片不合格返回 422，提示序号从 1 开始。校验不可用返回 503。管理接口另有 `GET /ips` 与 `DELETE /ips/{id}`。

`POST /projects` 增加 output（album、cover，省略时兼容旧单图 single）及可选 ip_id。返回顶层封面及 details 数组，各页有独立 spec、trace、review 和 image。编辑用 `POST /projects/{id}/edits`，page 从 1 开始，默认第 1 页，反馈中的显式页码优先。可写「首图背景换深蓝，第二张虾仁放大」。未涉及的页面沿用上版成图。图集的 Skill 开关控制封面及详情的视觉原则，旧版单图保留 A/B 对照。

有个性化建议时父 Agent 首先输出 CampaignPlan，按角色分发指令。若已指定具体卖点，跳过榜单和市场分析。没有建议时采用默认计划。商品分析与可选市场分析完成后，文案与视觉并行，视觉一次提交 3 个图集方案，父 Agent 选稿或定向退回。详情图按选定方案的容量分页。未接真实月榜时仅使用示例摘要，演示模式固定选择方案 1。旧版单图流程见下文。

## 抖音达人橱窗

从模型与数据源中选择抖音橱窗，或进入 [抖音授权](http://127.0.0.1:5186/?shop=douyin)。未配置时可点击[体验示例橱窗](http://127.0.0.1:5186/?shop=showcase-demo)，使用仓库中的 5 款零食和示例售价。授权失败或真实橱窗为空时不会自动使用样例。[原商城](http://127.0.0.1:5186/?shop=digital)仍可单独使用。只看商品不会启动模型，点击生成会沿用当前模型计费配置。

应用运营者需先为应用取得 [达人橱窗商品列表](https://buyin.jinritemai.com/developer/service-provider/doc-center?docId=2320) 的 `alliance.kol.store_manage` 权限。达人在工作台点击授权后，服务端按[抖音授权码流程](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/account-permission/)换取[用户令牌](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/account-permission/get-access-token)。应用配置只填在本机被忽略的 `.env`，达人不需要输入密钥。

```dotenv
DOUYIN_CLIENT_KEY=
DOUYIN_CLIENT_SECRET=
DOUYIN_REDIRECT_URI=https://你的应用域名/douyin/callback
```

配置后重启，使用与登记回调相同的 HTTPS 域名打开工作台。反向代理保留 Host，把 X-Forwarded-Proto 设为 https，只信任受控代理。不要记录含授权码的回调查询串。单进程运行，state 有效期 10 分钟，令牌只保存在进程内存，至多 2 小时后、重启或断开后需重新授权。断开只清除本地会话。真实橱窗项目绑定授权用户，素材与设计历史保存在本地 SQLite。商城和示例项目仍为原本的本地演示模式，未提供全站鉴权和计费限制，请勿将此演示服务直接暴露到公网。

橱窗每页 20 项，过滤隐藏商品。选中后按原顺序传入 1–6 个字符串商品 ID，生成前按页复查标题、售价和在架状态。主图由服务端从受支持的抖音图片域名读取，失败可手动上传。商品资料仅使用标题中明示的信息，售价由分转元。没有活动价、店铺名、类目或月榜时不从商城拼接。好物推荐替代原来的秒杀场次，保留新品、品牌、节日。修改和 A/B 对照沿用首版数据，价格变化后请重新生成。

## 表单和子 Agent 契约

| 类型 | 必填业务输入 |
|---|---|
| recommendation 好物推荐 | 橱窗商品 ID |
| promotion 促销 | 活动 ID，由活动确定商品、价格和时间 |
| launch 新品 | 商品 ID、上市日期 |
| brand 品牌 | 商品 ID、品牌主题 |
| holiday 节日 | 商品 ID、节日名称 |

每类均支持一项可空的自由文本个性化要求。实图模式优先使用上传的商品原图，商城模式也可读取仓库 `img/product/` 下的本地商品图。月榜仍为固定示例摘要。

### 旧版单图接口

旧版单图一次选择同店 1–6 款商品。促销按场次选，其他类型按商品选。单品接口继续接受原有的 `campaign_id` 或 `product_id`，多选时改用 `campaign_ids` 或 `product_ids`。例如下方请求中的场次 ID 可从本店 `GET /catalog?shop_id=snacks` 获取。

```json
{
  "brief": {"shop_id":"snacks","poster_type":"promotion","campaign_ids":["101","102","104"]},
  "preference":"周末零食特惠，主推薯片"
}
```

默认商品平级展示，主推要求写入个性化要求。首轮批量查商品、按类目去重查月榜。商品分析、文案、视觉均以商品 ID 为键返回 `products`。价格与名称来自商品快照，按输入顺序绑定到参考图。全局文案不接受多商品统一标价。若上传替换图，`product_images` 顺序须匹配选择列表，每款一张。首轮使用[方舟多图输入](https://docs.volcengine.com/docs/ark/image-generation-api?lang=zh)生成一张图，后续修图使用上一版海报。质检对照全部商品原图。

修图可输入“把薯片放大一点，奶糖移到右边”或“#39 卖点改成清爽一口”。应用按商品 ID 和字段合并，审核意见可定位到 `products.39.size`。若本地规则无法唯一识别简称，优先使用商品卡上的 #ID。多品输出契约见 `GET /schemas` 的 `multi_workers`、`multi_patches`。

## 商城目录

应用检测到 `poster-demo/.local/mall.cnf` 时使用商城 MySQL。可用环境变量 `POSTER_CATALOG=mysql` 强制使用商城，或设置 `POSTER_CATALOG=fixture` 使用独立示例目录。商城连接失败时接口返回 503。

在已初始化的本地 `mall` 库执行 [测试数据脚本](../../db/poster_laptops.sql) 可添加三款笔记本和一场为期七天的联想秒杀。脚本可重复执行，已有场次到期后可在商城新增场次。硬件参数取自 [笔记本数据集](https://github.com/abhinavflac/laptops-specs-dataset/tree/79f2b96d4382598eb31f230e278b01a18b117176)，图片为该仓库网页快照引用的 Smartprix 缩略图。人民币价格、库存、场次为测试数据。

随后执行 [店铺与零食数据脚本](../../db/poster_shops.sql)，创建小周数码铺和阿梨零食铺。脚本给五款零食各添加一个 30 天的测试活动，重复运行不会重复添加有效场次。价格、库存和店铺名用于演示。店铺选择器用于切换演示身份，尚未关联商家登录权限。

本地连接文件采用 MySQL 的 `[client]` 配置，填写 `host`、`port`、`database`、`user` 和 `password`。本仓库 Docker 开发库为 `127.0.0.1:3307/mall`。查询账号需对 `pms_category`、`pms_product`、`pms_product_img`、`sms_seckill_session`、`poster_shop` 和 `poster_shop_product` 有 SELECT 权限。

打开工作台时可在地址末尾加 `?shop=snacks`。商品、场次和图片按店铺查询，首轮提交的 `brief.shop_id` 与 `GET /catalog?shop_id=snacks` 一致。旧项目默认属于 `digital`。设置 `POSTER_TEST_MYSQL=1` 后运行测试可覆盖商品图读取和跨店校验，使用模拟图像工具和临时版本库。

执行 [海鲜店测试数据脚本](../../db/poster_seafood.sql) 后，打开 `?shop=seafood` 可多选小渔港海鲜铺的四款商品。规格、售价、库存与 30 天促销场次均为演示数据。商品示意图取自 [半壳生蚝](https://bigsams.in/product/frozen-half-shell-oysters/)、[去皮鱿鱼筒](https://southernrockseafood.com.my/products/frozen-squid-500g-malaysia)、[黄花鱼](https://myseafoodwholesale.ca/products/yellow-croaker-size-400-500) 和 [虾仁](https://mariskito.com/en/seafood/353-prawn-tails-peeled) 的商品页，未核实商业使用授权。

### 四季鲜选生活馆

在零食店和海鲜店初始化后执行 [综合店测试数据脚本](../../db/poster_market.sql)，打开 `?shop=market`。休闲零食、海鲜水产、新鲜水果、乳制品各 6 款，单次最多混选 18 款。新店复用原两店的 9 张商品图，独立维护商品 ID、库存及 30 天促销场次。规格、价格和库存仅用于测试。

新增示意图来自 [Harris Farm 水果](https://www.harrisfarm.com.au/collections/fruit)、[烟熏巴旦木](https://www.harrisfarm.com.au/products/almonds-smoked-loose-56186)、[扇贝柱](https://myseafoodwholesale.ca/products/scallop)、[巴沙鱼柳](https://myseafoodwholesale.ca/products/basa-fish-fillet) 和 [安佳乳制品](https://www.anchordairy.com/nz/en/products.html)。图片仅用于本地测试，未核实商业使用授权。

### 商品素材

发布包只包含商品数据脚本与样本需求。接入商城时，按 SQL 中的文件名在仓库根目录 `img/product/` 放入有权使用的商品图。历史封面、个人 IP 和原始素材保留在本地。缺少历史封面时，开发者中心只显示需求。

### 子 Agent

| 角色 | 输出字段 | 数据与职能 |
|---|---|---|
| product | selling_points、fact_basis | 查询自家店铺，提供可核对的属性和卖点 |
| market | audience、marketing_angles、evidence_limit | 查询类目月榜摘要，区分市场方向与商品事实 |
| copy | headline、subheading、cta | 把统一方向落实为中文文案 |
| visual | palette、composition、lighting、price_emphasis、aspect_ratio | 给出整图构图、色彩与层次 |

完整 JSON Schema 可在 `GET /schemas` 查看。模型模式从已发布的活动和通用策略读取提示词。仓库里的模板仅用于首次导入、比对和离线模拟。

### Ecom 视觉规则与对照

多商品默认只向首轮视觉子 Agent 提供[场景合影 Skill](../workflow/skills/ecom/shared-scene/SKILL.md)。由视觉 Agent 选择一个消费场景，输出 `layout`、镜头和构图，并按商品 ID 分配实物位置。画面默认采用同一空间，允许自然的透视差与轻微边缘重叠。商家可在个性化要求中指定容器、主推商品或清单版式。单品促销规则仍需手动打开。

未识别到主推或大小要求时，`GroupSceneVisual` 校验三套方案中所有商品的 `size` 为 normal。违反约束时由视觉子 Agent 重试。主推意图目前按关键词判断。模型模式读取 Skill，本地演示模式采用简化的场景方案。修图沿用当前设计，不重复注入。修改 Skill 文件后需重启服务。

- `POST /projects` 省略顶层参数 `use_ecom_skills` 时仅多商品自动开启，显式 false 可关闭。首轮 `trace[0].ecom_rules` 保存实际选中的文本。
- 工作台的「首版海报对照」调用 `POST /projects/{project}/compare`，以项目第 1 版为基准切换开关，复用原图、商品事实、分析结果、方向和文案。只重跑视觉提案和艺术总监选稿，最后生成一张图。对照独立保存，保留质检结果，不自动重绘。历史项目默认视为未使用规则。
- trace 模式可检查最终提示词。live 模式点击对照按钮会调用计费接口。比较成图时注意价签归属、可读性与商品遮挡，模型随机性会影响结果。

## 旧版单图执行流程

首轮复用同一个 Deep Agent。应用查询商品和活动、按类目查询月榜后，调度中间件直接构造同批 `task` 调用，固定阶段不请求父模型分配任务。

1. 商品与市场并行分析，分别读取商品事实和月榜资料。
2. 两份分析都完成后，文案与视觉并行设计，共享原始需求、商品事实和两份分析。视觉一次返回三个 `concepts`，每个包含主题、创意和完整设计。结构校验检查数量及主题、构图文本是否重复，语义差异交给总监判断。
3. 父 Agent 使用 `ArtReview` 评审四份成果。通过时按 1–3 选稿并总结营销方向。退回时只重跑指定角色，带上该角色的上一稿和修改建议。若同时退回分析和设计，仍先更新分析。最多评审三轮，超限不生图、不保存项目。离线模式固定选择第一套，仅验证流程。
4. 代码将选中方案的 design 写入 DesignSpec.visual，保留旧项目和修图格式。所有候选及评审理由记录在 trace。无返工、结构重试和图像质检时，共四次子模型调用、一次父模型评审和一次生图。

每次委派单独创建 `Batch`，保存本阶段输入和结果。父 Agent 只能退回允许修改的角色。跨轮数据从 SQLite 的项目版本读取。修图只向文案和视觉请求增量，保留原有增量审核及成图质检。

四个子 Agent 各自绑定 `ToolStrategy(Pydantic模型, handle_errors=True)`。字段校验失败时，框架把具体错误返回给该子 Agent。若模型只返回普通文本，应用中间件会要求它调用结构化输出工具。每个子任务最多执行 3 轮模型推理，耗尽后返回 HTTP 502，停止本轮后续生图及版本写入。此限制独立于图像质检回改次数和网络重试次数。

### 修图和质检回改

1. 父 Agent 跳过商品和市场分析，同时委派文案、视觉。通过 Deep Agents 的任务配置将输出格式切换为 `CopyPatch` 和 `VisualPatch`。仅提交需要修改的字段，无需修改时提交 `{}`。省略、空值和原值均不覆盖原稿。商品事实、活动和画幅不可通过增量改写。
2. 父 Agent 对照完整原稿、修改意见及两份增量，检查漏改、误改和冲突。模型模式每轮额外发起一次文本模型审核，返回 `PatchReview`。本地模式用规则核对预期字段，无法判断开放式语义。没有匹配到本地字段时，保留设计稿，原始意见仍传给图像模型。
3. 审核驳回时，仅重试 `issues` 指向的角色。子 Agent 会收到上一轮两份增量和自己的审核意见。新提案整体替换该角色的旧提案，另一角色的结果保留，再次共同审核。最多审核 3 轮，超限返回 HTTP 502，保留原版本。需用户澄清时返回 422。
4. 通过后程序合并增量，校验设计稿和价格，再将上一张海报、完整设计稿和修改意见交给图像模型。两份增量都为空时只修画面。运行记录展示每轮增量、审核意见及最终变动字段。完整格式见 `GET /schemas` 的 `workers`、`patches` 和 `patch_review`。

实图质检失败最多自动回改两次，仍失败保留失败状态和轨迹。每次成功提交形成一个版本，内部质检尝试记录在该版本的 trace 中。旧版本修改请求返回 409。

首轮和每次修订都会在生图前核对文案中显式标注的人民币金额。例如活动价为 5999 元时，“到手价4999元”会被退回，项目不会增加版本。自动回改会携带商家的本轮要求和此前的质检反馈。修订时，质检模型同时收到商品原图、修改前的海报和待验收海报。

| 文件 | 职责 |
|---|---|
| workflow/contracts.py | 输入、子 Agent Schema、DesignSpec、CopyPatch、VisualPatch、PatchReview、Review |
| workflow/delegation.py | 复用父 Agent、注册四个子 Agent、限制委派范围和结构化输出重试 |
| workflow/engine.py | 首轮和修订流程、字段合并与有限质检回改 |
| runtime/tasks.py | 任务去重、后台执行、检查点与中断恢复 |
| workflow/workers.py | 各角色提示、模型输出校验及本地演示规则 |
| workflow/imaging.py | 图像调用记录适配器、整图编辑与视觉质检接口 |
| runtime/store.py | SQLite 版本、设计稿、调用轨迹和图像引用 |

## 运行模式

默认 `POSTER_AGENT_MODE=local` 配合 `POSTER_IMAGE_MODE=trace`。父 Agent 仍通过 Deep Agents SDK 委派，本地规则模拟模型决策，图像工具返回一个 mock 引用，质检标为 unverified。修改示例可使用“背景换深蓝，价格放大”“标题改成：周末焕新”。本地规则用于演示约定语句，开放式自然语言解析使用模型模式。

要单独调试真实 Agent：配置 `POSTER_AGENT_MODE=model`、`POSTER_TEXT_MODEL` 和 `POSTER_TEXT_KEY`，保持图像模式为 trace。文本服务需要支持 OpenAI 兼容的 chat completions、工具调用和 JSON 输出。可选 `POSTER_TEXT_BASE_URL` 默认是 OpenAI v1。父级决策及子级生成使用配置的模型，结果由 Pydantic 校验。

应用启动时读取`poster-demo/` 目录下已被 Git 忽略的 `.env`，系统环境变量优先。设置 `POSTER_IMAGE_MODE=live` 后，工作台提交会调用计费的图像服务。`python demo.py` 固定使用离线模拟。`POSTER_IMAGE_MODE=trace` 只关闭图像调用，模型模式下文本推理仍会计费。

DeepSeek 配置示例（密钥填入本地 `POSTER_TEXT_KEY`，图像配置单独保留）

```dotenv
POSTER_AGENT_MODE=model
POSTER_TEXT_BASE_URL=https://api.deepseek.com
POSTER_TEXT_MODEL=deepseek-flash
POSTER_VISION_REVIEW=0
```

父 Agent 与四个子 Agent 共用文本模型。使用 DeepSeek 官方地址时，客户端关闭思考模式以兼容强制工具调用。运行记录的 `text_model` 标明当轮模型。比较视觉规则时，先用当前模型创建首版，再生成对照，避免把模型切换产生的差异归入规则效果。

- 火山方舟使用 `POSTER_IMAGE_PROVIDER=ark`、`POSTER_IMAGE_MODEL=doubao-seedream-5-5-261028` 和 `ARK_API_KEY`。首轮传商品图，后续传上一版海报。调用 `/images/generations`，以 1024×1536 不透明竖版 PNG 输出，保留水印，使用 Base64 返回值保存版本。
- OpenAI 兼容服务使用 `POSTER_IMAGE_PROVIDER=openai`、`POSTER_IMAGE_MODEL` 和 `POSTER_IMAGE_KEY`（可回退到 `OPENAI_API_KEY`）。可选 `POSTER_IMAGE_BASE_URL`。服务需支持 `/images/edits` 的 multipart 上传及 PNG 格式 `b64_json`。

本地模式或 `POSTER_VISION_REVIEW=0` 时成图质检标为 unverified，修图时的增量审核仍执行。自动质检和回改需要配置支持图像输入的模型并开启 `POSTER_AGENT_MODE=model` 和 `POSTER_VISION_REVIEW=1`（模型模式默认值）。启用后会将参考图和成图发送给质检模型，质检失败可能触发额外付费重绘。历史模拟项目需要重新生成首版才能使用真实修图。

## 验证

```powershell
python -m unittest discover -s tests -v
```

接口调试见 [OpenAPI](http://127.0.0.1:8821/docs)。默认仅监听本机，无商户认证。
