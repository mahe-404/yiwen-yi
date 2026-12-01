# 医文译

用你自己的 DeepSeek API Key 翻译医学文献。术语不走模型的自由发挥 —— 每段发出去之前，
从本地 41,627 条术语库里匹配出的译法会被强制注入提示词。

网页上的文献用浏览器扩展，整篇 PDF / Markdown 用本地 Web UI，查词改词用术语库工作台。
三者共用同一套术语库和同一份 system prompt。

不需要任何第三方订阅额度。

## 为什么自己做

通用翻译插件翻医学文献有三个硬限制：

1. **术语库只能往提示词里塞固定 200 条** —— 四万条的库里，实际生效的永远是那 200 条，命中率看运气。
2. **拿不到段落级上下文** —— 按 DOM 节点切，整篇 PDF 翻译时上下文断裂。
3. **重复翻译重复付费** —— 同一段翻两次算两次钱。

这里的做法：

- **按段落实时匹配**：每段扫描全库，命中多少注入多少（通常 5–20 条），不占固定配额
- **长术语优先剪枝**：`myocardial infarction` 命中后，内部的 `infarction` 不再重复注入
- **短词边界校验**：`rat` 不会命中 `rate` / `accurate`，`iron` 不会命中 `environment`
- **全大写缩写大小写敏感**：`PCR` / `CT` / `MRI` 只在原样出现时命中
- **SQLite 缓存**：同段 + 同术语集 + 同提示词 → 第二次零成本，中断重跑自动续传
- **术语一致性质检**：译完检查每段是否真的用上了指定译法，没用上的列进报告

## 目录

```
├── translator/          翻译引擎（Python）+ 本地 Web UI
│   ├── server.py        Flask 后端（进度轮询、结果、下载、扩展安装）
│   ├── launcher.py      可执行版入口（解析数据目录、起服务、开浏览器）
│   ├── semantic.py      语义召回（bge-m3 ONNX，可选层，失败自动降级）
│   ├── terms.py         术语字面匹配（AC 自动机 + 边界校验）
│   ├── segment.py       切分（txt / md / html / pdf）
│   ├── deepseek.py      API 客户端（重试 / 限速 / 缓存）
│   ├── pipeline.py      主流程 + 输出 + 术语质检
│   ├── install_ext.py   浏览器扩展检测与自动安装
│   └── web/index.html   翻译界面
│
├── extension/           浏览器扩展（Chrome / Edge / Brave，MV3）
├── glossary/            术语库源数据（CSV）+ 术语库工作台（单文件，双击即开）
├── src/                 术语库构建脚本与原始数据（NHC 名词、ICD-10、MeSH）
├── packaging/           图标、版本资源、冒烟测试
├── build-packages.py    一条命令出两个分发包
└── 维护说明.md          改这个项目前先读（踩过的坑都记在里面）
```

模型和向量表不在版本库里（542 MB + 325 MB，可完整重建）：

```bat
cd translator
pip install numpy onnxruntime tokenizers
python setup-models.py            :: 或 --mirror https://hf-mirror.com
```

不跑这一步也能用 —— 语义层自动降级成纯字面匹配，只是搜「心梗」找不到「心肌梗死」。

## 跑起来

### Web UI

```bat
cd translator
set DEEPSEEK_API_KEY=sk-xxxxxxxx
python launcher.py
```

打开 http://127.0.0.1:8770 —— 拖入 `.md` / `.txt` / `.html` / `.pdf`，或直接粘贴。
完成后三个视图：对照（原文灰底、译文白底、术语命中处青色标注）、译文、报告。

勾「演练模式」可以不调 API 先验证切分和术语匹配，零成本。

### 命令行

```bat
python cli.py paper.md
python cli.py paper.pdf -o out\心脏
python cli.py a.md b.txt c.html --workers 6 --qps 5
python cli.py paper.md --dry-run      :: 不花钱，只验证切分与术语匹配
```

参数：`-o` 输出目录 / `--model` / `--workers` 并发 / `--qps` 限速 / `--max-chars` 单块上限 / `--no-cache` / `--dry-run`。

每篇产出三个文件：`xxx.bilingual.md`（双语对照）、`xxx.zh.md`（纯译文）、`xxx.report.json`（块数、失败数、缓存命中、术语命中、token 用量、未落实警告）。

### 浏览器扩展

```bat
python cli.py install-extension
```

探测 Chrome / Edge / Brave → 读 `Secure Preferences` 判断装没装 → 关浏览器 →
带 `--load-extension` 重启（标签页会恢复）→ 复查确认。

之所以只能这么装：浏览器把扩展注册表存在带 HMAC 签名的 `Secure Preferences` 里，
手改 JSON 会被判篡改、扩展直接进 corrupted 状态。`--load-extension` 走的是
「开发者模式加载已解压扩展」的同一条代码路径。

也可以在 Web UI 里点「一键安装」，或在 `chrome://extensions` 手动「加载已解压的扩展程序」。

> 扩展 ID 是目录绝对路径的哈希。换目录解压 = 换 ID，旧配置里会留一条失效条目，
> 不影响使用。

## 术语库

41,627 条，来源：

- 国家卫健委《常用临床医学名词（2023 年版）》全本 —— 39,900 条，31 个临床科室
- 人工整理：基础高频 803 条 + 生物医学基础 575 条 + 药品 353 条 + 通路机制 213 条

清洗规则：

- 同一英文对应多个中文的整组丢弃（丢 2,641 条歧义项）—— 宁可缺，不错译
- 译文比原文长 6 字符以上的丢弃（`iron` 被绑成一长串病名这种）
- 纯病名不挂「通路」后缀（`breast cancer` 曾被译成「乳腺癌通路」）

`glossary/术语库工作台.html` 是单文件工具，双击即开，可查词、挑术语、导入 CSV、导出专用库。

## 语义召回

把查询和 41,627 条术语都编成向量找近义（bge-m3），所以搜「心梗」能命中
`myocardial infarction → 心肌梗死`。

**它不参与自动注入**，只在工作台的搜索框里作为 `≈` 候选参考。原因是医学要求精确对应：
`culture` 在微生物段落是「培养」，语义模型认为它和「文化」很像 —— 错配比不匹配糟得多，
而且悄无声息。

实现要点：双侧索引（英文侧、中文侧各编码一次取最高分）、中文简称表（慢阻肺→慢性阻塞性肺疾病）、
RRF 融合 k=60、任何失败只降级不报错。

> 换模型必须全量重建索引。bge-m3 与 bge-large-zh 的逐行余弦只有 0.0254，
> 不重建时 recall@5 从 0.52 掉到 0.43、PER@10 是 45%，而且不报错。

## 打包

```bat
cd translator
python -m PyInstaller build.spec --noconfirm    :: ① 重建 exe
cd ..
python build-packages.py                        :: ② 铺目录 + 打两个 zip
```

`build-packages.py` 会先检查 exe 是否比源码新，不新就拒绝打包 —— 否则会出现
「源码改完了、zip 里装的是几小时前的旧程序」这种看不出来的事故。
细节见 [维护说明.md](维护说明.md)。

验证：解压 zip 到空目录，双击里面的 exe，然后

```bat
python packaging\smoke-test.py
```

## 已知边界

- **PDF 只处理文本层**，扫描件需先 OCR
- **表格不翻译**（原样保留，拆单元格会丢对齐）
- **扩展只翻文本节点**，图片里的字不翻
- **PDF 内嵌阅读器翻不了**（用 Python 那侧）
- **跨科缩写歧义**：`OCT` 在库里是产科「缩宫素激惹试验」，眼科文献里应是「光学相干断层扫描」。
  程序判断不了，需要按学科裁库
- **语义层认不出领域外术语**：搜「慢阻肺」曾把「肺阻力」排在第 1，所以它只做参考不做决策

## 许可

代码 MIT，见 [LICENSE](LICENSE)。

### 术语数据

`glossary/` 里的术语数据整理自公开的医学名词标准（国家卫健委《常用临床医学名词（2023 年版）》
等），仅用于辅助阅读与翻译参考，**不作为临床诊断、用药或任何医疗决策的依据**。

同一英文对应多个中文的条目已整组丢弃（宁可缺，不错译），但机器整理难免有错漏 ——
拿去用在正式场合前请自行核对。若相关权利方对收录有异议，请开 issue，会立即删除对应数据。

### 第三方组件

- **bge-m3** 语义模型：BAAI 发布，MIT 许可。本仓库不分发权重（542 MB），
  由 `setup-models.py` 从 [Xenova/bge-m3](https://huggingface.co/Xenova/bge-m3) 拉取
  ONNX 量化版（同一许可）。完整版发行包里包含了它，再分发时请保留此说明。
- **NHC / ICD-10 / MeSH** 原始词表（`src/`）：分别来自国家卫健委、WHO、美国国家医学图书馆的公开数据。
- Python 侧依赖 Flask、requests、pypdf、lxml、numpy、onnxruntime、tokenizers；
  浏览器扩展无第三方运行时依赖。各自遵循其原始许可。

