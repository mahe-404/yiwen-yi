# 测试

分四层，从便宜到贵。前三层不需要真 API Key —— 全部走 `mock_api.py`，它会把每份
prompt 记下来，所以能直接断言「术语到底有没有进 prompt」这种真问题。

## 一条命令

```bat
:: 1. 起假接口（另开一个窗口，保持运行）
python tests\mock_api.py 8899

:: 2. 生成测试素材
python tests\make_fixtures.py

:: 3. 引擎层：术语匹配 / 切分 / 管线 / 缓存 / 重试 / 限速 / 质检
python tests\test_engine.py

:: 4. 接口层（需要服务端，且 config.json 指向 mock）
::    先写 translator\config.json：
::    {"base_url":"http://127.0.0.1:8899/v1","model":"mock-model","api_key":"test","workers":2,"qps":5}
cd translator && python server.py
cd .. && python tests\test_api.py

:: 5. 命令行层
python tests\test_cli.py

:: 6. 扩展：术语匹配单测 + 真实翻译链路（无头 Edge，不碰你的浏览器）
node extension\test-terms.js
node tests\ext-e2e-translate.js

:: 7. 术语库工作台（file://，需要 8770 上的服务提供语义召回）
node tests\test_workbench.js
```

`tests\run_all.py` 会把 1–5 串起来跑（起 mock、写临时 config、起服务、跑完还原）。

## 各层测什么

| 文件 | 覆盖 |
|---|---|
| `test_engine.py` | 术语库 41,969 条；长术语剪枝、短词边界（rat 不命中 rate）、缩写大小写（PCR/pcr）、复数回退；md 代码块与表格不翻、行内代码占位保护；html 跳过 script/style/pre/nav/footer/svg；pdf 抽取；超长段落切分；dry-run 三件套输出；真 HTTP 下的术语注入、缓存命中、并发、QPS 限速、429 重试、500 失败统计、token 累计 |
| `test_api.py` | 首屏与静态资源；`/api/info`；扩展检测；语义召回（中英文查询、CORS、空查询）；翻译任务全流程；三种下载；文件上传；空内容/未知任务等错误分支 |
| `test_cli.py` | 正常翻译、`--dry-run`、`--max-chars/--workers/--qps/--model`、多文件、缺 Key、文件不存在、缓存命中与 `--no-cache`、`install-extension` 参数解析 |
| `ext-e2e-translate.js` | 无头 Edge 加载扩展 → 写配置（Key + baseUrl 指向 mock）→ 打开测试页 → 断言译文注入、库里译法生效、原文保留 |
| `test_workbench.js` | 单文件工作台能独立打开、数据载入、字面搜索、语义 `≈` 候选、导出按钮 |

## 几个容易踩的点

**dry-run 下不要拿 `miss` 判断术语注入。** 演练模式的译文是原文回显，所以
「未落实术语」必然全亮 —— 那是正确行为，不是故障。真正的证据是 `blocks[].terms`
（命中的术语对）和 `report.terms_hit`。

**服务端和 CLI 共用 `translator/.cache.sqlite`。** Windows 上服务在跑时这个文件被锁，
测试里想「清缓存重新跑」会失败。要测冷启动就用一段全新文本，别去删缓存文件。

**e2e 里的扩展 ID 不能只看第一个 service worker。** 同一浏览器里可能还有别的扩展的
worker，打开它的 `options.html` 会落到 `chrome-error://`。`ext-e2e-translate.js` 的做法
是逐个试，能真打开的那个才是。

**`--setup-models` 没有自动化测试。** 它要下 542 MB 再编码 8 分钟，不适合放进回归。
手工验证过：模型文件齐全时会跳过下载直接建索引，缺文件时按 `--mirror` 拉。

**工作台的语义接口硬编码了 `127.0.0.1:8770`。** 用 `医文译.exe --port` 换端口后，
工作台的语义候选会静默消失（字面搜索不受影响）。这是已知局限。
