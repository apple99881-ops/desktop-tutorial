// 화면 계산(template.html 의 <script id="calc">)이 파이썬(update.py) 결과와 같은지 비교한다.
// 사용: node tests/calc_check.js <결과폴더>   → 다르면 종료 코드 1
const fs = require('fs'), path = require('path');
const root = path.join(__dirname, '..'), out = process.argv[2];
const tpl = fs.readFileSync(path.join(root, 'template.html'), 'utf8');
const m = tpl.match(/<script id="calc">([\s\S]*?)<\/script>/);
if (!m) { console.error('calc 블록 없음'); process.exit(2); }
const mod = { exports: {} };
new Function('module', m[1])(mod);
const C = mod.exports;
const page = fs.readFileSync(path.join(out, 'index.html'), 'utf8');
const B = JSON.parse(page.match(/<script id="data" type="application\/json">([\s\S]*?)<\/script>/)[1].replace(/<\\\//g, '</'));
const board = JSON.parse(fs.readFileSync(path.join(out, 'data', 'board.json'), 'utf8'));
const R = B.rules, weak = !!B.market.weak_regime, bad = [];
const VL = { prop: '균등+비례 청약', eq: '균등만 청약', pass: '패스' };
let n = 0;
B.items.forEach((it, i) => {
  if (it.score_parts) {
    n++;
    const js = C.scoreParts(R, it, it.inst_comp, it.lockup, it.offer, B.market.hot5);
    const a = Object.values(js), b = Object.values(it.score_parts);
    if (JSON.stringify(a) !== JSON.stringify(b)) bad.push(`${it.name} 점수 내역 JS ${a} / 파이썬 ${b}`);
    const t = C.tier(R, C.sum(js), weak), want = board['종목'][i]['결론'];
    if (!it.spac && VL[t] !== want) bad.push(`${it.name} 결론 JS ${VL[t]} / 파이썬 ${want}`);
  }
  if (it.scen) it.scen.rows.forEach(r => r.cells.forEach(c => { if (typeof c.score !== 'number') bad.push(`${it.name} 시나리오 점수 없음`); }));
});
B.recent.forEach((r, i) => {
  const js = C.took(R, r.score) ? '청약' : '패스', want = board['최근상장_검증'][i]['보드판정'];
  if (js !== want) bad.push(`최근상장 ${r.name} JS ${js} / 파이썬 ${want}`);
});
// 문턱 경계값: 같은 규칙표로 파이썬과 같은 방식(이상이면 해당 점수)인지
const edge = R.score.lockup.map(([t, p]) => [C.step(R.score.lockup, t), p, C.step(R.score.lockup, t - 1e-9)]);
edge.forEach(([got, want], k) => { if (got !== want) bad.push(`확약률 문턱 ${k} 경계 오류`); });
// 마통 손익분기: 수익률이 손익분기와 같으면 1주 비용 후 손익 = 이자 몫
[[0.01, 0.0022], [0.003, 0.0022], [0, 0.0022]].forEach(([i, t]) => {
  const r = C.breakeven(i, t), net = C.netPerShare(1, r, t);
  if (Math.abs(net - i) > 1e-12) bad.push(`손익분기 계산 오류 i=${i}`);
});
console.log(JSON.stringify({ checked_items: n, recent: B.recent.length, bad }));
process.exit(bad.length ? 1 : 0);
