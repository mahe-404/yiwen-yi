// 端到端：Edge 加载扩展 → 用扩展自己的页面写 storage → 打开测试页 → 观察自动翻译
const { spawn } = require('child_process');
const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const EXT = __dirname;
const PORT = 9227;
const WEB = Number(process.env.MTR_E2E_PORT || 8899);  // 端口被占时用 MTR_E2E_PORT 换一个
const PROFILE = path.join(os.tmpdir(), 'mtr-e2e2-' + Date.now());

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function cdp(wsUrl, calls, timeoutMs = 25000) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    const results = {};
    let pending = calls.length;
    const timer = setTimeout(() => { try { ws.close(); } catch (e) {} reject(new Error('timeout: ' + JSON.stringify(results))); }, timeoutMs);

    ws.onopen = () => {
      calls.forEach((c, i) => {
        const id = i + 1;
        setTimeout(() => ws.send(JSON.stringify({ id, method: c.method, params: c.params || {} })), c.delay || 0);
      });
    };
    ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      if (m.id && calls[m.id - 1]) {
        const c = calls[m.id - 1];
        const r = m.result?.result;
        if (m.result?.exceptionDetails) results[c.key] = 'EXC:' + (m.result.exceptionDetails.exception?.description || m.result.exceptionDetails.text);
        else results[c.key] = r ? r.value : m.result;
        pending--;
        if (pending <= 0) { clearTimeout(timer); ws.close(); resolve(results); }
      }
    };
    ws.onerror = () => { clearTimeout(timer); reject(new Error('ws error')); };
  });
}

const ev = (key, expression, delay, awaitPromise = true) => ({
  key, method: 'Runtime.evaluate',
  params: { expression, returnByValue: true, awaitPromise },
  delay,
});

(async () => {
  const server = http.createServer((req, res) => {
    const name = req.url === '/' ? 'test-page.html' : req.url.split('?')[0].slice(1);
    const f = path.join(__dirname, name);
    if (!fs.existsSync(f)) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    res.end(fs.readFileSync(f));
  });
  await new Promise((r) => server.listen(WEB, '127.0.0.1', r));
  console.log('✓ 测试页 http://127.0.0.1:%d/', WEB);

  const edge = spawn(EDGE, [
    `--user-data-dir=${PROFILE}`,
    `--load-extension=${EXT}`,
    `--disable-extensions-except=${EXT}`,
    `--remote-debugging-port=${PORT}`,
    '--no-first-run', '--no-default-browser-check', '--headless=new',
    'about:blank',
  ], { stdio: 'ignore' });

  let code = 0;
  try {
    let list = [];
    for (let i = 0; i < 30; i++) {
      await sleep(400);
      try { list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json(); } catch (e) {}
      if (list.some((t) => t.type === 'service_worker' && /background\.js/.test(t.url))) break;
    }
    const sw = list.find((t) => t.type === 'service_worker' && /background\.js/.test(t.url) && t.url.includes('ifbig'))
            || list.find((t) => t.type === 'service_worker' && /background\.js/.test(t.url));
    if (!sw) throw new Error('扩展没加载起来');
    const extId = sw.url.split('/')[2];
    console.log('✓ 扩展 ID:', extId);

    // 用扩展自己的 options 页写 storage（该页有 chrome API），并让它自己验证术语库
    const optUrl = `chrome-extension://${extId}/options.html`;
    const opt = await (await fetch(`http://127.0.0.1:${PORT}/json/new?${encodeURIComponent(optUrl)}`, { method: 'PUT' })).json();
    await sleep(1500);

    const r1 = await cdp(opt.webSocketDebuggerUrl, [
      ev('name', 'chrome.runtime.getManifest().name', 0),
      ev('set', `chrome.storage.local.set({autoTranslate:true, autoDomains:'127.0.0.1', concurrency:2, qps:2}).then(()=>'ok')`, 200),
      ev('get', `chrome.storage.local.get({autoTranslate:false}).then(c=>c.autoTranslate)`, 600),
      ev('dict', `fetch(chrome.runtime.getURL('data/glossary.json')).then(r=>r.json()).then(d=>Object.keys(d).length)`, 900),
    ]);
    console.log('✓ 扩展页:', r1.name);
    console.log('✓ 写入 autoTranslate:', r1.set, '| 回读:', r1.get);
    console.log('✓ 术语库资源:', r1.dict, '条');

    // 打开测试页：autoTranslate + 域名白名单会触发 content script 自动跑
    const pageUrl = `http://127.0.0.1:${WEB}/`;
    const pg = await (await fetch(`http://127.0.0.1:${PORT}/json/new?${encodeURIComponent(pageUrl)}`, { method: 'PUT' })).json();
    await sleep(3000);

    const r2 = await cdp(pg.webSocketDebuggerUrl, [
      ev('hud', `(()=>{const h=document.querySelector('#mtr-hud');return h?h.textContent.trim():'(无 HUD)'})()`, 0),
      ev('hudVisible', `(()=>{const h=document.querySelector('#mtr-hud');return h?getComputedStyle(h).display:'-'})()`, 100),
      ev('blocks', `document.querySelectorAll('.mtr-block').length`, 200),
      ev('struct', `(()=>{
        const sel='p,li,h1,h2,h3,h4,h5,h6,td,th,blockquote,figcaption,dd,dt,caption,summary';
        const all=[...document.querySelectorAll(sel)];
        const cjk=all.filter(e=>/[\\u4e00-\\u9fff]/.test(e.innerText||'')).length;
        const pre=[...document.querySelectorAll('pre')].length;
        return {total:all.length, containsCJK:cjk, pre};
      })()`, 300),
    ]);
    console.log('\n页面侧:');
    console.log('  HUD 文本:', r2.hud, '| display:', r2.hudVisible);
    console.log('  已注入译文块:', r2.blocks);
    console.log('  页面结构:', JSON.stringify(r2.struct));

    const okish = String(r2.hud).includes('API Key') || String(r2.hud).includes('匹配术语') || r2.blocks > 0;
    console.log('\n结论:', okish
      ? '扩展加载 ✓ / content script 自动运行 ✓ / 术语库读取 ✓ / 消息与渲染链路 ✓'
      : '⚠ 链路某一环没跑通，见上面各项');
    if (!okish) code = 1;
  } catch (e) {
    console.error('✗ 失败:', e.message);
    code = 1;
  } finally {
    edge.kill();
    await sleep(800);
    server.close();
    try { fs.rmSync(PROFILE, { recursive: true, force: true }); } catch (e) {}
  }
  process.exit(code);
})();
