# price_com · 中转站主流模型与 AI 会员长期价格观察

## 日常维护入口

1. 在 [config/urls.txt](config/urls.txt) 粘贴公开网址，每行一个。兼容 New API 的站点可直接填首页，例如 `https://banxianapi.xyz/`，无需再添加 `/pricing`。
2. 双击 [run_collect.bat](run_collect.bat)，或在项目根目录的 PowerShell 中运行 `python -X utf8 -m pricecom collect --open`，采集全部启用站点并打开看板。
3. 想保存后自动更新，双击 [run_watch.bat](run_watch.bat) 并保持窗口开启。看板已打开时刷新页面查看新结果。
4. 在看板「站点总览」查看各页启停状态与失败原因。未适配时可用 [manual/prices.csv](manual/prices.csv) 补价，详见 [维护说明](manual/README.md)。

**暂停**时在网址前加 `#`，去掉即可恢复。**永久删除**时移除整行，运行前台全量采集，核对清单并输入 `DELETE`。整站历史删除后无法撤销。

一个本地运行的 Python 小工具：定期读取公开页面，把不同中转站的价目整理成统一口径，存进 SQLite 历史库，识别**涨价、降价、上新、下架、重新上架、改名**，并生成一个可直接打开或托管的离线交互看板。看板默认进入**分级比价**：一级按品牌 / 形态 / 时长筛选，二级套餐 / 属性随品牌联动；**成品账号与充值到自有账号分成两个互斥视图**，搜索与筛选全部在柱状图上方。

- 采集的是公开信息，不注册、不登录、不购买、不提交任何凭据，也不绕过人机验证或登录限制。
- 看板是**单个 HTML 文件**，数据内嵌，无 CDN、无外部字体、无脚本依赖，断网也能打开。
- 这些站点属于非官方转售、代充或卡密渠道，价格低不等于安全或可靠；工具只做事实对比，不给出购买推荐。

## 当前快照（2026-12-21，Asia/Shanghai）

| 项目 | 结果 |
| --- | --- |
| 站点 | 9 个：全部正常采集（公开接口均可访问） |
| 按量模型价 | **2 个 API 网关公开可解析**：LaoZhang 183 条模型记录（文本按量 111 条、主流 94 条）；Stariver 39 个模型（文本按量 34 条、图像/按次 5 条）。两站共有 **24 个同名的按量文本模型** 可比价 |
| 账号/会员 | 7 个站点共 162 条在售：成品账号 62 条、充值到自有账号 85 条、形态未识别 15 条。品牌包括 ChatGPT/Codex 62、Gemini 37、Claude 23、Muse AI 14、Grok 12、HeyGen 3、可灵 Kling 3、CapCut 3、Canva 2、Microsoft 2、Notion 1 |
| 店铺 API 充值卡 | 8 条，均为王半仙店铺自己的充值卡，只单独展示面值与售价 |
| 数据来源 | LaoZhang 注册表、Stariver 模型广场公开 API、riseming.me 对应的链动小铺公开店铺 API、16688 侃风/倪风店铺公开 API、xiaocaoai.vip 公开商品 API、四家 haocunai 卡密商城公开 API |
| 变更事件 | 近 7 天 13 条真实变化：例如 Stariver DeepSeek v4 系列涨价（输入/输出/缓存读翻倍）、16688 个别成品号降价与缺货、16688 下架一条/上新一条 Muse 自助卡密；分类规则调整没有产生虚假价格事件 |

**结论要直说：**9 个站都有可用的公开数据入口：Stariver 模型广场（`/api/v1/model-plaza`）、riseming.me 对应的链动小铺公开店铺接口、16688 的倪风（侃风）店铺、xiaocaoai.vip 和四家 haocunai 商城。看板可对 **LaoZhang 和 Stariver 的 24 个同名主流模型做跨站按量价格对比**；账号/会员则在 7 个站点上按「品牌 → 形态 → 时长 → 套餐/属性」做分形态柱状比价。

### 跨站模型价举例（人民币 / 每百万 tokens，按各站公开最低倍率组）

| 模型 | LaoZhang 输入 / 输出 | Stariver 输入 / 输出 | Stariver 相对 LaoZhang |
| --- | --- | --- | --- |
| gpt-6.3-astra | ¥17.28 / ¥86.40 | ¥10.88 / ¥54.40 | 约低 37.0% |
| gpt-6-astra | ¥21.60 / ¥108.00 | ¥13.60 / ¥68.00 | 约低 37.0% |
| claude-opus-5-5 | ¥14.40 / ¥72.00 | ¥8.16 / ¥40.80 | 约低 43.3% |
| claude-sonnet-5 | ¥14.40 / ¥72.00 | ¥4.08 / ¥20.40 | 约低 71.7% |
| claude-opus-5 | ¥36.00 / ¥180.00 | ¥10.20 / ¥51.00 | 约低 71.7% |
| deepseek-v4-pro | ¥12.528 / ¥28.512 | ¥6.283 / ¥18.850 | 输入约低 49.8%、输出约低 33.9% |

> 口径提醒：LaoZhang 展示美元标价 × 最低公开分组倍率，再按配置汇率 7.2 折人民币；Stariver 展示其站内人民币有效价（官方目录美元价 × 公开推荐分组倍率 × 站内汇率 6.8）。两站都只代表**公开可见的最低价组**，你的账号所属分组、Key 类型、阶梯上下文可能不同；低价也不代表稳定或安全。

## 分级筛选与示例结果（本次快照）

首页「分级比价」顶部是全部搜索与筛选条件，下面是当前形态的柱状图。成品账号与充值到自有账号绝不混排；「形态未识别」仅在明细表单列，不强行塞入任一柱状图。快捷预设当前 6 个：

| 预设 | 命中 | 柱状图/速览看到的价格差异 |
| --- | --- | --- |
| ChatGPT/Codex · 成品号 · 一个月 | 5 条 / 5 站 | 王半仙 ¥30、riseming ¥45、zhanghao66 ¥62、AI 一号仓 ¥75、冲击大王 ¥76；王半仙起价最低，起价差约 153.3% |
| ChatGPT/Codex · 充值到自有账号 | 44 条 / 6 站 | 只含自充/代充/兑换（不含成品号），最低为 GO 月卡：冲击大王 ¥32.13、zhanghao66 ¥34、AI 一号仓 ¥37、16688 ¥41.36、xiaocaoai ¥49、王半仙 ¥49.9；Plan 二级可继续筛 Go / Plus / Pro（Go 6、Plus 13、Pro 6） |
| ChatGPT/Codex · 成品账号 | 14 条 / 6 站 | ¥9.6–¥200；最低为 16688 的 `G!P!T-Plus独享30天成品号`（采集时已降价到 ¥9.6），riseming 有多个 ¥33–¥67.5 的 Plus 成品号；另有 4 条 ChatGPT 商品形态未识别，未计入该图 |
| Claude Pro · 自充月卡 | 4 条 / 4 站 | zhanghao66 ¥130、AI 一号仓 ¥141、冲击大王 ¥157.5、王半仙 ¥158.01；成品号不再混进这张图 |
| ChatGPT GO · 自充月卡 | 5 条 / 5 站 | 冲击大王 ¥32.13、zhanghao66 ¥34、AI 一号仓 ¥37、xiaocaoai ¥49、王半仙 ¥49.9 |
| 可灵 Kling · 成品号 · 一个月 | 3 条 / 3 站 | 冲击大王 ¥38.5、AI 一号仓 ¥39、zhanghao66 ¥40（均为 Kling AI Standard 账号 1 个月） |

品牌筛选当前 11 个：ChatGPT / Codex、Claude、Gemini、Grok、Muse AI、可灵 Kling、HeyGen、CapCut、Canva、Notion、Microsoft。选择品牌后，二级筛选才出现，且只列该品牌在当前形态/时长下存在的套餐与属性（例如 OpenAI 成品号一个月只剩 Plus；切到充值到自有账号并选全部时长后出现 Go / Plus / Pro 与 官方/质保/Codex；Claude 只出现 Pro / Max 等自己的套餐）。切换品牌会清空旧品牌的套餐/属性选择。

> 站点随时可能改价、上新下架或改版；上面的数字是本次快照，不是永久值。页面顶部的快照时间和看板「采集状态与口径」会显示每次运行结果。

## 快速开始

环境：Windows + Python 3.10 及以上；需要 `requests`、`PyYAML`。

```powershell
cd D:\code\mycode\github\price_com
python -m pip install -r requirements.txt

# 日常运行只需下面这一行，采集全部启用站点、检测变更并打开看板
python -X utf8 -m pricecom collect --open

# 不采集，只从已有历史库重建看板，并在默认浏览器打开
python -m pricecom build --open
```

生成后直接用浏览器打开 [`dist/index.html`](dist/index.html)。也可以运行 `python -m pricecom collect` 后查看终端打印的站点结果。

## 按模型系列比价

在模型看板先选厂商，再展开「模型系列」。输入 `opus55`、`v41` 或 `gpt62` 可模糊搜索，点选系列后只看该系列。右侧数字是当前站点及主流筛选下的报价条数。用方向键和回车选择，按 Esc 收起。

日期、线路和思考模式后缀归入同一系列。DeepSeek 的 Flash（未注明版本）、V4 Flash 和 V4.1 Flash 分开显示。GPT 的 Luna、Sol、Astra、Terra 按版本归组，仅用于筛选，不代表能力相同。柱状图显示站点，明细和矩阵保留原始模型名称。

## 日常命令

```text
python -m pricecom collect [--site ID]... [--no-build]
    采集所有启用站点（或只采指定站点），写入 SQLite、检测变更、重建看板。

python -m pricecom build [--open]
    只从历史库重建离线看板。

python -m pricecom watch [--interval 6h] [--site ID]... [--max-cycles N]
    前台长期循环：立即采集一次，之后每隔 interval 采一次；单轮出错记录后继续。
    示例：python -m pricecom watch --interval 6h

python -m pricecom status
    查看每个站点最近一次运行状态、最后成功时间、在售条目数。

python -m pricecom changes [--since 7d] [--type price_down] [--limit 50]
    在命令行看变更流水；--since 支持 30m / 24h / 7d / all。
    事件类型：new / price_up / price_down / price_mixed / delisted /
              relisted / renamed / stock_change。
```

通用选项：`--root <目录>` 指定项目根目录（默认是源码所在目录）；`--debug` 出错时打印完整堆栈。

## 长期自动运行

### 保存后自动采集

`python -m pricecom listen` 与 `run_watch.bat` 等效。启动时全量采集，之后每秒检查文件，内容稳定一秒后再处理。网址变更只采集有变化的启用站点，CSV 变更重新采集全部启用站。按 Ctrl+C 停止。监听和定时采集不会批准历史删除。若其他采集正在进行，监听会等待锁释放。

可选登录自启，默认关闭。按 Win+R 打开 `shell:startup`，在该目录创建指向项目中 `run_watch_hidden.vbs` 的快捷方式。下次登录后静默监听，输出写入 `data/listener.log`。删除快捷方式并注销即可停用。需要 Windows Script Host 和可从命令行运行的 Python。前台和后台监听只需开启一个。

## 定期刷新全部价格

### 方式 A：Windows 任务计划程序（推荐）

项目根目录提供了 [`run_collect.bat`](run_collect.bat)，给它传入参数 `--scheduled` 可静默采集，并把输出追加到 `data/logs/collect.log`。在“任务计划程序”里创建基本任务 → 每天固定时间 → 启动程序：

- 程序或脚本：`D:\code\mycode\github\price_com\run_collect.bat`
- 添加参数 `--scheduled`。已有计划也请补上此参数以避免打开浏览器。
- 起始于：`D:\code\mycode\github\price_com`

也可以在命令行创建（按需改时间）：

```powershell
schtasks /Create /TN "pricecom 每日价格采集" /SC DAILY /ST 09:00 /TR "D:\code\mycode\github\price_com\run_collect.bat --scheduled"
```

定时粒度不需要很细：账号小店改价通常按天变化，`watch --interval 6h` 或每天一次足以形成可读走势。每个周期的原始响应都归档到 `data/raw/`，默认保留最近 120 次运行，可在 `config/sites.yaml` 的 `raw_keep_runs` 调整。

### 方式 B：前台循环

```powershell
python -m pricecom watch --interval 6h
```

适合首次观察几天走势；关闭终端即停止。工具不会自动注册系统服务或后台常驻进程，除非你按上面的说明自行添加计划任务。

## 看板里有什么

- **分级比价**（默认首页，图表优先）：
  - 6 个快捷预设（ChatGPT/Codex 成品号一个月、充值到自有账号、成品账号；Claude Pro 自充月卡；ChatGPT GO 自充月卡；可灵 Kling 成品号一个月）；
  - **所有搜索和筛选都在柱状图上方**：自由搜索框、售价/月均折算切换、一级筛选（品牌 / 形态 / 时长）与二级筛选（套餐 / 属性）依次排列；
  - **形态互斥**：`成品账号` 与 `充值到自有账号` 是两个独立视图，绝不混在同一个柱状图或站点速览；无法判定的少部分商品只在明细表单列，不计入任一图；
  - **品牌单选、按数据生成**：当前 11 个品牌及各自计数；计数随形态/时长变化。**选了品牌之后**才出现二级筛选，只列该品牌当前有数据的套餐与属性。例如 OpenAI 成品号一个月只有 Plus；OpenAI 自充全部时长有 Go / Plus / Pro；Claude 自充月卡只有 Pro / Max。切换品牌或形态会清空旧品牌的套餐/属性，时长/属性不再适用时自动回到“全部时长”或移除失效属性；
  - 柱状图：每个柱子是一条匹配商品，颜色代表站点，按售价/月均折算从低到高排列；默认显示最低 14 条，可一键展开全部；图下注明该品牌有多少条「形态未识别」未计入；
  - 右侧「各站价格速览」：每站匹配数量、起价、中位价与最低价商品；起价差只作当前筛选内的标价参考；
  - 下方匹配明细表带品牌/套餐/形态/属性标签，点击柱子或标题打开详情抽屉。
- **模型价格**：
  - 厂商 / 站点 / 搜索筛选，“仅主流模型”可关闭；
  - 人民币 / 美元切换，汇率来自 `config/sites.yaml` 的 `usd_cny_rate`（默认 7.2，手动配置，不是实时汇率）；
  - 输入价 / 输出价条形图（当前筛选下最低的 12 个模型）；
  - 明细表：输入、输出、缓存读写、分组倍率、迷你走势、详情；
  - “比价矩阵”：模型 × 站点，缺数据的格显示 `—` 并标“该站未公开或无此模型”，不以 0 代替；
  - 详情抽屉：有效价与标价对照、全部分组倍率、阶梯价各档、历史折线、来源链接。
- **历史走势**：模型价格走势图（输入/输出两条线），以及可按事件类型、站点、时间范围、关键词筛选的变更流水；账号/充值卡的详情抽屉里也有各自的价格折线。
- **账号明细**：全部 162 条在售商品的纯明细表，可按品牌/站点/套餐/细分形态/搜索筛选、勾选“仅可同类比较”；新增「到账形态」列（成品账号 / 充值到自有账号 / 形态未识别）。原同类组图表已去除，避免与首页分级比价重复。
- **API 充值卡**：各店自有充值卡/额度，只有面值、售价和面值÷售价，独立成区，不与模型价排名。
- **采集状态与口径**：每个站点最近状态卡片、最近运行记录表、四条口径说明、已知限制与风险提示。
- **站点总览**：数据覆盖率说明、5 个指标、9 个站点卡片（状态、业务类型、在售数量、最后成功时间、异常/备注）；一眼看出哪些站点公开了按量模型价。

## 口径

### 1. 按量模型价

- **LaoZhang**：公开模型注册表；`type=text` 且 `billing=usage` 为按量文本模型（111 条），图像/视频/embedding 等 72 条只入库计数。注册表标价为美元/百万 tokens；有效价 = 标价 × 分组倍率，看板取公开分组中倍率最低的一组（平手优先 `default`），保留全部分组。阶梯价模型主表展示第 1 档，详情列出各档；涨跌比较所有档位。
- **Stariver**：公开模型广场 API（`/api/v1/model-plaza`，无需登录）。返回 6 个公开推荐分组、39 个模型，其中 34 个按量文本模型进入模型主表，5 个图像/按次模型计入 `api_other`。Stariver 的 token `pricing` 是官方目录的美元/单 token 价；看板按站点口径计算有效人民币价：`官方美元价 × 分组倍率 × 站内 usd_rate(6.8)`，单位/百万 tokens，例如 gpt-6-astra：$10 × 0.2 × 6.8 = ¥13.60 输入。若同一模型在多个分组出现，取倍率最低的一组；官方参考价与基准标价保留在详情中。Stariver 只提供其“你的价格”单档展示价，不自行推算未展示的阶梯。
- **主流主榜**规则在 `config/catalog.yaml`：厂商白名单（OpenAI、Anthropic、Google、DeepSeek、xAI、Alibaba、Moonshot、Zhipu AI、ByteDance）+ 文本按量模型 + 排除日期快照（如 `-2025-12-11`、`-260628`）和 preview/exp/beta/alpha。**这是便于阅读的筛选规则，不是模型能力排名**；关掉“仅主流模型”可看全部 145 条文本报价（按站点计，去重后 121 个模型）。主流报价 128 条、去重后 104 个模型，两站共有 24 个同名主流模型，可在「模型价格」里用多站点比价矩阵对照，缺失数据的格显示 `—` 而非 0。
- **展示币种**：模型页右上可切换人民币/美元。各站价格保留自己的结算币种（LaoZhang 美元，Stariver 人民币含站内汇率 6.8）；切换展示币种时，非本币价格按配置的 `usd_cny_rate`（默认 7.2）折算，仅用于看板横向对比，不是实际结算汇率。

### 2. 账号 / 会员

- 账号数据来自 7 个站点的公开接口：haocunai 四站；riseming.me 对应的链动小铺店铺（token `WKGX1NT7`，94 个公开 card 商品）；16688 侃风/倪风店铺（`shop=FENGZI`，40 个公开商品）；xiaocaoai.vip（27 个公开商品）。价格均为采集时页面公开标价（人民币）；库存映射为有货/缺货/件数等统一文案，原始字段在归档里。
- **全部 AI/效率品牌**：账号表保留配置中所有明确品牌：ChatGPT/Codex、Claude、Gemini、Grok、Muse AI、可灵 Kling、HeyGen、CapCut、Canva、Notion、Microsoft（共 162 条；另已预留 Cursor、Perplexity、Suno、Midjourney、Adobe、Meta 等规则，出现对应商品自动展示）；纯 Gmail/Outlook 邮箱、Telegram、测试品、教程、接码、KYC/学生认证代办等服务仍归 `service` 或 `other`，不进入品牌行与账号价格图。
- 从标题+分类按关键词提取：品牌、套餐、到账形态、时长、变体；`config/catalog.yaml` 可调。
  - 品牌优先看标题；只有标题没有品牌时，才用分类兜底（例如“学生认证成品号｜认证已过”靠分类「gemini学生认证卡密」识别为 Google）。链动小铺分类名常混写多个品牌，采集时只取第一个 `|` 或 `/` 片段做兜底，展示仍保留原始分类；
  - 套餐/形态/时长/变体**只看标题**（平台交付标签仅作形态辅助）——因为店铺分类常写“GPT（pro额度全体翻倍）”，用分类会把这家的 Plus/GO 商品错判成 Pro；套餐按最早出现的关键词判定（如“GO会员…退款plus”判 GO 而不是末尾营销词 plus）；新增 Business、Standard 等品牌套餐词；
  - **到账形态优先级**：出现 `成品号/成品账号/成品/直登号/普号` → 成品账号（即使标题写“官方直充成品账号”）；没有成品信号但出现直充/代充/充值/自助兑换/兑换卡/卡密/激活链接/卡充/到号等 → 充值到自有账号，其中“卡密自助/兑换卡/激活链接”等记为兑换码卡密，否则记代充直充；没有充值信号但标题是“账号/会员账号” → 成品账号；仍无法判断 → 未识别。xiaocao 的“卡充/自动充值”平台标签只作为辅助信号；
  - “1-3 个月”这类区间时长不折算，宁可不进同类组，也不取端点造成误判；
  - “活满 1 个月”“质保一个月”是留存/售后描述，不当作商品时长；`(充你的号 不是成品号)` 的否定句不会判成品号；
  - 中文数字（一个月、两年等）会换算成月数；
  - “三合一订阅”“接码（未接码/含接码除外）”“KYC 认证”“学生认证/权益帮领”“补差价”“Telegram”等归为服务，不参与账号比价；标题含“成品号/已接码质保首登”的成品号仍归账号。
- **月均折算** = 公开售价 ÷ 可解析时长；只有品牌属于 OpenAI/Claude/Gemini/Grok、套餐/形态可识别、时长明确的才标记“可同类比较”，这个标记仅用于明细表的“仅看可同类比较”勾选项；首页柱状图不依赖该标记，范围由一级/二级筛选直接决定。
- 同类组只是**标题关键词口径一致**：未核验账号来源、质保、区服、独享/共享、是否接码等差异，所以组内价差只说明标价不同，不代表同质同价。
- **关键词标签**：`config/catalog.yaml` 的 `keywords` 仍定义品牌、形态、功能、属性正则，用于明细表标签与抽屉；首页二级筛选的**套餐**来自套餐字段，**属性**来自 `trait` 与 `feature` 标签（如质保、官方、独享、免K/过K、含接码、教育版/K12、学生认证、Codex），并按所选品牌动态过滤。旧的大词云不再展示，避免不同形态/品牌的关键词交叉命中造成混排。
- 店铺 API 充值卡（如“半仙 API 充值卡 · 10 元”）是各店自有额度/卡密；面值从标题解析，面值 ÷ 售价只在同店有意义，**不能当每百万 tokens 折扣，也不是跨店通用余额**。

### 3. 变更判定

- 每个站点第一轮成功采集只建基线，不产生“上新”。
- 后续成功采集：
  - 模型比较有效输入/输出/缓存价与全部阶梯档位；账号/充值卡比较售价与币种；不是简单比较价格文本；
  - 同一站点同一外部 ID 上次在售、本次成功快照缺席 → 下架；再次出现 → 重新上架；重新上架同时改价会同时记录两条事件；
  - 标题变化 → 改名事件；
  - `available` 从真变假（或反之）→ 可售状态事件。
- **失败不算下架**：网络错误、403、需要登录、响应结构异常、空列表都只把本轮运行标为失败，保留上次有效数据与在售状态，并显示最后成功时间；看板超过 36 小时未成功会标“较旧”。
- **存疑不贸然下架**：某站本轮条目数低于上次在售数的 50%，且上次至少 5 条时，本轮标为 `suspect`；已抓到的条目照常更新，但不把缺失条目标成下架。阈值在 `config/sites.yaml`：`suspect_drop_ratio`、`suspect_min_previous`。
- 判断价格数值变化有容差，浮点尾差不产生事件；仅分类/单位因规则调整变化不产生价格事件。

## 配置与扩展

### 采集模板 `config/sites.yaml`

日常增删请使用 [urls.txt](config/urls.txt)。有清单时以清单决定启停，模板负责保留原 ID、专用采集器和参数。新增模板后需在清单中列出对应网址。为已登记的未知站点开发适配器时，沿用待适配清单中的 ID，避免历史分裂。

```yaml
settings:
  usd_cny_rate: 7.2            # 手动展示汇率
  request_timeout_seconds: 25
  retries: 2
  retry_backoff_seconds: 1.5
  site_delay_seconds: 0.8      # 站点之间礼貌间隔
  trust_env: false             # 是否读取系统代理环境变量
  proxy: null                  # 或 "http://127.0.0.1:7890"
  suspect_drop_ratio: 0.5
  suspect_min_previous: 5
  raw_keep_runs: 120
```

每个站点有 `id`、`name`、`homepage`、`adapter`、`enabled`、`description`、`options`；单个站点可在 `options.request` 里覆盖 `proxy`、`trust_env`、`timeout_seconds` 等。

- **同一个卡密系统的另一个分站**：在 `sites:` 下加一项 `adapter: haocunai`、`options.api_url: https://域名/user/api/index/commodity` 即可，无需写代码。
- **已内置的新适配器**（配置里的 `adapter` 名称）：`stariver`（模型广场 API）；`xiaocao`（xiaocaoai.vip 公开商品接口）；`yi16688`（16688 平台店铺，`shop_no: FENGZI`）；`wzyp`（链动小铺公开店铺接口，当前用于 riseming.me 对应的 `shop_token: WKGX1NT7`）。新增同一系统的分店时复制配置并改域名/token/店铺别名即可。
- **新平台**：在 `pricecom/collectors/` 新建适配器（函数签名 `collect(site, ctx) -> CollectResult`），在 `pricecom/collectors/__init__.py` 的 `COLLECTORS` 里登记名字。适配器返回的每条记录至少包含 `external_id`、`name`、`kind`，按类型带 `pricing` 或 `price`/`currency`；可直接复用 `ctx.normalizer.build_listing_offer(...)` 归一账号/充值卡。
- **New API 站点**可直接填首页或 `/pricing`。通用采集器优先复用上次成功的识别方法。首次识别依次尝试商城模板、JSON-LD、内嵌 JSON、重复商品卡片，再尝试同站 `/api/pricing` 和 `/api/status`。按站点显示币种和最低公开分组倍率展示，阶梯价取第一档，不含加速附加费。按次报价归入其他 API，不参加文本主榜。
- **有些站点只在登录后才显示价格**。本工具不保存 Cookie/Token，也不模拟登录。可在 `manual/{site_id}.json` 人工维护已核实的快照后重新 `collect`。格式见 [`manual/README.md`](manual/README.md)。

### 规则：`config/catalog.yaml`

- `api_focus.vendors / vendor_labels / types / exclude_id_patterns`：主流模型白名单、显示名、类型与排除规则。
- `accounts.families / category_family_hints / plans`：品牌正则与分类兜底、套餐词；新增品牌只在 `families` 加一项（`label` 即一级筛选展示名，`pattern` 命中标题或分类）。`plans` 按标题最早出现位置匹配。
- `accounts.hard_finished_pattern / self_topup_pattern / card_pattern / account_only_pattern` 与 `hint_*_tags`：决定 `delivery_mode`（成品账号 / 充值到自有账号 / 未识别）及细分 `form_key`（finished / topup / cdk / other）的规则，是首页两个形态视图互斥的依据。
- `accounts.soft_service_patterns` 与 `account_signal_pattern`：标题里出现“已接码”的成品号仍归账号（有会员/交付信号）；只有“实卡接码”“手机号接码”等纯接码服务、学生认证、邀请协助等才归服务。
- `accounts.duration_context_reject_pattern`（默认在代码中）：跳过“活满 1 个月/质保一个月”等售后描述；区间时长仍不折算。除 `other` 外的已配置品牌都进入账号主集，纯邮箱/未识别品牌归 `other`。
- `keywords` 仍保留用于明细/详情中的标签；首页二级筛选的“属性”取其中的 `trait` 与 `feature` 组，并按所选品牌动态过滤。
- `compare_presets` 现在是结构化列表：每项有 `id`、`label`、`brand`、`mode`（`finished` 或 `self_topup`）、`duration`（`"all"` / `"unknown"` / 月数字符串）、可选 `plan` 与 `attrs`。`compare_presets[0]` 是默认打开的视图。
- 修改规则后，需要再运行一次 `python -m pricecom collect`，已有数据会按新规则更新分类；仅 `build` 不会重新分类历史记录。
- 新增一个未知关键词时，先在看板看这个商品被分到哪类，再在对应列表里加/调整正则。家族品牌优先匹配标题、再匹配分类；套餐取最早出现位置；形态等其余规则按配置顺序取第一个命中。

## 数据布局

```text
price_com/
├─ config/                 sites.yaml、catalog.yaml
├─ pricecom/               Python 包（适配器、归一、SQLite、渲染、CLI）
├─ manual/                 人工快照说明与可选快照文件
├─ tests/                  unittest 测试
├─ run_collect.bat         Windows 计划任务用的一次性采集脚本
├─ requirements.txt / pyproject.toml
├─ data/                   运行生成（已 .gitignore）
│  ├─ price_history.db     SQLite：stations / runs / offers / observations / events
│  ├─ raw/                 每次每站原始响应归档
│  └─ logs/collect.log     计划任务输出日志
└─ dist/index.html         生成的离线看板（已 .gitignore，可自行托管）
```

SQLite 表：

- `runs`：每次运行的状态、时间、条数、错误、统计、元数据与原始文件名；
- `offers`：站点+外部 ID 为唯一键，当前状态（active/delisted）与最新归一快照；
- `observations`：每次运行的完整归一快照（价格、分组、阶梯、库存等），构成历史走势与审计依据；
- `events`：涨价/降价/上新/下架/重新上架/改名/可售变化等流水，含前后值、摘要、详情。

原始响应可能很大（LaoZhang 注册表约 125 KB/次），但它按运行单独归档，不按模型重复存进数据库。

### 发布为静态看板

`dist/index.html` 是自包含单文件，可以放到任何静态托管（GitHub Pages、对象存储、内网 Nginx）。`.gitignore` 默认忽略 `dist/`，若要随 Git 推送，取消忽略或使用 `git add -f dist/index.html`。页面内无任何密钥、账号或请求脚本。

## 测试

```powershell
python -m unittest discover -s tests -v
```

自动化测试覆盖：四类新适配器（Stariver、xiaocao、16688、链动小铺）的解析/币种/分类；模型/账号规则与中文数字时长；时长上下文与“不是成品号”否定句；套餐最早位置判定；品牌标题优先与分类兜底；**到账形态分离（成品号 vs 直充/卡密自充）、可灵与全部新增品牌、分类/标签辅助识别**；关键词提取与示例词预期命中；含“已接码”的成品号与服务区分；分组倍率与阶梯价；适配器解析与分页；JSON-LD/人工快照；涨跌与上新下架/重新上架/改名；失败与存疑保护；价格移除/新增边界；端到端采集（失败隔离 + 幂等 + 渲染 + 内嵌数据解析）。

格式化与语法检查：

```powershell
python -m compileall -q pricecom
```

## 已知限制

- 站点页面和公开接口随时可能改版；结构变化时本轮会明确失败并保留上次数据，需要更新对应适配器。
- 星级/门槛/质保/售后、是否独享、是否官方渠道、是否 K12/教育版等账号细节没有完整建模；同类组只是关键词归类的参考。
- 模型价矩阵目前有 LaoZhang 与 Stariver 两个来源、24 个同名主流模型；两站都只取**公开可见的最低倍率组**：LaoZhang 的数据来自注册表，某些低价分组可能只对特定 Key 开放；Stariver 公开 API 返回的是推荐分组，登录账号可能属于不同分组，实际扣费以各站控制台为准。
- Stariver 站内汇率 6.8 来自其 API；看板切换美元显示时按配置的 `usd_cny_rate=7.2` 反算，因此与 Stariver 自己的美元标价可能有显示差异。LaoZhang 的美元价保持不变；不要把各站列出的官方参考价当成本站实际扣费。
- riseming.me 首页直接请求仍会被 Cloudflare 挑战，本工具通过其商品链接指向的链动小铺公开接口采集同店商品（94 条 card 商品；riseming 页面当时显示 98）。两处商品集合可能略有差异；页面内容若与接口价格长期不一致，应改用浏览器采集或联系店主确认。
- 16688 目前只接入 `FENGZI`（倪风/侃风 AI 源头网）这一家店；16688 还有大量其他店铺，需要按同样方式添加 `shop_no` 与 `category_map`。
- 汇率是配置值，不自动更新（Stariver 站内汇率除外，来自其接口）。
- 工具不会判断站点是否“靠谱”或“安全”，也不会给出购买建议。
