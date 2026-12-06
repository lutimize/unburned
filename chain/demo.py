"""시연 엔진. 요청마다 새 로컬 VM 을 띄우고 동작 목록을 처음부터 다시 실행한다(서버에 상태가 없다).

선박, 권리자, 금액, 항차 값은 전부 시험용 가상 자료다.
"""
import hashlib
import hmac
import json

from ledger import ERR, Rejected, World, h32, kp

D = 86_400
T0 = 1_803_826_800  # 2027-03-01 00:00 KST
Q = 90 * D
TERMS = dict(unit_price=5_000, units_total=600_000, price_per_t=900_000, share_bps=7_000, unc_bps=200, tol_bps=150,
             dispute_secs=3 * D, scheduled_q=60_000_000, reserve_target=90_000_000, q_start=T0, q_len=Q)
# IMO 번호는 검증자리가 맞지 않는 값이라 실존 선박과 겹치지 않는다.
SHIPS = [
    dict(imo=9990001, name='시험선 가', kind='벌크선', g=85_000, v=1_300, op='선사 가'),
    dict(imo=9990013, name='시험선 나', kind='벌크선', g=78_000, v=1_250, op='선사 나'),
    dict(imo=9990027, name='시험선 다', kind='벌크선', g=92_000, v=1_350, op='선사 다'),
]
# 연계장부(오프체인). 실명 자리는 시연용 표기다. 소금값은 계좌관리기관만 안다.
OFFBOOK = [
    dict(id='orig', cls=2, name='위탁자(설비 보유)', acct='100-01', units=33_000),
    dict(id='inst', cls=1, name='전문투자자 1', acct='200-01', units=551_000),
    dict(id='r1', cls=0, name='일반투자자 1', acct='300-01', units=6_000),
    dict(id='r2', cls=0, name='일반투자자 2', acct='300-02', units=4_000),
    dict(id='r3', cls=0, name='일반투자자 3', acct='300-03', units=6_000),
]
SALT = b'demo-salt-kept-by-account-manager'
HELD_WHY = {1: '선사와 검증기관 값이 허용 오차를 넘음', 2: '권리자 이의제기'}
MAX_ACTIONS = 80


def ref_of(row):
    msg = json.dumps([row['id'], row['name'], row['acct'], row['cls']], ensure_ascii=False).encode()
    return hmac.new(SALT, msg, hashlib.sha256).digest()


def baseline_kg(ship, dist, secs, load=10_000, wx=10_000):
    """온체인 식과 같은 정수 계산. tests/test_demo.py 가 두 값을 대조한다."""
    v = min(dist * 100 * 3_600 // secs, ship['v'] * 125 // 100)
    return dist * ship['g'] * v * v * load * wx // (ship['v'] ** 2 * 10_000 * 10_000 * 1_000)


class Demo:
    def __init__(self):
        self.w = World(T0)
        self.log = []
        self.voy = {s['imo']: [] for s in SHIPS}
        self.scene = ''
        self.offbook = [dict(r) for r in OFFBOOK]

    # ------------------------------------------------------ 기록
    def do(self, label, fn, attack=False, expect=None):
        e = dict(scene=self.scene, label=label, attack=attack, t=self.w.now)
        try:
            r = fn() or {}
            e.update(ok=True, cu=r.get('cu', 0), sig=r.get('sig', ''))
            out = r
        except Rejected as x:
            e.update(ok=False, code=x.code, why=ERR.get(x.code, x.raw), cu=x.cu, sig='')
            out = None
        if expect:
            e['note'] = expect
        self.log.append(e)
        return out

    # ------------------------------------------------------ 발행
    def base(self):
        w = self.w
        self.scene = 'issue'
        self.do('종목 개설: 약정값과 네 역할 고정', lambda: w.init_deal(1, terms='신탁계약|절감공유계약 표준안 v1', **TERMS))
        for s in SHIPS:
            self.do(f"{s['name']} 편입: 설치 전 기준선과 절감공유계약 해시 고정",
                    lambda s=s: w.add_vessel(s['imo'], s['op'], s['g'], s['v'], contract=f"절감공유계약 {s['imo']}"))
        for r in OFFBOOK:
            self.do(f"{r['name']} 계좌 등록(연계장부 참조 해시만)", lambda r=r: w.register(r['id'], r['cls'], ref_of(r)))
        self.do('일반투자자에게 6,001좌 배정 시도', lambda: w.allot('r1', 6_001), attack=True)
        for r in OFFBOOK:
            if r['id'] == 'orig':
                continue
            self.do(f"{r['name']} {r['units']:,}좌 배정", lambda r=r: w.allot(r['id'], r['units']))
        self.do('위탁자 보유가 0인 채로 개시 시도', w.activate, attack=True)
        self.do('위탁자 33,000좌 배정(5.5%)', lambda: w.allot('orig', 33_000))
        self.do('종목 개시: 발행총량과 배정총량 일치 확인', w.activate)

    # ------------------------------------------------------ 동작
    def voyage(self, ship, days, knots, save, shave=0.0, pad=0.0, gap=0, swap=False, wx=0.0, label=None, attack=False):
        """선사 신고와 검증기관 측정을 차례로 보낸다. save 는 실제 절감률(%)."""
        w, s = self.w, SHIPS[ship]
        start = w.vessel(s['imo'])['last_end'] + gap * D
        secs = days * D
        dist = round(knots * 24 * days)
        wxb = round(10_000 * (1 + wx / 100))
        real = round(baseline_kg(s, dist, secs, wx=wxb) * (1 - save / 100))
        said = round(real * (1 - shave / 100))
        said_dist = round(dist * (1 + pad / 100))
        seq = w.vessel(s['imo'])['next_seq']
        raw = f"{s['imo']}|{seq}|{start}|{secs}|{said_dist}|{said}"
        if w.now < start + secs:
            w.set_time(start + secs)
        tag = label or f"{s['name']} 항차 {seq + 1} 신고 ({days}일, {dist:,}해리)"
        r = self.do(tag, lambda: w.file(s['imo'], start, start + secs, said_dist, said, raw), attack=attack)
        if not r:
            return None
        self.voy[s['imo']].append(seq)
        if swap:
            self.do('원자료를 바꿔치기해 검증 시도',
                    lambda: w.attest(s['imo'], seq, real, dist, raw + '!', wx=wxb), attack=True)
        self.do(f"{s['name']} 항차 {seq + 1} 독립 측정", lambda: w.attest(s['imo'], seq, real, dist, raw, wx=wxb))
        if w.voyage(s['imo'], seq)['state'] == 'held':
            self.log[-1].update(held=True, note='허용 오차 초과, 자동 보류')
        return seq

    def wait(self, days):
        self.w.set_time(self.w.now + days * D)

    def settle_all(self):
        w = self.w
        for s in SHIPS:
            for q in self.voy[s['imo']]:
                v = w.voyage(s['imo'], q)
                if v['state'] == 'attested' and (v['resolved'] or w.now >= v['attested_at'] + TERMS['dispute_secs']):
                    self.do(f"{s['name']} 항차 {q + 1} 확정 (순절감 {v['saving']:+,}kg)", lambda s=s, q=q: w.settle(s['imo'], q))

    def resolve_all(self):
        """보류 항차를 검증기관과 비상권한자가 공동 서명으로 푼다. 시연 규칙: 원래 계산값 그대로."""
        w = self.w
        for s in SHIPS:
            for q in self.voy[s['imo']]:
                v = w.voyage(s['imo'], q)
                if v['state'] == 'held':
                    self.do(f"{s['name']} 항차 {q + 1} 보류 해소: 두 값 중 많이 태운 쪽으로 확정",
                            lambda s=s, q=q, v=v: w.resolve(s['imo'], q, v['saving']))

    def fill_quarter(self, saves, wx=0.0):
        """세 척 모두 분기 말까지 항차를 채운다."""
        st = self.w.state()
        end = st['q_start'] + st['q_len']
        for i, s in enumerate(SHIPS):
            k = 0
            while True:
                left = (end - self.w.vessel(s['imo'])['last_end']) // D
                if left <= 0:
                    break
                days = int(min(left, (24, 22, 26)[i]))
                if 0 < left - days < 6:
                    days = int(left)
                self.voyage(i, days, s['v'] / 100, saves[i] + (0.7, -0.5, 0.3)[(k + i) % 3], wx=wx)
                k += 1

    def report_text(self):
        st = self.w.state()
        rows = [f"분기 {st['q_index'] + 1} 운용보고 초안", f"순절감 {st['q_net_kg']}kg"]
        for s in SHIPS:
            for q in self.voy[s['imo']]:
                v = self.w.voyage(s['imo'], q)
                if st['q_start'] <= v['start'] < st['q_start'] + st['q_len']:
                    rows.append(f"{s['imo']}|{q}|{v['saving']}|{v['hash']}")
        return '\n'.join(rows)

    def close(self, label='분기 마감', attack=False, fleet=None):
        txt = self.report_text()
        return self.do(label, lambda: self.w.close_quarter(txt, fleet=fleet), attack=attack)

    def transfer(self, f, t, n, am=None, label=None, attack=False):
        def go():
            r = self.w.transfer(f, t, n, am=kp(am) if am else None)
            for row in self.offbook:
                if row['id'] == f:
                    row['units'] -= n
                if row['id'] == t:
                    row['units'] += n
            return r
        name = {r['id']: r['name'] for r in OFFBOOK}
        return self.do(label or f'{name[f]}에서 {name[t]}로 {n:,}좌 계좌대체', go, attack=attack)

    # ------------------------------------------------------ 장면
    def scene_report(self):
        self.scene = 'report'
        self.voyage(0, 24, 13.0, 6.2)
        self.voyage(1, 22, 12.5, 5.1)
        self.voyage(2, 20, 13.5, 5.6)

    def scene_hide(self):
        self.scene = 'hide'
        self.voyage(2, 14, 13.5, 6.5, gap=12, label='손실 항차 12일을 건너뛰고 다음 항차 신고 시도', attack=True)
        s = SHIPS[2]
        v = self.w.voyage(s['imo'], 0)
        self.do('이미 올린 기간을 한 번 더 신고 시도',
                lambda: self.w.file(s['imo'], v['start'], v['end'], v['dist'], v['op_fuel'], 'again'), attack=True)
        self.voyage(2, 12, 13.5, -4.0, label='시험선 다 항차 2 신고: 손실 항차를 그대로')

    def scene_shave(self):
        self.scene = 'shave'
        self.voyage(1, 22, 12.5, 4.8, shave=6.0, swap=True, label='시험선 나 항차 2 신고: 연료를 6% 줄여 적음')

    def scene_dispute(self):
        self.scene = 'dispute'
        s = SHIPS[0]
        self.voyage(0, 24, 13.0, 5.4, pad=1.0)
        q = self.voy[s['imo']][-1]
        self.do('이의제기 기간이 끝나기 전에 확정 시도', lambda: self.w.settle(s['imo'], q), attack=True)
        self.do('일반투자자 2의 이의제기: 항차 보류', lambda: self.w.dispute(s['imo'], q, 'r2'))
        up = self.w.voyage(s['imo'], q)['saving']
        self.do('보류 중에 절감량을 올려 확정 시도', lambda: self.w.resolve(s['imo'], q, up + 5_000), attack=True)

    def scene_close(self):
        self.scene = 'close'
        self.fill_quarter((5.6, 5.2, 5.0))
        self.wait(3)
        self.settle_all()
        self.close('보류 항차가 남은 채로 분기 마감 시도', attack=True)
        self.resolve_all()
        self.settle_all()
        self.close('한 척을 빼고 분기 마감 시도', attack=True, fleet=[SHIPS[0]['imo'], SHIPS[1]['imo']])
        self.close('1분기 마감: 적립 후 배분액 확정')

    def scene_move(self):
        self.scene = 'move'
        self.transfer('orig', 'inst', 4_000, label='위탁자가 5% 아래로 팔려는 계좌대체 시도', attack=True)
        self.transfer('r1', 'r3', 500, am='mallory', label='계좌관리기관이 아닌 지갑의 계좌대체 시도', attack=True)
        self.transfer('r1', 'r2', 1_500)
        self.do('일반투자자 3 계좌 처분제한', lambda: self.w.restrict('r3', 0, 1))
        self.transfer('r3', 'r2', 100, label='처분제한 계좌의 계좌대체 시도', attack=True)

    def scene_loss(self):
        self.scene = 'loss'
        self.fill_quarter((-1.2, 0.4, -2.2), wx=2.0)
        self.wait(3)
        self.resolve_all()
        self.settle_all()
        self.close('2분기 마감: 손실은 이월, 적립금에서 보충')

    def scene_pay(self):
        self.scene = 'pay'
        for r in ('orig', 'inst', 'r1', 'r2'):
            self.do(f"{next(x['name'] for x in OFFBOOK if x['id'] == r)} 지급 기록(은행 이체 참조 해시)",
                    lambda r=r: self.w.payout(r, f'bank-transfer-{r}'))
        self.do('같은 배분액을 한 번 더 지급 기록 시도', lambda: self.w.payout('inst', 'again'), attack=True)

    SCENES = ['report', 'hide', 'shave', 'dispute', 'close', 'move', 'loss', 'pay']

    # ------------------------------------------------------ 화면용 상태
    def snapshot(self):
        w = self.w
        st = w.state()
        ships = []
        for s in SHIPS:
            vs = []
            for q in self.voy[s['imo']]:
                v = w.voyage(s['imo'], q)
                v['why'] = HELD_WHY.get(v['hold_reason'], '')
                vs.append(v)
            ships.append(dict(imo=s['imo'], name=s['name'], kind=s['kind'], op=s['op'], g=s['g'], v=s['v'],
                              net=w.vessel(s['imo'])['net_kg'], voyages=vs))
        hold = []
        for r in self.offbook:
            h = w.holder(r['id'])
            hold.append(dict(id=r['id'], name=r['name'], acct=r['acct'], off_units=r['units'], ref_off=ref_of(r).hex(), **h))
        quarters = [w.quarter(i) for i in range(st['q_index'])]
        tx = [e for e in self.log if e['ok']]
        return dict(now=w.now, t0=T0, qlen=Q, terms=TERMS, deal=st, ships=ships, holders=hold, quarters=quarters, log=self.log,
                    stats=dict(tx=len(tx), rejected=len([e for e in self.log if not e['ok']]),
                               cu_max=max((e['cu'] for e in tx), default=0), cu_sum=sum(e['cu'] for e in tx)))


def run(scenes, custom):
    """scenes: 순서대로 실행할 장면 수. custom: 그 뒤에 덧붙일 사용자의 시도."""
    d = Demo()
    d.base()
    for name in Demo.SCENES[:scenes]:
        getattr(d, 'scene_' + name)()
    d.scene = 'custom'
    for c in custom[:MAX_ACTIONS]:
        t = c.get('t')
        if t == 'voyage':
            d.voyage(pick(c, 'ship', 0, 2, int), pick(c, 'days', 1, 60, int), pick(c, 'knots', 6, 20), pick(c, 'save', -20, 20),
                     shave=pick(c, 'shave', 0, 30), pad=pick(c, 'pad', 0, 30), gap=pick(c, 'gap', 0, 30, int),
                     attack=any(pick(c, k, 0, 30) > 0 for k in ('shave', 'pad', 'gap')))
        elif t == 'settle':
            d.wait(3)
            d.settle_all()
        elif t == 'resolve':
            d.resolve_all()
            d.settle_all()
        elif t == 'close':
            d.close()
        elif t == 'transfer':
            ids = {r['id'] for r in OFFBOOK}
            f, to = c.get('from'), c.get('to')
            if f not in ids or to not in ids:
                raise ValueError('unknown account')
            d.transfer(f, to, pick(c, 'n', 1, 600_000, int))
        else:
            raise ValueError('unknown action')
    return d.snapshot()


def pick(c, key, lo, hi, cast=float):
    x = cast(c.get(key, 0) or 0)
    if not lo <= x <= hi:
        raise ValueError(f'{key} out of range')
    return x
