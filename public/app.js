'use strict';
const SCENES = [
  ['발행', '발행 규칙부터 원장에 새깁니다', '약정값, 설치 전 기준선, 절감공유계약 해시를 고정합니다. 일반투자자 한도를 넘긴 배정과 위탁자 보유가 없는 개시는 거절됩니다.'],
  ['신고와 검증', '선사가 신고하고 검증기관이 따로 잽니다', '두 값 중 연료는 많은 쪽, 거리는 짧은 쪽을 씁니다. 절감이 나도 측정 불확도 2%를 먼저 뺍니다.'],
  ['나쁜 항차 숨기기', '손실 항차를 빼고 신고해 봅니다', '항차는 직전 항차가 끝난 시각에서 시작해야 합니다. 건너뛰기도, 같은 기간을 두 번 올리기도 막힙니다.'],
  ['연료 줄여 적기', '연료를 6% 적게 적어 봅니다', '검증기관 측정값과 1.5% 넘게 벌어져 항차가 자동으로 보류됩니다. 원자료를 바꾸면 해시가 맞지 않습니다.'],
  ['이의제기', '권리자가 항차를 멈춰 세웁니다', '확정 전 3일 동안 권리자는 이의를 낼 수 있습니다. 보류를 풀 때 절감량은 낮추는 쪽으로만 고칠 수 있습니다.'],
  ['분기 마감', '빠진 항차가 없을 때만 마감됩니다', '보류가 남거나 한 척이라도 보고가 비면 마감되지 않습니다. 마감되면 적립금을 채운 뒤 배분액이 확정됩니다.'],
  ['계좌대체', '지켜야 할 지분과 권한을 원장이 봅니다', '위탁자 의무보유 5%, 계좌관리기관만의 기재 권한, 처분제한이 코드로 집행됩니다.'],
  ['손실 분기', '손실은 다음 분기로 넘어갑니다', '덜 태우지 못한 분기에는 적립금 한도 안에서만 보충되고, 손실은 다음 분기 실적에서 먼저 빠집니다.'],
  ['지급과 대조', '지급은 은행에서, 기록은 원장에서', '원화 지급은 오프체인으로 하고 이체 참조 해시만 남깁니다. 같은 배분액을 두 번 지급 기록할 수 없습니다.'],
];
const KEYS = ['issue', 'report', 'hide', 'shave', 'dispute', 'close', 'move', 'loss', 'pay'];
const $ = (id) => document.getElementById(id);
const won = (n) => n.toLocaleString('ko-KR');
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => '&#' + c.charCodeAt(0) + ';');
let scene = 0, custom = [], data = null, seen = new Set(), busy = false, queued = null;

async function load() {
  if (busy) { queued = true; return; }
  busy = true;
  setBusy(true);
  try {
    const r = await fetch('/api/run', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ scenes: scene, custom }) });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || '실행하지 못했습니다.');
    data = j;
    $('err').textContent = '';
    draw();
  } catch (e) {
    if (custom.length) custom.pop();
    $('err').textContent = e.message + ' 값을 고쳐 다시 시도해 주세요.';
    $('status').textContent = '실행 서버 응답을 받지 못했습니다';
  } finally {
    busy = false;
    setBusy(false);
    if (queued) { queued = null; load(); }
  }
}
function setBusy(b) { document.querySelectorAll('button').forEach((x) => { if (x.id !== 'reset') x.disabled = b || (x.id === 'next' && scene >= SCENES.length - 1); }); }

function draw() {
  const s = data.stats;
  $('status').textContent = `트랜잭션 ${s.tx}건 실행, ${s.rejected}건 거절`;
  $('steps').innerHTML = SCENES.map((x, i) => `<button role="tab" aria-selected="${i === scene}" class="${i < scene ? 'done' : i === scene ? 'now' : ''}" data-i="${i}">${x[0]}</button>`).join('');
  $('st').textContent = custom.length ? '직접 시도하는 중입니다' : SCENES[scene][1];
  $('sd').textContent = custom.length ? '아래 입력값대로 보낸 결과가 실행 기록 맨 위에 쌓입니다. 장면을 누르면 시연으로 돌아갑니다.' : SCENES[scene][2];
  drawChart(); drawSum(); drawLog(); drawQuarter(); drawRecon();
}

function drawChart() {
  const W = 900, left = 92, rowH = 116, top = 40, H = top + rowH * 3 + 8;
  const span = Math.max(data.qlen * 2, ...data.ships.map((x) => x.voyages.length ? x.voyages[x.voyages.length - 1].end - data.t0 : 0));
  const X = (t) => left + (t - data.t0) / span * (W - left - 6);
  const max = Math.max(30000, ...data.ships.flatMap((x) => x.voyages.map((v) => Math.abs(v.saving))));
  const Y = (kg) => kg / max * 48;
  let g = '';
  for (let q = 0; q <= Math.floor(span / data.qlen); q++) {
    const x = X(data.t0 + q * data.qlen);
    g += `<path d="M${x} ${top - 6}V${H - 4}" stroke="var(--line)"/>`;
    if (q < 2) g += `<text class="m" x="${x + 6}" y="${top - 8}" font-size="13">${q + 1}분기${data.deal.q_index > q ? ' 마감' : ''}</text>`;
  }
  data.ships.forEach((ship, i) => {
    const y = top + rowH * i + rowH / 2;
    g += `<text x="0" y="${y - 4}" font-size="16" font-weight="700">${esc(ship.name)}</text><text class="m" x="0" y="${y + 16}" font-size="13">${esc(ship.kind)}</text>`;
    g += `<path d="M${left} ${y}H${W - 6}" stroke="var(--wait)"/>`;
    for (const v of ship.voyages) {
      const key = ship.imo + ':' + v.seq, x = X(v.start) + 1, w = Math.max(2, X(v.end) - X(v.start) - 2);
      const h = Math.max(2, Math.abs(Y(v.saving))), yy = v.saving >= 0 ? y - h : y;
      const col = v.saving >= 0 ? 'var(--save)' : 'var(--loss)';
      const cls = seen.has(key) ? '' : ' class="new"';
      const tip = `<title>${esc(ship.name)} 항차 ${v.seq + 1}: 기준 ${won(v.baseline)}kg, 선사 ${won(v.op_fuel)}kg, 검증 ${won(v.vf_fuel)}kg, 순절감 ${won(v.saving)}kg${v.why ? ', ' + v.why : ''}</title>`;
      if (v.state === 'settled') g += `<rect${cls} x="${x}" y="${yy}" width="${w}" height="${h}" fill="${col}">${tip}</rect>`;
      else if (v.state === 'held') g += `<rect${cls} x="${x}" y="${yy}" width="${w}" height="${h}" fill="url(#hatch)" stroke="var(--ink)">${tip}</rect>`;
      else g += `<rect${cls} x="${x}" y="${yy}" width="${w}" height="${h}" fill="var(--soft)" stroke="var(--wait)" stroke-width="2">${tip}</rect>`;
      if (w > 34) g += `<text x="${x + w / 2}" y="${v.saving >= 0 ? yy - 5 : yy + h + 14}" font-size="13" font-weight="600" text-anchor="middle">${v.state === 'held' ? '보류' : (v.saving / 1000).toFixed(1)}</text>`;
      seen.add(key);
    }
  });
  $('chart').innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="선박 세 척의 항차별 순절감량, 단위 톤"><defs><pattern id="hatch" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="7" height="7" fill="var(--panel)"/><path d="M0 0V7" stroke="var(--ink)" stroke-width="2.4"/></pattern></defs>${g}</svg>`;
}
function drawSum() {
  const d = data.deal, all = data.ships.flatMap((x) => x.voyages);
  const net = all.filter((v) => v.state === 'settled').reduce((a, v) => a + v.saving, 0);
  const held = all.filter((v) => v.state === 'held').length;
  const items = [['확정 순절감(톤)', (net / 1000).toFixed(1)], ['미확정 항차', `${d.open_voyages}건${held ? ` (보류 ${held})` : ''}`], ['확정 배분액(원)', won(d.distributed)], ['적립금(원)', won(d.reserve)]];
  $('sum').innerHTML = items.map(([a, b]) => `<div><dt>${a}</dt><dd>${b}</dd></div>`).join('');
}
const rank = (e) => (!e.ok ? 0 : e.held ? 1 : 2); // 거절과 보류를 먼저 보여 준다
function drawLog() {
  const key = custom.length ? 'custom' : KEYS[scene];
  const rows = data.log.filter((e) => e.scene === key);
  const no = rows.filter((e) => !e.ok).length;
  $('logcount').textContent = `이번 장면 ${rows.length}건 중 거절 ${no}건`;
  $('log').innerHTML = (custom.length ? rows.slice().reverse() : rows.slice().sort((a, b) => rank(a) - rank(b))).map((e) => {
    const cls = !e.ok ? 'no' : e.held ? 'hd' : 'ok';
    const tag = !e.ok ? '거절' : e.held ? '보류' : '승인';
    const sub = !e.ok ? `${esc(e.why)} (오류 ${e.code})` : e.note ? esc(e.note) : `연산 ${won(e.cu)} CU, 서명 ${esc(e.sig.slice(0, 10))}`;
    return `<li class="${cls}"><b>${tag}</b><span>${esc(e.label)}<small>${sub}</small></span></li>`;
  }).join('');
  $('log').scrollTop = 0;
}
function drawQuarter() {
  if (!data.quarters.length) { $('quarter').innerHTML = '<p class="empty">아직 마감된 분기가 없습니다. 분기 마감 장면에서 채워집니다.</p>'; return; }
  const rows = [['순절감(kg)', 'net_kg'], ['이월 손실 차감(kg)', 'deficit_before'], ['다음 분기로 넘긴 손실(kg)', 'deficit_after'], ['투자자 몫(원)', 'pool'], ['적립(원)', 'reserve_in'], ['적립금 보충(원)', 'reserve_out'], ['확정 배분액(원)', 'distributed']];
  $('quarter').innerHTML = `<div class="scroll"><table><thead><tr><th>항목</th>${data.quarters.map((q) => `<th class="n">${q.index + 1}분기</th>`).join('')}</tr></thead><tbody>${rows.map(([n, k]) => `<tr${k === 'distributed' ? ' class="total"' : ''}><td>${n}</td>${data.quarters.map((q) => `<td class="n">${won(q[k])}</td>`).join('')}</tr>`).join('')}</tbody></table></div><p class="hint" style="margin:10px 0 0">운용보고서 초안 해시 ${data.quarters.map((q) => esc(q.report.slice(0, 8))).join(', ')}</p>`;
}
function drawRecon() {
  const bad = $('tamper').checked;
  const rows = data.holders.map((h) => {
    const off = h.off_units + (bad && h.id === 'r1' ? 1000 : 0);
    const same = off === h.units && h.ref === h.ref_off;
    return { h, off, same };
  });
  const a = rows.reduce((x, r) => x + r.off, 0), b = rows.reduce((x, r) => x + r.h.units, 0);
  $('recon').innerHTML = `<div class="scroll"><table><thead><tr><th>연계장부(오프체인)</th><th class="n">장부 수량</th><th class="n">원장 수량</th><th>원장 참조 해시</th><th>대조</th></tr></thead><tbody>${rows.map(({ h, off, same }) => `<tr><td>${esc(h.name)}${h.frozen ? ' (처분제한)' : ''}</td><td class="n">${won(off)}</td><td class="n">${won(h.units)}</td><td>${esc(h.ref.slice(0, 8))}</td><td class="${same ? 'okc' : 'noc'}">${same ? '일치' : '불일치'}</td></tr>`).join('')}<tr class="total"><td>총량</td><td class="n">${won(a)}</td><td class="n">${won(b)}</td><td>발행 ${won(data.deal.units_total)}</td><td class="${a === b ? 'okc' : 'noc'}">${a === b ? '일치' : '불일치'}</td></tr></tbody></table></div>`;
}

$('next').onclick = () => { if (scene < SCENES.length - 1) { scene++; custom = []; load(); } };
$('reset').onclick = () => { scene = 0; custom = []; seen = new Set(); $('tamper').checked = false; load(); };
$('steps').onclick = (e) => { const b = e.target.closest('button'); if (b) { scene = +b.dataset.i; custom = []; seen = new Set(); load(); } };
$('tamper').onchange = drawRecon;
$('form').onsubmit = (e) => {
  e.preventDefault();
  const f = Object.fromEntries(new FormData(e.target).entries());
  for (const k in f) f[k] = Number(f[k]);
  custom.push({ t: 'voyage', ...f });
  load();
};
document.querySelectorAll('[data-act]').forEach((b) => { b.onclick = () => { custom.push({ t: b.dataset.act }); load(); }; });
load();
