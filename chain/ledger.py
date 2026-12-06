"""덜태움 프로그램을 로컬 솔라나 VM(LiteSVM)에서 실행하는 클라이언트. 네트워크 접속, 지갑, 자금을 쓰지 않는다."""
import base64
import hashlib
import struct
from pathlib import Path

from solders.account import Account
from solders.clock import Clock
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.litesvm import LiteSVM
from solders.message import Message
from solders.pubkey import Pubkey
from solders.system_program import ID as SYS
from solders.transaction import Transaction

SO = Path(__file__).with_name('unburned.so')
PID = Pubkey.from_bytes(hashlib.sha256(b'unburned-program-local').digest())

ERR = {
    100: '인자 형식 오류', 101: '다른 종목의 계정', 102: '서명 없음', 103: '권한 없는 역할',
    104: '역할 독립성 위반', 105: '종목 상태상 불가', 106: '약정 범위 밖',
    110: '항차가 이어지지 않음(누락 또는 중복)', 111: '항차 시각 오류', 112: '항차 상태상 불가',
    113: '원자료 해시 불일치', 114: '보정계수 범위 밖', 115: '이의제기 기간 중', 116: '이의제기 기간 종료',
    120: '미확정 항차가 남음', 121: '분기 말까지 보고하지 않은 선박 있음', 122: '분기가 끝나지 않음',
    130: '발행총량 초과', 131: '일반투자자 청약한도 초과', 132: '위탁자 의무보유 5% 미만',
    133: '발행총량과 배정총량 불일치', 134: '계좌 처분제한', 135: '수량 부족', 136: '같은 계좌로 대체', 137: '지급할 확정 배분액 없음', 140: '계산 범위 초과',
}
STATE = {0: 'filed', 1: 'attested', 2: 'held', 3: 'settled'}


def kp(name):
    return Keypair.from_seed(hashlib.sha256(b'unburned-demo:' + name.encode()).digest())


def h32(text):
    return hashlib.sha256(text.encode()).digest()


def u(*xs):
    return b''.join(struct.pack('<q' if x < 0 else '<Q', x) for x in xs)


class Rejected(Exception):
    def __init__(self, code, raw, cu):
        super().__init__(f'{code} {ERR.get(code, raw)}')
        self.code, self.raw, self.cu = code, raw, cu


class World:
    """한 종목의 장부. 모든 변경은 실제 트랜잭션으로만 일어난다."""

    def __init__(self, t0):
        self.svm = LiteSVM()
        self.svm.add_program(PID, SO.read_bytes())
        self.log = []
        self.deal = None
        self.vessels = {}
        self.set_time(t0)

    # ---------------------------------------------------------- 기반
    def set_time(self, ts):
        c = self.svm.get_clock()
        self.svm.set_clock(Clock(c.slot + 1, c.epoch_start_timestamp, c.epoch, c.leader_schedule_epoch, ts))
        self.now = ts

    def fund(self, key, lamports=10_000_000_000):
        if not self.svm.get_balance(key):
            self.svm.airdrop(key, lamports)  # 로컬 VM 안에서만 존재하는 시험용 수수료

    def send(self, tag, data, metas, signers):
        for s in signers:
            self.fund(s.pubkey())
        self.svm.expire_blockhash()
        ix = Instruction(PID, bytes([tag]) + data, metas)
        bh = self.svm.latest_blockhash()
        tx = Transaction(signers, Message.new_with_blockhash([ix], signers[0].pubkey(), bh), bh)
        res = self.svm.send_transaction(tx)
        ok = not hasattr(res, 'err')
        meta = res if ok else res.meta()
        cu = meta.compute_units_consumed()
        if not ok:
            raw = str(res.err())
            code = None
            if 'Custom' in raw:
                code = int(''.join(ch for ch in raw[raw.index('Custom'):] if ch.isdigit()))
            raise Rejected(code, raw, cu)
        return {'sig': str(meta.signature()), 'cu': cu}

    def pda(self, *seeds):
        return Pubkey.find_program_address(list(seeds), PID)[0]

    def raw(self, key):
        a = self.svm.get_account(key)
        return bytes(a.data) if a else None

    # ---------------------------------------------------------- 명령
    def init_deal(self, deal_id=1, issuer='issuer', am='am', verifier='verifier', guardian='guardian', **p):
        self.roles = dict(issuer=kp(issuer), am=kp(am), verifier=kp(verifier), guardian=kp(guardian))
        key = self.pda(b'deal', u(deal_id))
        data = u(deal_id) + h32(p.get('terms', 'terms')) + u(
            p['unit_price'], p['units_total'], p['price_per_t'], p['share_bps'], p['unc_bps'], p['tol_bps'],
            p['dispute_secs'], p['scheduled_q'], p['reserve_target'], p['q_start'], p['q_len'])
        r = self.roles
        out = self.send(0, data, [m(r['issuer'], s=1, w=1), m(key, w=1), m(r['am']), m(r['verifier']),
                                  m(r['guardian']), m(SYS)], [r['issuer']])
        self.deal = key
        return out

    def vessel_key(self, imo):
        return self.pda(b'vessel', bytes(self.deal), u(imo))

    def voyage_key(self, imo, seq):
        return self.pda(b'voyage', bytes(self.vessel_key(imo)), u(seq))

    def holder_key(self, name):
        return self.pda(b'holder', bytes(self.deal), bytes(kp(name).pubkey()))

    def add_vessel(self, imo, operator, base_g, ref_ckn, contract='contract', issuer=None, verifier=None):
        i, v = issuer or self.roles['issuer'], verifier or self.roles['verifier']
        out = self.send(1, u(imo) + h32(contract) + u(base_g, ref_ckn),
                        [m(i, s=1, w=1), m(v, s=1), m(self.deal, w=1), m(self.vessel_key(imo), w=1),
                         m(kp(operator)), m(SYS)], [i, v])
        self.vessels[imo] = operator
        return out

    def file(self, imo, start, end, dist, fuel, data, operator=None):
        op = kp(operator or self.vessels[imo])
        seq = self.vessel(imo)['next_seq']
        out = self.send(2, u(start, end, dist, fuel) + h32(data),
                        [m(op, s=1, w=1), m(self.deal, w=1), m(self.vessel_key(imo), w=1),
                         m(self.voyage_key(imo, seq), w=1), m(SYS)], [op])
        out['seq'] = seq
        return out

    def attest(self, imo, seq, fuel, dist, data, load=10_000, wx=10_000, verifier=None):
        v = verifier or self.roles['verifier']
        return self.send(3, u(fuel, dist) + h32(data) + u(load, wx),
                         [m(v, s=1, w=1), m(self.deal), m(self.vessel_key(imo)), m(self.voyage_key(imo, seq), w=1)], [v])

    def dispute(self, imo, seq, holder):
        w = kp(holder)
        return self.send(4, b'', [m(w, s=1, w=1), m(self.deal), m(self.vessel_key(imo)),
                                  m(self.voyage_key(imo, seq), w=1), m(self.holder_key(holder))], [w])

    def resolve(self, imo, seq, saving, verifier=None, guardian=None):
        v, g = verifier or self.roles['verifier'], guardian or self.roles['guardian']
        return self.send(5, u(saving), [m(v, s=1, w=1), m(g, s=1), m(self.deal), m(self.vessel_key(imo)),
                                        m(self.voyage_key(imo, seq), w=1)], [v, g])

    def settle(self, imo, seq, who='anyone'):
        w = kp(who)
        return self.send(6, b'', [m(w, s=1, w=1), m(self.deal, w=1), m(self.vessel_key(imo), w=1),
                                  m(self.voyage_key(imo, seq), w=1)], [w])

    def close_quarter(self, report, fleet=None, issuer=None):
        i = issuer or self.roles['issuer']
        qi = self.state()['q_index']
        fleet = [self.vessel_key(x) for x in (self.vessels if fleet is None else fleet)]
        return self.send(7, h32(report), [m(i, s=1, w=1), m(self.deal, w=1), m(self.quarter_key(qi), w=1), m(SYS)]
                         + [m(k) for k in fleet], [i])

    def quarter_key(self, i):
        return self.pda(b'quarter', bytes(self.deal), u(i))

    def register(self, name, cls, ref, am=None):
        a = am or self.roles['am']
        return self.send(8, u(cls) + ref, [m(a, s=1, w=1), m(self.deal), m(self.holder_key(name), w=1),
                                           m(kp(name)), m(SYS)], [a])

    def allot(self, name, n, issuer=None):
        i = issuer or self.roles['issuer']
        return self.send(9, u(n), [m(i, s=1, w=1), m(self.deal, w=1), m(self.holder_key(name), w=1)], [i])

    def activate(self):
        i, g = self.roles['issuer'], self.roles['guardian']
        return self.send(10, b'', [m(i, s=1, w=1), m(g, s=1), m(self.deal, w=1)], [i, g])

    def transfer(self, frm, to, n, am=None, wallet=None):
        a, w = am or self.roles['am'], wallet or kp(frm)
        return self.send(11, u(n), [m(a, s=1, w=1), m(w, s=1), m(self.deal, w=1), m(self.holder_key(frm), w=1),
                                    m(self.holder_key(to), w=1)], [a, w])

    def restrict(self, name, pledged, frozen):
        a, g = self.roles['am'], self.roles['guardian']
        return self.send(12, u(pledged, frozen), [m(a, s=1, w=1), m(g, s=1), m(self.deal),
                                                  m(self.holder_key(name), w=1)], [a, g])

    def set_status(self, st, guardian=None):
        g = guardian or self.roles['guardian']
        return self.send(13, u(st), [m(g, s=1, w=1), m(self.deal, w=1)], [g])

    def payout(self, name, ref, am=None):
        a = am or self.roles['am']
        return self.send(14, h32(ref), [m(a, s=1, w=1), m(self.deal, w=1), m(self.holder_key(name), w=1)], [a])

    def replace_verifier(self, new, fleet=None):
        i, g = self.roles['issuer'], self.roles['guardian']
        fleet = [self.vessel_key(x) for x in (self.vessels if fleet is None else fleet)]
        out = self.send(15, b'', [m(i, s=1, w=1), m(g, s=1), m(self.deal, w=1), m(kp(new))]
                        + [m(k) for k in fleet], [i, g])
        self.roles['verifier'] = kp(new)
        return out

    # ---------------------------------------------------------- 읽기
    def state(self):
        b = self.raw(self.deal)
        n = ('unit_price units_total units_allotted price_per_t share_bps unc_bps tol_bps dispute_secs scheduled_q '
             'reserve_target reserve acc dust deficit_kg q_index q_net_kg q_start q_len open_voyages vessels status '
             'distributed paid originator_units').split()
        return dict(zip(n, struct.unpack_from('<15Qq2q6Q', b, 16 + 32 * 5)))

    def vessel(self, imo):
        b = self.raw(self.vessel_key(imo))
        _, imo_ = struct.unpack_from('<QQ', b[64:], 0)
        g, v, last, seq, net = struct.unpack_from('<QQqQq', b, 8 + 64 + 8 + 32)
        return dict(base_g=g, ref_ckn=v, last_end=last, next_seq=seq, net_kg=net)

    def voyage(self, imo, seq):
        b = self.raw(self.voyage_key(imo, seq))
        if not b:
            return None
        seq_, s, e, d, of, vf, vd = struct.unpack_from('<QqqQQQQ', b, 40)
        lb, wb, base, sav, st, at, why, res = struct.unpack_from('<QQQqQqQQ', b, 40 + 56 + 32)
        return dict(seq=seq_, start=s, end=e, dist=d, op_fuel=of, vf_fuel=vf, vf_dist=vd, hash=b[96:128].hex(), load=lb,
                    wx=wb, baseline=base, saving=sav, state=STATE[st], attested_at=at, hold_reason=why, resolved=res)

    def holder(self, name):
        b = self.raw(self.holder_key(name))
        if not b:
            return None
        c, un, pl, ap, pm, fr = struct.unpack_from('<6Q', b, 8 + 96)
        acc = self.state()['acc']
        return dict(cls=c, units=un, pledged=pl, frozen=fr, ref=b[72:104].hex(),
                    payable=(pm + (acc - ap) * un) // 1_000_000)

    def quarter(self, i):
        b = self.raw(self.quarter_key(i))
        if not b:
            return None
        n = 'index start end net_kg deficit_before deficit_after pool reserve_in reserve_out reserve_after distributed'
        return dict(zip(n.split(), struct.unpack_from('<Qqqq7Q', b, 40)), report=b[40 + 88:40 + 120].hex())


def m(k, s=0, w=0):
    k = k.pubkey() if isinstance(k, Keypair) else k
    return AccountMeta(k, bool(s), bool(w))
