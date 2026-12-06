"""온체인 프로그램 규칙 테스트. 전부 로컬 VM 안에서 실제 트랜잭션으로 확인한다."""
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / 'chain'))
from ledger import Rejected, World, h32, kp, u  # noqa: E402
from solders.instruction import AccountMeta  # noqa: E402

D = 86_400
T = 1_798_761_600
Q = 90 * D
P = dict(unit_price=5_000, units_total=600_000, price_per_t=900_000, share_bps=7_000, unc_bps=200, tol_bps=100,
         dispute_secs=3 * D, scheduled_q=10_000_000, reserve_target=20_000_000, q_start=T, q_len=Q)
A, B = 9990001, 9990002


def rejects(code):
    class _C:
        def __enter__(self):
            return self

        def __exit__(self, et, ev, tb):
            assert et is Rejected, f'거절되지 않음 (기대 {code})'
            assert ev.code == code, f'{ev} (기대 {code})'
            return True
    return _C()


def fresh(active=True, vessels=(A,), **over):
    w = World(T)
    w.init_deal(**{**P, **over})
    for i, imo in enumerate(vessels):
        w.add_vessel(imo, f'op{i}', 85_000, 1_300)
    for n, c in (('orig', 2), ('inst', 1), ('r1', 0), ('r2', 0)):
        w.register(n, c, h32('ref-' + n))
    if active:
        w.allot('orig', 30_000)
        w.allot('r1', 6_000)
        w.allot('r2', 4_000)
        w.allot('inst', 560_000)
        w.activate()
    return w


def sail(w, imo, start, days, save_pct, data='d', tol=0):
    """기준속력 13노트로 days 일 항해. save_pct 만큼 덜 태운 항차를 신고하고 검증한다."""
    dist = 312 * days
    base = dist * 85
    fuel = round(base * (1 - save_pct / 100))
    w.set_time(max(w.now, start + days * D))
    seq = w.file(imo, start, start + days * D, dist, fuel, data)['seq']
    w.attest(imo, seq, fuel + tol, dist, data)
    return seq


def full_quarter(w, pct=6, start=T):
    """90일 한 항차로 분기를 채워 확정까지 끝낸다."""
    for imo in w.vessels:
        seq = sail(w, imo, start, 90, pct)
        w.set_time(w.now + 3 * D)
        w.settle(imo, seq)


# ------------------------------------------------------------ 역할과 설정
def test_roles_must_be_distinct():
    w = World(T)
    with rejects(104):
        w.init_deal(**P, verifier='issuer')


@pytest.mark.parametrize('bad', [dict(share_bps=10_001), dict(unc_bps=2_001), dict(tol_bps=1_001),
                                 dict(dispute_secs=10), dict(unit_price=0), dict(q_len=3_600)])
def test_param_ranges(bad):
    w = World(T)
    with rejects(106):
        w.init_deal(**{**P, **bad})


def test_operator_cannot_be_verifier():
    w = fresh(active=False)
    with rejects(104):
        w.add_vessel(B, 'verifier', 85_000, 1_300)


def test_vessel_needs_verifier_cosign():
    w = fresh(active=False)
    with rejects(103):
        w.add_vessel(B, 'opx', 85_000, 1_300, verifier=kp('mallory'))


def test_deal_cannot_be_reinitialised():
    w = fresh(active=False)
    with pytest.raises(Rejected):
        w.init_deal(**{**P, 'unit_price': 1})
    assert w.state()['unit_price'] == 5_000


def test_prefunded_pda_does_not_block_creation():
    w = World(T)
    w.init_deal(**P)
    w.svm.airdrop(w.vessel_key(A), 5_000)
    w.add_vessel(A, 'op0', 85_000, 1_300)
    assert w.vessel(A)['base_g'] == 85_000


# ------------------------------------------------------------ 항차 연속성
def test_loss_voyage_cannot_be_skipped():
    w = fresh()
    sail(w, A, T, 10, 5)
    w.set_time(T + 30 * D)
    with rejects(110):
        w.file(A, T + 20 * D, T + 30 * D, 3_120, 250_000, 'x')


def test_same_period_cannot_be_claimed_twice():
    w = fresh()
    sail(w, A, T, 10, 5)
    with rejects(110):
        w.file(A, T, T + 10 * D, 3_120, 250_000, 'x')


def test_future_voyage_rejected():
    w = fresh()
    with rejects(111):
        w.file(A, T, T + D, 312, 25_000, 'x')


def test_only_the_ship_operator_files():
    w = fresh()
    w.set_time(T + D)
    with rejects(103):
        w.file(A, T, T + D, 312, 25_000, 'x', operator='mallory')


# ------------------------------------------------------------ 검증
def test_mismatch_beyond_tolerance_is_held():
    w = fresh()
    s = sail(w, A, T, 10, 6, tol=5_000)
    v = w.voyage(A, s)
    assert v['state'] == 'held' and v['hold_reason'] == 1


def test_distance_mismatch_is_held_and_shorter_distance_used():
    w = fresh()
    w.set_time(T + 10 * D)
    s = w.file(A, T, T + 10 * D, 3_400, 250_000, 'x')['seq']
    w.attest(A, s, 250_000, 3_120, 'x')
    v = w.voyage(A, s)
    assert v['state'] == 'held' and v['baseline'] == 3_120 * 85


def test_higher_fuel_figure_wins():
    w = fresh()
    s = sail(w, A, T, 10, 6, tol=1_000)
    v = w.voyage(A, s)
    base = 3_120 * 85
    assert v['saving'] == base - (round(base * .94) + 1_000) - base * 200 // 10_000


def test_uncertainty_is_deducted_from_gains_only():
    w = fresh()
    assert w.voyage(A, sail(w, A, T, 10, 1.5))['saving'] == 0
    v = w.voyage(A, sail(w, A, T + 10 * D, 10, -3, data='e'))
    assert v['saving'] == -round(3_120 * 85 * .03)


def test_speed_factor_matches_square_law():
    w = fresh()
    w.set_time(T + 10 * D)
    s = w.file(A, T, T + 10 * D, 2_400, 100_000, 'x')['seq']  # 10노트
    w.attest(A, s, 100_000, 2_400, 'x')
    assert w.voyage(A, s)['baseline'] == 2_400 * 85_000 * 1000**2 // 1300**2 // 1000


def test_speed_is_capped():
    w = fresh()
    w.set_time(T + 5 * D)
    s = w.file(A, T, T + 5 * D, 3_120, 250_000, 'x')['seq']  # 26노트로 보이게 적은 항차
    w.attest(A, s, 250_000, 3_120, 'x')
    assert w.voyage(A, s)['baseline'] == 3_120 * 85_000 * 1625**2 // 1300**2 // 1000


def test_raw_data_swap_rejected():
    w = fresh()
    w.set_time(T + 10 * D)
    s = w.file(A, T, T + 10 * D, 3_120, 250_000, 'original')['seq']
    with rejects(113):
        w.attest(A, s, 250_000, 3_120, 'replaced')


def test_factor_range():
    w = fresh()
    w.set_time(T + 10 * D)
    s = w.file(A, T, T + 10 * D, 3_120, 250_000, 'x')['seq']
    with rejects(114):
        w.attest(A, s, 250_000, 3_120, 'x', wx=13_000)


def test_attest_only_by_verifier_and_once():
    w = fresh()
    w.set_time(T + 10 * D)
    s = w.file(A, T, T + 10 * D, 3_120, 250_000, 'x')['seq']
    with rejects(103):
        w.attest(A, s, 250_000, 3_120, 'x', verifier=kp('op0'))
    w.attest(A, s, 250_000, 3_120, 'x')
    with rejects(112):
        w.attest(A, s, 240_000, 3_120, 'x')


# ------------------------------------------------------------ 이의제기와 확정
def test_settle_waits_for_window():
    w = fresh()
    s = sail(w, A, T, 10, 6)
    with rejects(115):
        w.settle(A, s)
    w.set_time(w.now + 3 * D)
    w.settle(A, s)
    with rejects(112):
        w.settle(A, s)


def test_holder_can_dispute_in_window_only():
    w = fresh()
    s = sail(w, A, T, 10, 6)
    w.dispute(A, s, 'r1')
    assert w.voyage(A, s)['state'] == 'held'
    s2 = sail(w, A, T + 10 * D, 10, 6, data='b')
    w.set_time(w.now + 3 * D)
    with rejects(116):
        w.dispute(A, s2, 'r1')


def test_stranger_without_units_cannot_dispute():
    w = fresh()
    w.register('empty', 0, h32('e'))
    s = sail(w, A, T, 10, 6)
    with rejects(135):
        w.dispute(A, s, 'empty')


def test_resolve_needs_two_roles_and_only_lowers():
    w = fresh()
    s = sail(w, A, T, 10, 6)
    up = w.voyage(A, s)['saving']
    w.dispute(A, s, 'r1')
    with rejects(103):
        w.resolve(A, s, 0, guardian=kp('mallory'))
    with rejects(106):
        w.resolve(A, s, up + 1)
    w.resolve(A, s, up - 100)
    with rejects(112):
        w.dispute(A, s, 'r1')
    w.settle(A, s)
    assert w.state()['q_net_kg'] == up - 100


# ------------------------------------------------------------ 분기 마감과 배분
def test_quarter_blocked_by_open_voyage():
    w = fresh()
    s = sail(w, A, T, 90, 6)
    with rejects(120):
        w.close_quarter('r')
    w.set_time(w.now + 3 * D)
    w.settle(A, s)
    w.close_quarter('r')


def test_quarter_needs_every_ship():
    w = fresh(vessels=(A, B))
    s = sail(w, A, T, 90, 6)
    w.set_time(w.now + 3 * D)
    w.settle(A, s)
    with rejects(121):
        w.close_quarter('r')
    with rejects(121):
        w.close_quarter('r', fleet=[A])
    with rejects(121):
        w.close_quarter('r', fleet=[A, A])


def test_quarter_not_before_end():
    w = fresh()
    s = sail(w, A, T, 50, 6)
    w.set_time(w.now + 3 * D)
    w.settle(A, s)
    with rejects(122):
        w.close_quarter('r')


def test_waterfall_fills_reserve_then_pays():
    w = fresh()
    full_quarter(w)
    net = w.vessel(A)['net_kg']
    w.close_quarter('r')
    q = w.quarter(0)
    pool = net * 900_000 // 1_000 * 7_000 // 10_000
    assert q['pool'] == pool
    assert q['reserve_in'] == min(20_000_000, pool - 10_000_000)
    assert q['distributed'] == pool - q['reserve_in']
    assert q['report'] == h32('r').hex()


def test_loss_carries_over_and_reserve_tops_up():
    w = fresh()
    full_quarter(w, 6)
    w.close_quarter('r0')
    full_quarter(w, -2, T + Q)
    loss = w.vessel(A)['net_kg'] - w.quarter(0)['net_kg']
    w.close_quarter('r1')
    q = w.quarter(1)
    assert q['pool'] == 0 and q['deficit_after'] == -loss
    assert q['reserve_out'] == min(10_000_000, w.quarter(0)['reserve_after'])
    full_quarter(w, 6, T + 2 * Q)
    w.close_quarter('r2')
    q2 = w.quarter(2)
    assert q2['deficit_before'] == -loss and q2['deficit_after'] == 0
    assert q2['pool'] == (q2['net_kg'] + loss) * 900_000 // 1_000 * 7_000 // 10_000


def test_only_issuer_closes():
    w = fresh()
    full_quarter(w)
    with rejects(103):
        w.close_quarter('r', issuer=kp('mallory'))


# ------------------------------------------------------------ 배정과 계좌대체
def test_retail_limit_is_lower_of_30m_and_5pct():
    w = fresh(active=False)
    w.allot('r1', 6_000)
    with rejects(131):
        w.allot('r1', 1)
    w2 = fresh(active=False, units_total=10_000)
    w2.allot('r1', 500)
    with rejects(131):
        w2.allot('r1', 1)


def test_over_issue():
    w = fresh(active=False)
    with rejects(130):
        w.allot('inst', 600_001)


def test_activation_needs_full_allotment_and_retention():
    w = fresh(active=False)
    w.allot('orig', 29_999)
    w.allot('inst', 570_000)
    with rejects(133):
        w.activate()
    w.allot('inst', 1)
    with rejects(132):
        w.activate()


def test_originator_keeps_five_percent():
    w = fresh()
    with rejects(132):
        w.transfer('orig', 'inst', 1)


def test_transfer_needs_account_manager_and_owner():
    w = fresh()
    with rejects(103):
        w.transfer('r1', 'r2', 1, am=kp('mallory'))
    with rejects(103):
        w.transfer('r1', 'r2', 1, wallet=kp('mallory'))
    w.transfer('r1', 'r2', 100)
    assert w.holder('r2')['units'] == 4_100


def test_self_transfer_cannot_mint():
    w = fresh()
    with rejects(136):
        w.transfer('r1', 'r1', 100)


def test_pledge_freeze_halt():
    w = fresh()
    w.restrict('r1', 5_900, 0)
    with rejects(135):
        w.transfer('r1', 'r2', 101)
    w.restrict('r1', 0, 1)
    with rejects(134):
        w.transfer('r1', 'r2', 1)
    with rejects(134):
        w.transfer('r2', 'r1', 1)
    w.restrict('r1', 0, 0)
    w.set_status(2)
    with rejects(105):
        w.transfer('r1', 'r2', 1)
    with rejects(103):
        w.set_status(1, guardian=kp('mallory'))
    w.set_status(1)
    w.transfer('r1', 'r2', 1)


def test_distribution_follows_holding_period():
    w = fresh()
    full_quarter(w)
    w.close_quarter('r0')
    before = w.holder('r1')['payable']
    w.transfer('r1', 'r2', 6_000)
    assert w.holder('r1')['payable'] == before
    full_quarter(w, 6, T + Q)
    w.close_quarter('r1')
    assert w.holder('r1')['payable'] == before


def test_payout_once():
    w = fresh()
    full_quarter(w)
    w.close_quarter('r')
    amt = w.holder('inst')['payable']
    w.payout('inst', 'bank-ref')
    assert w.state()['paid'] == amt and w.holder('inst')['payable'] == 0
    with rejects(137):
        w.payout('inst', 'bank-ref')


def test_replace_verifier_keeps_independence():
    w = fresh(vessels=(A, B))
    with rejects(104):
        w.replace_verifier('op1')
    with rejects(121):
        w.replace_verifier('newv', fleet=[A])
    w.replace_verifier('newv')
    sail(w, A, T, 10, 6)


def test_accounts_of_other_deal_rejected():
    w = fresh()
    other = w.holder_key('r1')
    w.init_deal(2, **P)
    w.holder_key = lambda n: other
    with rejects(101):
        w.allot('r1', 1)


def test_random_money_is_conserved():
    """무작위 10벌 × 3분기: 수량 합계와 배분 합계가 1원도 새지 않는다."""
    rnd = random.Random(7)
    names = ['orig', 'inst', 'r1', 'r2']
    for _ in range(10):
        w = fresh()
        start = T
        for q in range(3):
            full_quarter(w, rnd.uniform(-3, 8), start)
            w.close_quarter(f'q{q}')
            start += Q
            for _ in range(4):
                f, t = rnd.sample(names, 2)
                try:
                    w.transfer(f, t, rnd.randint(1, 3_000))
                except Rejected as e:
                    assert e.code in (132, 135)
            if rnd.random() < .5:
                n = rnd.choice(names)
                try:
                    w.payout(n, 'x')
                except Rejected as e:
                    assert e.code == 137
        st = w.state()
        assert sum(w.holder(n)['units'] for n in names) == st['units_total'] == st['units_allotted']
        owed = sum(w.holder(n)['payable'] for n in names)
        assert 0 <= st['distributed'] - st['paid'] - owed <= len(names) + 1
        inflow = sum(w.quarter(i)['pool'] for i in range(3))
        assert inflow == st['distributed'] + st['reserve']


def test_no_personal_data_on_chain():
    w = fresh()
    raw = w.raw(w.holder_key('r1'))
    assert len(raw) == 152 and raw[72:104] == h32('ref-r1')


# ------------------------------------------------------------ 계정 바꿔치기와 권한 빠짐
class Swap:
    """보내기 직전에 계정이나 서명자를 바꿔 끼운다."""

    def __init__(self, w, accounts=None, signers=None, tail=None):
        self.w, self.ac, self.sg, self.tail = w, accounts or {}, signers or {}, tail

    def __enter__(self):
        self.old = self.w.send

        def send(tag, data, metas, signers):
            sg = [self.sg.get(str(s.pubkey()), s) for s in signers]
            mp = {**self.ac, **{k: v.pubkey() for k, v in self.sg.items()}}
            metas = [AccountMeta(mp.get(str(m.pubkey), m.pubkey), m.is_signer, m.is_writable) for m in metas]
            return self.old(tag, data, metas, list({str(s.pubkey()): s for s in sg}.values()))
        self.w.send = send

    def __exit__(self, *a):
        self.w.send = self.old


def two_deals():
    """같은 역할이 운영하는 두 종목. 1번 종목의 계정을 2번에 끼워 넣어 본다."""
    w = fresh(vessels=(A,))
    k = dict(deal=w.deal, vessel=w.vessel_key(A), r1=w.holder_key('r1'), r2=w.holder_key('r2'), inst=w.holder_key('inst'))
    s = sail(w, A, T, 10, 6)
    k['voy_att'] = w.voyage_key(A, s)
    held = sail(w, A, T + 10 * D, 10, 6, data='h', tol=9_000)
    k['voy_held'] = w.voyage_key(A, held)
    w.set_time(w.now + D)
    nxt = w.file(A, T + 20 * D, T + 20 * D + 60, 1, 60, 'n')['seq']
    k['voy_filed'] = w.voyage_key(A, nxt)
    w.vessels = {}
    w.init_deal(2, **P)
    w.add_vessel(A, 'op0', 85_000, 1_300)
    for n, c in (('orig', 2), ('inst', 1), ('r1', 0), ('r2', 0)):
        w.register(n, c, h32('ref-' + n))
    for n, c in (('orig', 30_000), ('r1', 6_000), ('r2', 4_000), ('inst', 560_000)):
        w.allot(n, c)
    w.activate()
    return w, k


def test_foreign_accounts_are_rejected_everywhere():
    w, k = two_deals()
    v2 = w.vessel_key(A)
    s = sail(w, A, T, 10, 6)
    w.set_time(w.now + D)
    f = w.file(A, T + 10 * D, T + 10 * D + 60, 1, 60, 'n')['seq']
    ve = {str(v2): k['vessel']}
    w.set_time(w.now + D)
    real = w.voyage_key(A, w.vessel(A)['next_seq'])
    with Swap(w, {**ve, str(real): w.pda(b'voyage', bytes(k['vessel']), u(3))}), rejects(101):
        w.file(A, T + 20 * D + 60, T + 20 * D + 120, 1, 60, 'z')
    for swap in (ve, {str(w.voyage_key(A, f)): k['voy_filed']}, {**ve, str(w.voyage_key(A, f)): k['voy_filed']}):
        with Swap(w, swap), rejects(101):
            w.attest(A, f, 60, 1, 'n')
    for swap in (ve, {str(w.voyage_key(A, s)): k['voy_att']}, {str(w.holder_key('r1')): k['r1']},
                 {**ve, str(w.voyage_key(A, s)): k['voy_att']}):
        with Swap(w, swap), rejects(101):
            w.dispute(A, s, 'r1')
    w.dispute(A, s, 'r1')
    for swap in (ve, {str(w.voyage_key(A, s)): k['voy_held']}, {**ve, str(w.voyage_key(A, s)): k['voy_held']}):
        with Swap(w, swap), rejects(101):
            w.resolve(A, s, 0)
    w.resolve(A, s, 0)
    w.set_time(w.now + 5 * D)
    for swap in (ve, {str(w.voyage_key(A, s)): k['voy_att']}, {**ve, str(w.voyage_key(A, s)): k['voy_att']}):
        with Swap(w, swap), rejects(101):
            w.settle(A, s)
    with Swap(w, {str(w.holder_key('r1')): k['r1']}), rejects(101):
        w.transfer('r1', 'r2', 1)
    with Swap(w, {str(w.holder_key('r2')): k['r2']}), rejects(101):
        w.transfer('r1', 'r2', 1)
    with Swap(w, {str(w.holder_key('r1')): k['r1']}), rejects(101):
        w.restrict('r1', 0, 0)
    with Swap(w, {str(w.holder_key('inst')): k['inst']}), rejects(101):
        w.payout('inst', 'x')
    with Swap(w, ve), rejects(101):
        w.replace_verifier('newv')
    with rejects(121):
        w.replace_verifier('newv', fleet=[A, A])


def test_foreign_vessel_cannot_complete_the_fleet():
    w, k = two_deals()
    full_quarter(w)
    with Swap(w, {str(w.vessel_key(A)): k['vessel']}), rejects(101):
        w.close_quarter('r')


def test_foreign_vessel_on_repeat_fleet():
    w = fresh(vessels=(A, B))
    with rejects(121):
        w.replace_verifier('newv', fleet=[A, A])


def test_each_role_signature_is_required():
    w = fresh(active=False)
    bad = kp('mallory')

    def swapped(role):
        return Swap(w, signers={str(w.roles[role].pubkey()): bad})
    with swapped('issuer'), rejects(103):
        w.add_vessel(B, 'opx', 85_000, 1_300)
    with swapped('am'), rejects(103):
        w.register('new', 0, h32('n'))
    with swapped('issuer'), rejects(103):
        w.allot('inst', 1)
    w.allot('orig', 30_000)
    w.allot('inst', 570_000)
    for role in ('issuer', 'guardian'):
        with swapped(role), rejects(103):
            w.activate()
    w.activate()
    for role in ('am', 'guardian'):
        with swapped(role), rejects(103):
            w.restrict('inst', 1, 0)
    for role in ('issuer', 'guardian'):
        with swapped(role), rejects(103):
            w.replace_verifier('newv')
    s = sail(w, A, T, 10, 6)
    with swapped('verifier'), rejects(103):
        w.dispute(A, s, 'inst')
        w.resolve(A, s, 0)
    with Swap(w, signers={str(kp('inst').pubkey()): bad}), rejects(103):
        w.dispute(A, s, 'inst')
    full = w.voyage(A, s)
    assert full['state'] == 'held'
    with swapped('verifier'), rejects(103):
        w.resolve(A, s, 0)
    w.resolve(A, s, 0)
    w.settle(A, s)
    sail2 = sail(w, A, T + 10 * D, 80, 6, data='q')
    w.set_time(w.now + 3 * D)
    w.settle(A, sail2)
    w.close_quarter('r')
    with swapped('am'), rejects(103):
        w.payout('inst', 'x')
    w.payout('inst', 'x')


def test_setup_only_and_active_only():
    w = fresh(active=False)
    w.set_time(T + D)
    with rejects(105):
        w.file(A, T, T + D, 312, 25_000, 'x')
    with rejects(105):
        w.set_status(1)
    w = fresh()
    with rejects(105):
        w.add_vessel(B, 'opx', 85_000, 1_300)
    with rejects(105):
        w.allot('inst', 1)
    with rejects(105):
        w.activate()
    s = sail(w, A, T, 10, 6)
    w.set_time(w.now + D)
    f = w.file(A, T + 10 * D, T + 10 * D + 60, 1, 60, 'n')['seq']
    w.set_status(2)
    with rejects(105):
        w.attest(A, f, 60, 1, 'n')
    w.set_time(w.now + 4 * D)
    with rejects(105):
        w.settle(A, s)
    with rejects(105):
        w.close_quarter('r')
    w.set_status(1)
    w.attest(A, f, 60, 1, 'n')
    w.settle(A, s)


def test_payout_blocked_while_halted_or_frozen():
    w = fresh()
    full_quarter(w)
    w.close_quarter('r')
    w.set_status(2)
    with rejects(105):
        w.payout('inst', 'x')
    w.set_status(1)
    w.restrict('inst', 0, 1)
    with rejects(134):
        w.payout('inst', 'x')
    w.restrict('inst', 0, 0)
    w.payout('inst', 'x')


def test_activation_needs_a_vessel():
    w = fresh(active=False, vessels=())
    w.allot('orig', 30_000)
    w.allot('inst', 570_000)
    with rejects(121):
        w.activate()


def test_input_bounds():
    w = fresh(active=False)
    for g, v in ((0, 1_300), (1_000_000, 1_300), (85_000, 499), (85_000, 3_001)):
        with rejects(106):
            w.add_vessel(B, 'opx', g, v)
    with rejects(106):
        w.register('z', 3, h32('z'))
    with rejects(106):
        w.register('z', 0, bytes(32))
    w = fresh()
    w.set_time(T + D)
    with rejects(106):
        w.file(A, T, T + D, 100_001, 1, 'x')
    with rejects(106):
        w.file(A, T, T + D, 1, 100_000_001, 'x')
    with rejects(135):
        w.restrict('r1', 6_001, 0)
    with rejects(106):
        w.restrict('r1', 0, 2)
    s = sail(w, A, T, 10, 6)
    with rejects(112):
        w.resolve(A, s, 0)
    for r in ('issuer', 'am', 'guardian'):
        with rejects(104):
            w.replace_verifier(r)
