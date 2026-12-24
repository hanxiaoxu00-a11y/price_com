# 网站与价格维护

## 只粘贴网址

打开 [../config/urls.txt](../config/urls.txt)，按下面的格式保存为 UTF-8。示例域名仅展示格式。

```text
https://example.com/pricing
https://example.com/shop
# https://example.org/
```

- 加 `#` 暂停并隐藏该页独有报价，历史保留。取消注释后恢复。只填公开网址，请勿带个人信息、登录凭据或私密查询参数。
- 重复网址合并，忽略片段（井号后内容）。同主机和端口的不同页面归为一站，16688 按店铺区分。商品以站内 ID 去重，专用首页优先，其余按清单顺序。同一商品有不同规格时请用不同 ID。
- 已配置首页使用专用采集器，16688 的 `/shop/店铺号` 可自动匹配。其他新页面尝试读取公开 JSON-LD 商品价格，默认以域名命名。未识别时查看看板和自动生成的 `pending/sites.md`，可将该清单交给开发者补充适配器。暂时的网络错误也会列入，恢复后更新。
- 移除整行后，前台全量采集会列出清理范围。回车保留历史，重新加入网址即可恢复。输入大写 `DELETE` 确认整批清理，无法撤销。仅移除部分页面时清理该页独有商品及其观测、事件，保留站级运行记录和共享归档。移除最后一页时清理整站数据库记录和关联原始归档。手工源文件和日志不自动删除。需要保留历史请先暂停，或在关闭采集后备份 data 目录。

## Excel 补价

用 Excel 打开 [prices.csv](prices.csv)，保留表头，另存为 CSV UTF-8（逗号分隔）。示例仅展示格式。

```csv
网址,商品名称,价格,币种,商品ID,分类,备注
https://example.com/pricing,ChatGPT Plus 成品号 月卡,99,CNY,plus-1,会员,本人核对的公开标价
```

网址必须与清单中的启用页面一致。名称和非负价格必填，币种可填 CNY（默认）或 USD。建议固定商品 ID，留空时按名称识别。自动和人工报价使用相同 ID 时优先自动报价。仅添加已核实的商品，按标题和分类进入原有比价规则。自动采集失败时仍可用人工报价，站点标记存疑，缺失商品不自动判下架。删除 CSV 行后该人工报价退出当前比价。模型输入和输出分项报价可使用下方 JSON 格式。

双击 [run_collect.bat](../run_collect.bat) 运行并打开看板，或双击 [run_watch.bat](../run_watch.bat) 持续监听这两个文件。更多选项见 [主说明](../README.md)。

## 高级用法 · JSON 人工快照

用于暂时无法通过公开接口/页面采集价目的站点。**Stariver、riseming.me、16688 FENGZI 店、xiaocaoai.vip 已改为公开接口适配器，不再需要人工快照**；本说明保留给今后被登录墙或人机验证拦截的新站点，或需要人工补充的少量品类。文件名必须是 `manual/<site_id>.json`，例如 `manual/新站id.json`；站点配置使用 `adapter: probe`，新站 ID 可从待适配清单查看。`probe` 会优先读取人工文件；文件不存在时才尝试公开页面/JSON-LD。

只填写你在站点页面上亲自看到、能说明来源和时间的信息；不要把猜测、示例价或未核实的价格写进来。建议在 `note` 中写来源页面与日期，并在站点改价后同步更新本文件。

## 格式

顶层可以是 `{"offers": [...]}` 或直接是列表。每条记录必须有 `name`，并按 `kind` 二选一：

### 1. 按量模型价 `kind: "api_model"`

```json
{
  "offers": [
    {
      "name": "Claude Sonnet 4.6",
      "kind": "api_model",
      "vendor": "Anthropic",
      "model_id": "claude-sonnet-4-6",
      "currency": "USD",
      "pricing": {
        "input_per_1m": 3,
        "output_per_1m": 15,
        "cache_read_per_1m": 0.3,
        "cache_write_per_1m": 3.75
      },
      "url": "https://example.com/models",
      "note": "2026-12-21 在站内公开模型页看到；已乘适用倍率 1.0"
    }
  ]
}
```

- `currency` 目前必须是 `USD`（按量模型价统一以美元/每百万 tokens 录入，看板再按 `usd_cny_rate` 折人民币）。
- `pricing` 是**最终有效价**（标价 × 倍率后），不是分组倍率，也不是人民币价；`input_per_1m`、`output_per_1m` 必填，缓存价可为 `null` 或省略。
- `vendor` 建议使用注册表拼写（OpenAI、Anthropic、Google、DeepSeek、xAI、Alibaba、Moonshot、Zhipu AI、ByteDance 等），`model_id` 与页面一致（大小写敏感）；是否进入主流榜会按 `config/catalog.yaml` 判断。
- 外部 ID 默认是 `manual:<序号>:<名称>`；改名称会把旧记录视为下架并新建一条，建议始终提供稳定的 `external_id`，例如 `claude-sonnet-4-6`。

### 2. 账号/会员、充值卡、服务

```json
{
  "offers": [
    {
      "external_id": "stariver-plus-monthly",
      "name": "ChatGPT Plus 代充月卡",
      "kind": "account",
      "price": 158,
      "currency": "CNY",
      "category": "账号/会员",
      "stock": "未知",
      "url": "https://example.com/product/xx",
      "note": "2026-12-21 人工核实页面标价"
    },
    {
      "external_id": "stariver-credit-100",
      "name": "API 充值卡 · 100 元",
      "kind": "api_credit",
      "price": 95,
      "currency": "CNY"
    },
    {
      "external_id": "stariver-service",
      "name": "KYC 认证服务",
      "kind": "service",
      "price": 60,
      "currency": "CNY"
    }
  ]
}
```

- `kind` 可取 `account`、`api_credit`、`service`、`other`；`price` 必填，`currency` 默认 CNY。
- `account` 的厂商、套餐、形态、时长仍会按 `config/catalog.yaml` 从标题/分类提取；`api_credit` 的面值从标题里的“N 元”解析；`url` 可选。
- 若某条 `account` 的标题无法被规则识别，可先把 `kind` 设为 `other` 单独展示，再调整规则。

## 使用

```powershell
cd D:\code\mycode\github\price_com
python -m pricecom collect
python -m pricecom build --open
```

人工文件与公开抓取共用同一套历史库与变更检测：修改人工文件里的价格后再 `collect`，会照常产生涨价/降价事件；删除一条会判下架。
