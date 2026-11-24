# 医学文献翻译器（DeepSeek）

用你自己的 DeepSeek API Key 翻译医学文献，术语库本地匹配、逐段注入，不受任何第三方额度限制。

## 为什么自己做

沉浸式翻译在浏览器里很好用，但翻整篇文献有三个硬限制：

1. **术语库只能往 prompt 里塞固定 200 条**——41,627 条库里，实际生效的永远是那 200 条，命中率取决于运气。
2. **拿不到段落级上下文**——它按 DOM 节点切，PDF 整篇翻时上下文断裂。
3. **重复翻译重复付费**——同一段翻两次算两次钱。

这个工具的做法：

- **按段落实时匹配术语**：每段扫描 41,627 条库，命中多少注入多少（通常 5–20 条），不占固定配额。
- **长术语优先剪枝**：`myocardial infarction` 命中后，内部的 `infarction` 不再重复注入。
- **短词边界校验**：`rat` 不会命中 `rate` / `accurate`，`iron` 不会命中 `environment`；复数（`rats`/`rat's`）单独放行。
- **全大写缩写大小写敏感**：`PCR` / `CT` / `MRI` 只在原样出现时命中。
- **SQLite 缓存**：同一段文本 + 同一术语集 + 同一提示词 → 第二次零成本，中断后重跑自动续传。
- **术语一致性质检**：译完检查每段译文是否真的用上了指定译法，没用上的在报告里列出来。

## 目录

```
translator/
├── 启动.bat        # 双击即用（自动查环境、装依赖、开浏览器）
├── install_ext.py  # 自动安装浏览器扩展
├── server.py       # Flask 后端（进度轮询、结果接口、下载）
├── web/index.html  # 前端（对照视图、术语高亮、报告）
├── terms.py        # 术语索引（AC 自动机 + 边界校验）
├── segment.py      # 切分（txt/md/html/pdf）
├── deepseek.py     # API 客户端（重试/限速/缓存）
├── pipeline.py     # 主流程 + 输出 + 质检
├── cli.py          # 命令行
└── out/            # 输出
```

## 自动安装浏览器扩展

```bat
python cli.py install-extension
```

流程：探测 Chrome / Edge / Brave → 读 `Secure Preferences` 判断装了没 → 关浏览器 →
带 `--load-extension` + `--restore-last-session` 重启 → 复查确认。

```
检测到 Edge
  扩展目录  D:\脚本项目\_imt-research\extension
  当前状态  已安装（ID ifbigkjjgchbogkgmicdbooommfljmkf）
  按 --yes 处理：直接重新加载
  正在关闭浏览器 … 已关闭
  启动浏览器（已加载扩展）…
  结果  已安装（ID ifbigkjjgchbogkgmicdbooommfljmkf）
  ✓ 安装成功
```

**为什么只能这么装**：Chrome / Edge 的扩展注册表在 `Secure Preferences` 里带 HMAC 签名，
手改 JSON 会被判篡改、扩展直接进 corrupted 状态被禁用。`--load-extension` 走的是官方
"开发者模式加载已解压扩展"的同一条代码路径，是唯一可靠的免 UI 方式。

**代价与缓解**：
- 必须重启浏览器（已运行的实例会忽略新参数）—— 用 `--restore-last-session` 把标签页带回来
- 未保存的表单会丢，所以默认会先问一次；`--yes` 跳过询问
- 多 profile 时参数只作用于默认启动的那个 profile

**扩展 ID 会随目录变**：manifest 里没有 `key` 字段时，扩展 ID 是目录绝对路径哈希出来的。
换目录 = 换 ID，旧配置里会留一个指向旧路径的失效条目（不影响使用，`edge://extensions`
里手动删掉即可）。

参数：

| 参数 | 说明 |
|---|---|
| `--yes` / `-y` | 不问直接装（脚本里用） |
| `--browser <名字>` | 只装指定浏览器，如 `--browser chrome` |
| 位置参数 | 扩展目录，默认 `../extension` |

## 用法

### 一、Web 界面（推荐）

双击 `启动.bat`，浏览器自动打开 **http://127.0.0.1:8770**

1. 右上角 ⚙ 填 API Key（存在浏览器 localStorage，只发给本地服务）
2. 左边拖入 `.md/.txt/.html/.pdf`，或直接粘贴文本
3. 点「开始翻译」（或 `Ctrl+Enter`）
4. 完成后三个视图：**对照**（原文灰底、译文白底、术语命中处青色标注，悬停看译法）/ **译文** / **报告**
5. 右上「复制译文」「下载 .md」「下载译文」

选项：模型、并发块数、限速、单块字符上限、**演练模式**（勾上不调 API，用来先验证切分和术语匹配对不对，零成本）。

### 二、命令行

```bat
set DEEPSEEK_API_KEY=sk-xxxxxxxx

python cli.py paper.md
python cli.py paper.pdf -o out\心脏
python cli.py a.md b.txt c.html --workers 6 --qps 5
python cli.py paper.md --dry-run          :: 不花钱，只验证切分与术语匹配
```

参数：

| 参数 | 默认 | 说明 |
|---|---|---|
| `-o` | `translator/out` | 输出目录 |
| `--api-key` | 环境变量 | 也可写进 `config.json` |
| `--model` | `deepseek-flash` | 也可用 `deepseek-v4-pro` |
| `--workers` | 4 | 并发块数 |
| `--qps` | 3 | 每秒请求上限（撞 429 就调低） |
| `--max-chars` | 1600 | 单块最大字符，太长会按句子再切 |
| `--no-cache` | 关 | 禁用缓存 |
| `--dry-run` | 关 | 不调 API，跑通管线 |

## 输出

每篇产出三个文件：

- `xxx.bilingual.md` — 双语对照（原文在引用块，译文在下方）
- `xxx.zh.md` — 纯译文
- `xxx.report.json` — 块数、失败数、缓存命中、术语命中、token 用量、术语未落实警告

## config.json

```json
{
  "api_key": "sk-xxxxxxxx",
  "model": "deepseek-flash",
  "workers": 4,
  "qps": 3,
  "max_chars": 1600,
  "base_url": "https://api.deepseek.com"
}
```

## 已知边界

- PDF 只处理文本层，扫描件（图片型 PDF）需要先 OCR。
- 表格不翻译（原样保留），因为拆成单元格翻译会丢对齐关系。
- 术语核对是**宽松比对**：译文用了同义近译法不会报错，只报"完全没出现"的。

