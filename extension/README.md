# 医文译 · 浏览器扩展

把医学文献翻译挂进浏览器：任意英文页面右键一键双语，用你自己的 DeepSeek Key，41,627 条术语在本地匹配并强制注入。

## 装

**Chrome / Edge / Brave（Chromium 内核都行）**

1. 地址栏输入 `chrome://extensions`（Edge 是 `edge://extensions`）
2. 右上角打开 **开发者模式**
3. 点 **加载已解压的扩展程序**
4. 选这个目录：

   ```
   D:\脚本项目\_imt-research\extension
   ```

   或者解压 `医文译-扩展-v0.1.0.zip` 后选解压出来的目录。

5. **回到已经开着的页面按 F5 刷新一下**（新装的扩展不会自动注入到原有标签页，这一步最容易漏）

装好后工具栏会多一个青绿色图标。

## 配

点图标 → 右下「设置 →」，或者在扩展详情页点「扩展程序选项」：

- **API Key**：`sk-...`，在 platform.deepseek.com 生成
- **模型**：`deepseek-flash`（默认）或 `deepseek-v4-pro`
- **术语库**：全库 41,627 条（推荐）/ 精简库 2,260 条（加载更快）
- **自动翻译**：打开 + 填域名白名单（如 `pubmed.ncbi.nlm.nih.gov, nejm.org`），以后打开这些站直接自动翻

## 用

**方式一：点图标 → 「翻译这个页面」**

**方式二：右键菜单**
- 页面任意处右键 →「翻译这个页面」
- 选中一段文字后右键 →「翻译选中内容」

**方式三：自动**（配了白名单的话）

译文以**浅青底、左边框**的形式插在每段原文下方，原文不动。页面右下角有个圆形进度环，显示 `已翻/总数`。

- **鼠标停在译文上**：显示这一段命中了哪些术语、分别用了什么译法
- **图标 →「显示 / 隐藏译文」**：一键切换，方便对照
- **图标 →「还原页面」**：清掉所有译文

## 它比通用翻译插件强在哪

**术语是本地匹配后强制注入的，不是靠模型自觉。**

每段发出去之前，扩展会先扫一遍 41,627 条术语库，把这段里出现的术语连同指定译法一起塞进 prompt：

```
【术语表】以下英文术语在本段中必须严格使用其后给出的中文译法，不得改写、不得另译：
chronic kidney disease = 慢性肾脏病
pembrolizumab = 帕博利珠单抗
overall survival = 总生存
```

所以同一个 `culture` 在微生物段落里是「培养」、在文化段落里是「文化」——由命中的术语决定，不靠模型猜。

匹配规则做了四层防误伤（都在 `lib/terms.js` 里，有单元测试）：

| 规则 | 效果 |
|---|---|
| token 化后查表 | `rat` 不会命中 `rate` / `accurate`；`iron` 不会命中 `environment` |
| 长术语优先剪枝 | 命中 `myocardial infarction` 后，内部的 `infarction` 不再重复注入 |
| 屈折回退（s / d / ies） | `patients`→患者、`rats`→大鼠、`inhibitors`→抑制剂 |
| 回退时校验译文长度比 | 防止 `cases` 被砍成 `cas` 而错绑成「颈动脉支架植入术」 |

性能：术语索引构建 23ms，8000 字符页面匹配约 10ms。

**其他细节**

- 中文段落自动跳过（中文字符占比 > 22%）
- `<pre>` / `<code>` / 输入框 / 视频不碰
- 表格单元格、列表项、标题都能翻
- 同一段不会翻两次；SPA 换页后重新点一次即可
- 译文有内存缓存，同一段短期内重复出现不再请求

## 目录

```
extension/
├── manifest.json        # MV3 配置
├── background.js        # API 队列、限速、缓存、右键菜单
├── content.js           # 收集块、匹配术语、注入译文、进度浮层
├── content.css          # 译文样式（自动适配深色页面）
├── lib/terms.js         # 术语匹配（纯函数，可单测）
├── data/glossary.json   # 全库 41,627 条（2.2 MB）
├── data/glossary-lite.json
├── popup.html/js        # 工具栏面板
├── options.html/js      # 设置页
├── icons/               # 16/48/128
├── build-glossary.js    # 从 glossary/*.csv 重新生成 data/*.json
├── test-terms.js        # 术语匹配单元测试
├── e2e-test.js          # 端到端测试（启动 Edge 加载扩展跑一遍）
├── test-page.html       # 测试页
└── make-icons.py        # 重新生成图标
```

## 改

术语库更新后重新生成：

```bat
node build-glossary.js
```

然后在 `chrome://extensions` 里点扩展的刷新按钮。

跑测试：

```bat
node test-terms.js     :: 术语匹配（41k 库，含误伤检查与性能）
node e2e-test.js       :: 端到端（需要本机有 Edge）
```

`e2e-test.js` 会自己启一个 Edge、加载扩展、打开测试页、写配置、观察自动翻译是否触发，最后打印每一环的结果。

## 已知边界

- **只翻文本节点，不翻图片里的字**（需要 OCR，没做）
- **不做划词悬浮球**（选中翻译走右键菜单）
- **PDF 内嵌阅读器翻不了**（PDF 请用 `translator/` 那个 Python 工具，它支持 PDF）
- 极长页面（>1500 段）建议分批翻，一次性发太多会撞限速
- 短缩写有跨科歧义的残留风险：库里 `OCT` 是产科的「缩宫素激惹试验」，眼科文献里应该是「光学相干断层扫描」。这类需要按学科取舍，扩展侧无法自动判断

## 学术期刊站适配（v0.2.3）

Nature / Lancet / NEJM / ScienceDirect 这类期刊站有两个特殊结构，早期版本在这里全军覆没：

**一、正文容器套段落，嵌套过滤方向写反了。**

`SELECTOR` 里有 `article>div`（兼容某些把正文直接放 div 里的站点）。Nature 的正文是
`<article><div class="c-article-body"><p>…</p></div></article>`，于是 `article>div` 被选成候选块，
而旧版过滤逻辑是"剔除被包含的内层、保留外层"——结果整个正文容器保留、里面每个 `<p>` 全被丢掉。
现象就是：**页头面包屑翻了，正文一个字都没翻**，而且块数固定在 48 不动（48 全是导航和侧栏）。

修法：方向反过来，剔除"包含其他候选"的外层，保留最内层。

```
修复前 48 块 / 术语命中 161 / 正文无译文
修复后 299 块 / 术语命中 515 / 正文完整翻译
```

**二、`offsetParent === null` 不等于不可见。**

期刊站大量用 `content-visibility: auto` 做长文懒渲染，视口外段落的 `offsetParent` 是 `null`。
旧版直接按 null 判定"不可见"丢块。修法：向上检查祖先链，出现 `content-visibility: auto|hidden`
就当可见处理。

**三、注入不能走 `requestAnimationFrame`。**

主线程繁忙时 rAF 会被无限推迟，表现为"进度条在走、译文一段都不出现"。改成同步插入，
48 次 `appendChild` 的重排代价远小于这个风险。

**四、作者姓名不音译。**

`Yajie Zhu` 曾被译成「亚杰·朱」。system prompt 补了一条：作者姓名、机构名、期刊名、NCT 号保留英文原文。

**五、单请求硬超时。**

`fetch` 不设超时，一条挂起的连接会让整个任务永远收不到 `done`，界面卡在 `47 / 48`。
现在用 `AbortSignal.any([signal, AbortSignal.timeout(90000)])`，超时按可重试错误处理。
