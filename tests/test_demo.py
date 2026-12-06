import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / 'chain'), str(ROOT / 'api')]
import demo  # noqa: E402
import run as api  # noqa: E402


def post(**k):
    return api.answer(json.dumps(k).encode())


@pytest.mark.parametrize('n', range(9))
def test_every_scene_has_expected_outcome(n):
    """공격 동작은 전부 거절되고, 정상 동작은 전부 승인된다."""
    code, s = post(scenes=n)
    assert code == 200
    for e in s['log']:
        assert e['ok'] != e['attack'], e


def test_story_is_deterministic():
    assert post(scenes=8)[1] == post(scenes=8)[1]


def test_books_match_at_every_scene():
    for n in range(9):
        s = post(scenes=n)[1]
        assert all(h['units'] == h['off_units'] and h['ref'] == h['ref_off'] for h in s['holders'])
        assert sum(h['units'] for h in s['holders']) == s['deal']['units_total']


def test_chain_baseline_equals_python_formula():
    s = post(scenes=8)[1]
    n = 0
    for ship in s['ships']:
        for v in ship['voyages']:
            d = min(v['dist'], v['vf_dist'])
            assert v['baseline'] == demo.baseline_kg(ship, d, v['end'] - v['start'], v['load'], v['wx'])
            n += 1
    assert n == 25


def test_story_money():
    s = post(scenes=8)[1]
    q1, q2 = s['quarters']
    assert q1['pool'] == q1['net_kg'] * 900_000 // 1000 * 7000 // 10000
    assert q1['distributed'] + q1['reserve_in'] == q1['pool']
    assert q2['pool'] == 0 and q2['deficit_after'] == -q2['net_kg'] > 0
    assert s['deal']['reserve'] == q1['reserve_in'] - q2['reserve_out']


def test_sandbox_shave_is_held_and_gap_rejected():
    s = post(scenes=0, custom=[dict(t='voyage', ship=0, days=20, knots=13, save=5, shave=8)])[1]
    assert s['ships'][0]['voyages'][0]['state'] == 'held'
    s = post(scenes=0, custom=[dict(t='voyage', ship=0, days=20, knots=13, save=5, gap=3)])[1]
    assert s['log'][-1]['code'] == 110


@pytest.mark.parametrize('body', [b'x', b'[]', b'{"scenes":99}', b'{"scenes":-1}', b'{"custom":5}', b'{"custom":[1]}',
                                  b'{"custom":[{"t":"voyage","days":1e9}]}', b'{"custom":[{"t":"voyage","days":"NaN"}]}',
                                  b'{"custom":[{"t":"voyage","ship":0,"days":1,"knots":NaN}]}',
                                  b'{"custom":[{"t":"drop"}]}', b'{"custom":[{"t":"transfer","from":"x","to":"r1","n":1}]}',
                                  b'{"scenes":0,"custom":[' + b','.join([b'{"t":"close"}'] * 81) + b']}'])
def test_bad_requests_are_400(body):
    assert api.answer(body)[0] == 400
