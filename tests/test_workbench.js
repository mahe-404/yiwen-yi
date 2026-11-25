// 术语库工作台（file:// 单文件工具）的端到端测试。
//
// 测三件事：单文件能不能独立打开、字面搜索准不准、语义候选（连本地 8770）通不通。
// 用无头 Edge + CDP，因为 file:// 页面没法用普通浏览器工具自动化。
//
// 用法（先让 translator/server.py 在 8770 跑着，语义层要有模型）：
//     node tests/test_workbench.js
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const EDGE_CANDIDATES = [
  'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
];
const EDGE = EDGE_CANDIDATES.find((p) => fs.existsSync(p));
const PAGE = path.resolve(__dirname, '..', 'glossary', '术语库工作台.html');
const PORT = 9233;
const PROFILE = path.join(os.tmpdir(), 'mtr-wb-' + Date.now());

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
function check(name, ok, detail = '') {
  results.push({ name, ok: !!ok });
  console.log(`  ${ok ? '✓' : '✗'} ${name}${ok ? '' : '   ' + detail}`);
}

function cdp(wsUrl, calls, timeoutMs = 30000) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    const out = {};
    let pending = calls.length;
    const timer = setTimeout(() => { try { ws.close(); } catch (e) {} reject(new Error('timeout ' + JSON.stringify(out))); }, timeoutMs);
    ws.onopen = () => calls.forEach((c, i) => setTimeout(() => ws.send(JSON.stringify({ id: i + 1, method: c.method, params: c.params || {} })), c.delay || 0));
    ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      if (m.id && calls[m.id - 1]) {
        const c = calls[m.id - 1];
        const r = m.result?.result;
        out[c.key] = m.result?.exceptionDetails
          ? 'EXC:' + (m.result.exceptionDetails.exception?.description || '').split('\n')[0]
          : (r ? r.value : m.result);
        if (--pending <= 0) { clearTimeout(timer); ws.close(); resolve(out); }
      }
    };
    ws.onerror = () => { clearTimeout(timer); reject(new Error('ws error')); };
  });
}
const ev = (key, expression, delay) => ({ key, method: 'Runtime.evaluate', params: { expression, returnByValue: true, awaitPromise: true }, delay });

(async () => {
  if (!EDGE) { console.error('找不到 Edge/Chrome'); process.exit(2); }
  if (!fs.existsSync(PAGE)) { console.error('找不到工作台文件:', PAGE); process.exit(2); }

  console.log('='.repeat(56));
  console.log('  术语库工作台测试（file:// + 无头 Edge）');
  console.log('='.repeat(56));

  const edge = spawn(EDGE, [
    `--user-data-dir=${PROFILE}`,
    `--remote-debugging-port=${PORT}`,
    '--no-first-run', '--no-default-browser-check', '--headless=new',
    '--allow-file-access-from-files',
    'about:blank',
  ], { stdio: 'ignore' });

  let code = 0;
  try {
    let list = [];
    for (let i = 0; i < 40; i++) {
      await sleep(400);
      try { list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json(); } catch (e) {}
      if (list.length) break;
    }
    const fileUrl = 'file:///' + PAGE.replace(/\\/g, '/').split('/').map(encodeURIComponent).join('/');
    const tab = await (await fetch(`http://127.0.0.1:${PORT}/json/new?${encodeURIComponent(fileUrl)}`, { method: 'PUT' })).json();
    await sleep(2500);

    const r0 = await cdp(tab.webSocketDebuggerUrl, [
      ev('title', 'document.title', 0),
      ev('rows', 'document.querySelectorAll("#rows .row, #rows tr, #rows > *").length', 100),
      ev('stat', '(()=>{const s=document.querySelector("#stats");return s?s.textContent.replace(/\\s+/g," ").slice(0,140):""})()', 200),
      ev('hasQ', '!!document.querySelector("#q")', 250),
      ev('err', 'window.__err || ""', 300),
    ]);

    check('页面打开', String(r0.title).includes('术语库') || String(r0.title).length > 0, String(r0.title));
    check('搜索框存在', r0.hasQ === true);
    check('数据已载入（列表/统计非空）', Number(r0.rows) > 0 || String(r0.stat).length > 5,
      `rows=${r0.rows} stat=${r0.stat}`);
    console.log(`  统计区：${String(r0.stat).slice(0, 100)}`);

    // 字面搜索：英文术语，应命中
    const r1 = await cdp(tab.webSocketDebuggerUrl, [
      ev('set', `(()=>{const q=document.querySelector('#q');q.value='chronic kidney disease';q.dispatchEvent(new Event('input',{bubbles:true}));return q.value})()`, 0),
      ev('rows', 'document.querySelectorAll("#rows > *").length', 900),
      ev('text', '(()=>document.body.textContent.includes("慢性肾脏病"))()', 1100),
      ev('sample', '(()=>{const r=document.querySelector("#rows");return r?r.textContent.replace(/\\s+/g," ").slice(0,220):""})()', 1300),
    ], 20000);
    check('字面搜索有结果', Number(r1.rows) > 0, `rows=${r1.rows}`);
    check('字面结果含「慢性肾脏病」', r1.text === true, String(r1.sample).slice(0, 140));

    // 语义搜索：搜个简称，字面查不到，语义应该给出 ≈ 候选
    const r2 = await cdp(tab.webSocketDebuggerUrl, [
      ev('set', `(()=>{const q=document.querySelector('#q');q.value='心梗';q.dispatchEvent(new Event('input',{bubbles:true}));return q.value})()`, 0),
      ev('sem', `(()=>{const el=[...document.querySelectorAll('*')].find(e=>/语义/.test(e.textContent)&&e.children.length<8);return el?el.textContent.replace(/\\s+/g,' ').slice(0,220):'(无语义区)'})()`, 4000),
      ev('approx', `document.body.textContent.includes('≈')`, 4300),
      ev('bodyMI', `document.body.textContent.includes('心肌梗死')`, 4600),
    ], 30000);
    check('语义候选区出现（含 ≈ 标记）', r2.approx === true, String(r2.sem).slice(0, 120));
    check('语义召回「心梗」→ 心肌梗死', r2.bodyMI === true, String(r2.sem).slice(0, 160));
    console.log(`  语义区：${String(r2.sem).slice(0, 140)}`);

    // 选词 / 导出条数
    const r3 = await cdp(tab.webSocketDebuggerUrl, [
      ev('selbar', '(()=>{const s=document.querySelector("#selbar");return s?getComputedStyle(s).display:"-"} )()', 0),
      ev('exp', '!!document.querySelector("#btnExport")', 100),
    ]);
    check('导出按钮存在', r3.exp === true);

  } catch (e) {
    console.error('  ✗ 执行失败：' + e.message);
    code = 1;
  } finally {
    edge.kill();
    await sleep(500);
    try { fs.rmSync(PROFILE, { recursive: true, force: true }); } catch (e) {}
  }

  const failed = results.filter((r) => !r.ok);
  console.log('\n' + '='.repeat(56));
  console.log(`  共 ${results.length} 项，通过 ${results.length - failed.length}，失败 ${failed.length}`);
  if (failed.length) code = 1;
  process.exit(code);
})();
