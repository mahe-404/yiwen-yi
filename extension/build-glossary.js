// 把 glossary 下的 CSV 合并成扩展用的 JSON
// 用法: node build-glossary.js
const fs = require('fs');
const path = require('path');

// 按本文件位置推目录，别写死绝对路径 —— 别人 clone 到哪儿都能跑
const GLOSSARY = path.resolve(__dirname, '..', 'glossary');
const OUT = path.resolve(__dirname, 'data');

function readCsv(file) {
  const txt = fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '');
  const out = [];
  for (const line of txt.split(/\r?\n/)) {
    if (!line.trim()) continue;
    if (line.startsWith('source,')) continue;
    const i = line.indexOf(',');
    const j = line.lastIndexOf(',');
    if (i < 1) continue;
    const src = line.slice(0, i).trim();
    const tgt = (j > i ? line.slice(i + 1, j) : line.slice(i + 1)).trim();
    if (src && tgt) out.push([src, tgt]);
  }
  return out;
}

const full = new Map();
const lite = new Map();

// 精编 / 基础高频 / 生物 / 药品 / 通路 进 lite
for (const f of ['基础高频_zh-CN.csv', '生物医学基础_扩展_zh-CN.csv', 'biology_扩展_zh-CN.csv',
                 '生物学_扩展_zh-CN.csv',
                 '药品中英对照_zh-CN.csv', '通路与机制_zh-CN.csv', 'medical_ext_zh-CN.csv']) {
  const p = path.join(GLOSSARY, f);
  if (!fs.existsSync(p)) continue;
  for (const [s, t] of readCsv(p)) {
    const k = s.toLowerCase();
    if (!lite.has(k)) lite.set(k, t);
    if (!full.has(k)) full.set(k, t);
  }
}

// 全量 CSV
const allPath = path.join(GLOSSARY, '医学_生物学_全量_zh-CN.csv');
if (fs.existsSync(allPath)) {
  for (const [s, t] of readCsv(allPath)) {
    const k = s.toLowerCase();
    if (!full.has(k)) full.set(k, t);
  }
}

// 卫健委库是"按专科收词"的，同一缩写在不同科室是不同东西。
// 一批高频缩写在通用医学文献里几乎总是另一个义项，这里强制覆盖。
// 只覆盖库里已存在的键，不新增。
const OVERRIDE = {
  rct: '随机对照试验',   // 原「根管治疗术」(口腔科)——文献里 RCT 绝大多数指随机对照试验
  ci: '置信区间',
  or: '比值比',
  hr: '风险比',
  os: '总生存',
  pfs: '无进展生存',
  crp: 'C反应蛋白',
  bmi: '体重指数',
};

function dump(map, name) {
  // 按 length 降序写入，匹配时可以用长度做快速剪枝
  const entries = [...map.entries()];
  const obj = {};
  for (const [k, v] of entries) obj[k] = v;
  const p = path.join(OUT, name);
  fs.writeFileSync(p, JSON.stringify(obj), 'utf8');
  const kb = (fs.statSync(p).size / 1024).toFixed(0);
  console.log(`${name}: ${entries.length} 条, ${kb} KB`);
}

// 应用缩写覆盖：已存在的键改译法，不存在的补进去。
// 统计类缩写（HR / OR / CI）在文献里出现极密，强制注入能保证同一篇里译法一致。
let overridden = 0;
let added = 0;
for (const [k, v] of Object.entries(OVERRIDE)) {
  if (full.has(k)) {
    if (full.get(k) !== v) {
      console.log(`  覆盖 ${k}: ${full.get(k)} → ${v}`);
      full.set(k, v);
      overridden++;
    }
  } else {
    full.set(k, v);
    added++;
  }
  if (lite.has(k)) lite.set(k, v);
}
console.log(`缩写：覆盖 ${overridden} 条，新增 ${added} 条`);

dump(full, 'glossary.json');
dump(lite, 'glossary-lite.json');
console.log('done');