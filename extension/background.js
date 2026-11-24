/* 后台：API 队列 + 限速 + 缓存。
 *
 * content script 通过 long-lived port 连接，发一批块过来，
 * 后台按并发数逐条调用 DeepSeek，结果一条条推回去。
 *
 * 旧版踩过的坑，这里都修了：
 *   1. 页面关闭/还原后任务继续跑，白烧 API 额度 —— 现在 port 断开即中止。
 *   2. 401 被当成可重试错误，重试 3 次才报错 —— 现在鉴权错误立刻失败。
 *   3. 缓存用双段哈希做键，碰撞会把 A 段的译文贴到 B 段 —— 现在命中后校验原文。
 *   4. 缓存满了直接 clear()，冷热一把清 —— 现在是 LRU 淘汰。
 *   5. 每块都 postMessage 一次，端口断了就抛异常冒泡到 Promise.all —— 现在有守卫。
 */

const DEFAULTS = {
  apiKey: '',
  baseUrl: 'https://api.deepseek.com',
  model: 'deepseek-flash',
  concurrency: 4,
  qps: 3,
  glossary: 'full',
  autoTranslate: false,
  autoDomains: '',
};

// 与 translator/deepseek.py 的 SYSTEM_PROMPT 保持一致，两端行为不许漂移
const SYSTEM_PROMPT = `你是一名医学文献翻译专家，服务于中文医学研究者。

翻译规则：
1. 疾病名、药物名、解剖结构、检验指标一律使用国内临床与教材的标准译名，首次出现时可在括号内保留英文原词。
2. 缩写（RCT、HR、CI、PPI、MRI 等）保留英文缩写，不硬译。
3. 统计量、剂量、单位、基因/蛋白符号（如 TP53、IL-6、BRCA1）原样保留，不改写大小写。
4. 不使用口语化表达，不增删原文信息，不"润色"掉限定词——may、suggests、associated with、not statistically significant 必须如实译出。
5. 保留原文的标点层级与句子切分，不要合并或拆分句子。
6. 若原文是标题或列表项，译文也应保持简短的标题/列表形态。
7. 作者姓名、机构名、期刊名、临床试验注册号（NCT 号）保留英文原文，不音译、不意译。
8. 只输出译文本身，不要添加任何解释、注释或"以下是译文"之类的前缀。`;

const RETRYABLE = new Set([408, 429, 500, 502, 503, 504]);
const AUTH_ERRORS = new Set([401, 403]);

// ---------------------------------------------------------------- 配置
async function getConfig() {
  try {
    const got = await chrome.storage.local.get(DEFAULTS);
    return { ...DEFAULTS, ...got };
  } catch (_) {
    return { ...DEFAULTS };
  }
}

// ---------------------------------------------------------------- 缓存（LRU + 原文校验）
const CACHE_MAX = 4000;
const cache = new Map(); // key -> { text, out }

function hashStr(s) {
  let h1 = 0x811c9dc5;
  let h2 = 0x1000193;
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    h1 = ((h1 ^ c) * 16777619) >>> 0;
    h2 = ((h2 + c * 31) * 2654435761) >>> 0;
  }
  return h1.toString(36) + ':' + h2.toString(36);
}

function cacheKey(cfg, text, terms) {
  // terms 是 [[en, zh], ...]，拼字符串比 JSON.stringify 快一截
  let sig = '';
  for (const [a, b] of terms) sig += a + '=' + b + '\u0001';
  return hashStr(cfg.model + '\u0000' + text + '\u0000' + sig);
}

function cacheGet(key, text) {
  const hit = cache.get(key);
  if (!hit) return undefined;
  if (hit.text !== text) return undefined; // 哈希碰撞：宁可当 miss，也不能贴错译文
  cache.delete(key); // 触碰即提升为最新
  cache.set(key, hit);
  return hit.out;
}

function cacheSet(key, text, out) {
  if (cache.size >= CACHE_MAX) {
    // LRU：Map 按插入顺序迭代，第一个就是最久未用的
    const oldest = cache.keys().next().value;
    if (oldest !== undefined) cache.delete(oldest);
  }
  cache.set(key, { text, out });
}

// ---------------------------------------------------------------- 限速
class Limiter {
  constructor(qps) {
    this.interval = qps > 0 ? 1000 / qps : 0;
    this.next = 0;
  }
  async wait() {
    if (!this.interval) return;
    const now = Date.now();
    const t = Math.max(now, this.next);
    this.next = t + this.interval;
    if (t > now) await new Promise((r) => setTimeout(r, t - now));
  }
}

// ---------------------------------------------------------------- API
async function callAPI(cfg, text, terms, signal, retries = 3) {
  const userMsg = terms.length
    ? `【术语表】以下英文术语在本段中必须严格使用其后给出的中文译法，不得改写、不得另译：\n` +
      terms.map(([a, b]) => `${a} = ${b}`).join('\n') +
      `\n\n【原文】\n${text}`
    : text;

  const body = JSON.stringify({
    model: cfg.model,
    messages: [
      { role: 'system', content: SYSTEM_PROMPT },
      { role: 'user', content: userMsg },
    ],
    temperature: 0.2,
    stream: false,
  });

  const url = `${cfg.baseUrl.replace(/\/+$/, '')}/chat/completions`;
  let lastErr = '';

  for (let attempt = 0; attempt < retries; attempt++) {
    if (signal.aborted) throw new Error('已取消');

    // 单次请求硬超时：没有它，一个挂起的连接会让整个任务永远收不到 done，
    // 界面就卡在 "47 / 48" 不动
    let reqSignal;
    try {
      reqSignal = AbortSignal.any
        ? AbortSignal.any([signal, AbortSignal.timeout(90000)])
        : signal;
    } catch (_) {
      reqSignal = signal;
    }

    let res;
    try {
      res = await fetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${cfg.apiKey}`,
        },
        body,
        signal: reqSignal,
      });
    } catch (e) {
      if (signal.aborted) throw new Error('已取消');
      lastErr = e.name === 'TimeoutError' ? '请求超时' : (e.message || String(e));
      await sleep((attempt + 1) * 700, signal);
      continue;
    }

    if (res.ok) {
      let data;
      try {
        data = await res.json();
      } catch (_) {
        throw new Error('响应不是合法 JSON');
      }
      const out = data?.choices?.[0]?.message?.content;
      if (typeof out !== 'string' || !out.trim()) throw new Error('响应内容为空');
      return out.trim();
    }

    // 鉴权失败重试没有意义，直接抛出可读信息
    if (AUTH_ERRORS.has(res.status)) {
      const detail = await res.text().catch(() => '');
      throw new Error(
        res.status === 401
          ? 'API Key 无效或已过期，请到设置里重新填写'
          : `没有访问权限（HTTP ${res.status}）${detail ? '：' + detail.slice(0, 120) : ''}`
      );
    }

    if (RETRYABLE.has(res.status)) {
      lastErr = `HTTP ${res.status}`;
      await sleep((attempt + 1) * 1200, signal);
      continue;
    }

    const detail = await res.text().catch(() => '');
    throw new Error(`HTTP ${res.status}${detail ? '：' + detail.slice(0, 160) : ''}`);
  }

  throw new Error(lastErr || '请求失败');
}

function sleep(ms, signal) {
  return new Promise((resolve) => {
    const t = setTimeout(resolve, ms);
    if (signal) {
      signal.addEventListener('abort', () => {
        clearTimeout(t);
        resolve();
      }, { once: true });
    }
  });
}

// ---------------------------------------------------------------- 端口任务
function safePost(port, msg) {
  try {
    port.postMessage(msg);
    return true;
  } catch (_) {
    return false; // 端口已断开，静默丢弃
  }
}

async function runJob(port, items, cfg, signal) {
  const limiter = new Limiter(cfg.qps);
  const total = items.length;
  let done = 0;
  let failed = 0;
  let cursor = 0; // 用游标代替 queue.shift()（shift 是 O(n)，大页面白费）

  const workers = Math.max(1, Math.min(cfg.concurrency, 12));

  async function worker() {
    for (;;) {
      if (signal.aborted) return;
      const idx = cursor++;
      if (idx >= total) return;
      const item = items[idx];

      const key = cacheKey(cfg, item.text, item.terms);
      const cached = cacheGet(key, item.text);
      if (cached !== undefined) {
        done++;
        if (!safePost(port, { type: 'result', id: item.id, text: cached, cached: true })) return;
        safePost(port, { type: 'progress', done, total, failed });
        continue;
      }

      await limiter.wait();
      if (signal.aborted) return;

      try {
        const out = await callAPI(cfg, item.text, item.terms, signal);
        cacheSet(key, item.text, out);
        done++;
        if (!safePost(port, { type: 'result', id: item.id, text: out, cached: false })) return;
      } catch (e) {
        if (signal.aborted) return;
        failed++;
        done++;
        if (!safePost(port, { type: 'result', id: item.id, error: e.message || String(e) })) return;
      }
      safePost(port, { type: 'progress', done, total, failed });
    }
  }

  await Promise.all(Array.from({ length: workers }, worker));
  if (!signal.aborted) safePost(port, { type: 'done', total, failed });
}

chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== 'mtr') return;

  let controller = null;

  port.onMessage.addListener(async (msg) => {
    if (msg.type === 'cancel') {
      if (controller) controller.abort();
      return;
    }
    if (msg.type !== 'job') return;

    // 同一端口重复提交：先中止上一个任务，避免两拨 worker 抢同一批块
    if (controller) controller.abort();
    controller = new AbortController();
    const signal = controller.signal;

    const cfg = await getConfig();
    if (!cfg.apiKey) {
      safePost(port, { type: 'fatal', error: '还没配置 API Key，点扩展图标进设置' });
      return;
    }

    runJob(port, msg.items || [], cfg, signal).catch((e) => {
      safePost(port, { type: 'fatal', error: e.message || String(e) });
    });
  });

  // 页面关闭 / 还原 / 刷新：立刻停手，别再烧额度
  port.onDisconnect.addListener(() => {
    if (controller) controller.abort();
  });
});

// ---------------------------------------------------------------- 右键菜单
const MENUS = [
  { id: 'mtr-translate-page', title: '翻译这个页面（医文译）', contexts: ['page'] },
  { id: 'mtr-translate-selection', title: '翻译选中内容（医文译）', contexts: ['selection'] },
];

function ensureMenus() {
  // 先清后建：onInstalled 会在更新时重复触发，直接 create 会因 id 重复而报错
  chrome.contextMenus.removeAll(() => {
    for (const m of MENUS) {
      chrome.contextMenus.create(m, () => void chrome.runtime.lastError);
    }
  });
}

chrome.runtime.onInstalled.addListener(ensureMenus);
chrome.runtime.onStartup.addListener(ensureMenus);

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (!tab?.id) return;
  const action = info.menuItemId === 'mtr-translate-selection' ? 'selection' : 'page';
  chrome.tabs.sendMessage(tab.id, { type: 'MTR_ACTION', action }, () => void chrome.runtime.lastError);
});
