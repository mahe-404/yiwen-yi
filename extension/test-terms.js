// node test-terms.js
require('./lib/terms.js');
const fs = require('fs');

const dict = JSON.parse(fs.readFileSync('./data/glossary.json', 'utf8'));
console.log('术语库', Object.keys(dict).length, '条');

const t0 = Date.now();
const m = new globalThis.MedTerm.MedTermMatcher(dict);
console.log('构建', Date.now() - t0, 'ms, maxWords =', m.maxWords);

const samples = [
  `Patients with acute myocardial infarction and chronic kidney disease received pembrolizumab. The rat model showed increased iron levels in the environment.`,
  `The rats were fed a high-iron diet; the accurate rate of CT and MRI was compared. PCR was performed. Each rat's tail was measured.`,
  `The PI3K-Akt signaling pathway was activated, and oxidative stress increased in the tumor microenvironment. Adverse events included neutropenia and hypertension in 12% of cases.`,
  `Immune checkpoint inhibitors have transformed the treatment of non-small cell lung cancer. Median overall survival was 18.2 months (95% CI, 15.1-21.3).`,
  `This sentence contains none of the specialist vocabulary at all, just ordinary words like table and chair.`,
];

let total = 0;
for (const s of samples) {
  const t1 = Date.now();
  const hits = m.match(s);
  total += hits.length;
  console.log(`\n[${hits.length} 命中 / ${Date.now() - t1}ms / ${s.length} 字符]`);
  for (const [en, zh] of hits) console.log(`   ${en} -> ${zh}`);
}

// 误伤检查
const traps = [
  ['12% of cases', 'cases', '颈动脉支架植入术'],
  ['accurate measurement', 'accurate', null],
  ['environmental factors', 'environment', null],
  ['the state of things', 'state', null],
  ['a series of tests', 'series', null],
];
console.log('\n== 误伤检查 ==');
for (const [text, word, forbidden] of traps) {
  const hits = m.match(text);
  const bad = hits.filter(([en, zh]) => (forbidden ? zh === forbidden : en === word));
  console.log(`  ${bad.length ? '✗ 误伤' : '✓'} "${text}" -> ${hits.map((h) => h[0] + '=' + h[1]).join(', ') || '（无）'}`);
}

// 性能：模拟一页 8000 字符
const big = samples.join(' ').repeat(20);
const t2 = Date.now();
const hits = m.match(big);
console.log(`\n性能: ${big.length} 字符 ${Date.now() - t2}ms, ${hits.length} 命中`);
