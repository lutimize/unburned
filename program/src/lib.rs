//! 덜태움(Unburned): 선박이 실제로 덜 태운 연료만큼만 배분되는 항차 증빙 원장.
//!
//! 원장이 지키는 규칙 (테스트 이름은 tests/test_program.py)
//!  1. 항차는 빈틈없이 이어진다. 나쁜 항차를 빼거나 같은 기간을 두 번 올릴 수 없다.
//!  2. 선사 신고와 검증기관 측정이 허용 오차를 넘게 다르면 자동으로 보류된다.
//!  3. 손실 항차는 이익 항차와 상계되고, 남은 손실은 다음 분기로 넘어간다.
//!  4. 미확정 항차가 하나라도 있거나 보고가 비면 분기를 마감할 수 없다.
//!  5. 배분은 금액 '확정'까지만 한다. 원화 지급은 오프체인이고 원장은 지급 참조만 남긴다.
//!  6. 성명, 주소 같은 실명정보는 원장에 없다. 연계장부 참조 해시만 있다.
#![no_std]

use pinocchio::{
    account_info::AccountInfo,
    cpi::invoke_signed,
    default_allocator,
    instruction::{AccountMeta, Instruction, Seed, Signer},
    program_entrypoint,
    program_error::ProgramError,
    pubkey::{find_program_address, Pubkey},
    sysvars::{clock::Clock, rent::Rent, Sysvar},
    ProgramResult,
};

program_entrypoint!(process);
default_allocator!();

#[cfg(target_os = "solana")]
#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    extern "C" { fn abort() -> !; }
    unsafe { abort() }
}

// ---------------------------------------------------------------- errors
#[derive(Clone, Copy)]
#[repr(u32)]
pub enum E {
    BadData = 100,          // 인자 길이나 형식이 맞지 않음
    BadAccount = 101,       // 다른 종목의 계정이거나 프로그램 소유가 아님
    NotSigner = 102,        // 필요한 서명이 없음
    WrongRole = 103,        // 이 기능을 실행할 권한이 없는 역할
    RolesNotIndependent = 104, // 검증기관이 선사 또는 발행인과 같은 키
    BadStatus = 105,        // 종목 상태상 허용되지 않음
    ParamRange = 106,       // 약정값 범위 밖
    VoyageGap = 110,        // 직전 항차 종료 시각과 이어지지 않음(누락 또는 중복)
    VoyageTime = 111,       // 종료가 시작보다 빠르거나 미래 시각
    VoyageState = 112,      // 항차 상태상 허용되지 않음
    HashMismatch = 113,     // 검증 대상 원자료 해시가 신고와 다름
    FactorRange = 114,      // 보정계수가 약정 범위 밖
    WindowOpen = 115,       // 이의제기 기간이 끝나지 않음
    WindowClosed = 116,     // 이의제기 기간이 지남
    PendingVoyages = 120,   // 미확정 항차가 남아 분기 마감 불가
    FleetIncomplete = 121,  // 분기 말까지 보고하지 않은 선박이 있음
    QuarterNotEnded = 122,  // 분기가 끝나지 않음
    OverIssue = 130,        // 발행총량 초과
    SubscribeLimit = 131,   // 일반투자자 청약한도 초과
    RetentionBreach = 132,  // 위탁자 의무보유 5% 미만
    NotFullyAllotted = 133, // 발행총량과 배정총량 불일치
    Frozen = 134,           // 계좌 처분제한
    Insufficient = 135,     // 수량 부족(질권 포함)
    SelfTransfer = 136,     // 같은 계좌로의 계좌대체
    NothingDue = 137,       // 지급할 확정 배분액이 없음
    Math = 140,             // 계산 범위 초과
}
impl From<E> for ProgramError {
    fn from(e: E) -> Self { ProgramError::Custom(e as u32) }
}
type R<T> = Result<T, ProgramError>;
#[inline(always)]
fn ok(c: bool, e: E) -> ProgramResult { if c { Ok(()) } else { Err(e.into()) } }

// ---------------------------------------------------------------- state
const D_DEAL: u64 = 0x4c414544_31425501;
const D_VESSEL: u64 = 0x4c414544_31425502;
const D_VOYAGE: u64 = 0x4c414544_31425503;
const D_HOLDER: u64 = 0x4c414544_31425504;
const D_QUARTER: u64 = 0x4c414544_31425505;

const SETUP: u64 = 0;
const ACTIVE: u64 = 1;
const HALTED: u64 = 2;

const V_FILED: u64 = 0;
const V_ATTESTED: u64 = 1;
const V_HELD: u64 = 2;
const V_SETTLED: u64 = 3;

const CLS_RETAIL: u64 = 0;
const CLS_ORIGINATOR: u64 = 2;

const SCALE: u64 = 1_000_000; // 1원을 100만 조각으로 나눈 누적 배분 단위
const RETAIL_CAP_KRW: u64 = 30_000_000; // 모범규준 제11조 예시: 3,000만 원
const FIVE_PCT_BPS: u64 = 500; // 모범규준 제7조 의무보유, 제11조 예시의 5%

#[repr(C)]
pub struct Deal {
    disc: u64, id: u64,
    issuer: Pubkey, am: Pubkey, verifier: Pubkey, guardian: Pubkey,
    terms_hash: [u8; 32],
    unit_price: u64, units_total: u64, units_allotted: u64,
    price_per_t: u64, share_bps: u64, unc_bps: u64, tol_bps: u64,
    dispute_secs: u64, scheduled_q: u64, reserve_target: u64, reserve: u64,
    acc: u64, dust: u64, deficit_kg: u64, q_index: u64, q_net_kg: i64,
    q_start: i64, q_len: i64,
    open_voyages: u64, vessels: u64, status: u64,
    distributed: u64, paid: u64, originator_units: u64,
}
#[repr(C)]
pub struct Vessel {
    disc: u64, deal: Pubkey, operator: Pubkey, imo: u64,
    contract_hash: [u8; 32],
    base_g_per_nm: u64, ref_speed_ckn: u64,
    last_end: i64, next_seq: u64, net_kg: i64,
}
#[repr(C)]
pub struct Voyage {
    disc: u64, vessel: Pubkey, seq: u64,
    start: i64, end: i64, dist_nm: u64,
    op_fuel_kg: u64, vf_fuel_kg: u64, vf_dist_nm: u64,
    data_hash: [u8; 32],
    load_bps: u64, wx_bps: u64,
    baseline_kg: u64, saving_kg: i64,
    state: u64, attested_at: i64, hold_reason: u64, resolved: u64,
}
#[repr(C)]
pub struct Holder {
    disc: u64, deal: Pubkey, wallet: Pubkey, ref_hash: [u8; 32],
    class: u64, units: u64, pledged: u64, acc_paid: u64, payable_micro: u64, frozen: u64,
}
#[repr(C)]
pub struct Quarter {
    disc: u64, deal: Pubkey, index: u64, start: i64, end: i64,
    net_kg: i64, deficit_before: u64, deficit_after: u64,
    pool: u64, reserve_in: u64, reserve_out: u64, reserve_after: u64, distributed: u64,
    report_hash: [u8; 32],
}

fn load<'a, T>(a: &'a AccountInfo, pid: &Pubkey, disc: u64) -> R<&'a mut T> {
    if !a.is_owned_by(pid) || a.data_len() != core::mem::size_of::<T>() {
        return Err(E::BadAccount.into());
    }
    // SAFETY: 길이와 소유자를 확인했고 런타임이 계정 데이터를 8바이트로 정렬한다.
    // 같은 계정을 두 번 받는 명령은 호출부에서 키가 다른지 먼저 확인한다.
    let p = unsafe { a.borrow_mut_data_unchecked().as_mut_ptr() };
    let d = unsafe { *(p as *const u64) };
    if d != disc { return Err(E::BadAccount.into()); }
    Ok(unsafe { &mut *(p as *mut T) })
}
fn signer(a: &AccountInfo) -> ProgramResult { ok(a.is_signer(), E::NotSigner) }
fn role(a: &AccountInfo, k: &Pubkey) -> ProgramResult {
    signer(a)?;
    ok(a.key() == k, E::WrongRole)
}

// ---------------------------------------------------------------- args
struct Rd<'a>(&'a [u8]);
impl<'a> Rd<'a> {
    fn u64(&mut self) -> R<u64> {
        if self.0.len() < 8 { return Err(E::BadData.into()); }
        let (h, t) = self.0.split_at(8);
        self.0 = t;
        let mut b = [0u8; 8];
        b.copy_from_slice(h);
        Ok(u64::from_le_bytes(b))
    }
    fn i64(&mut self) -> R<i64> { Ok(self.u64()? as i64) }
    fn b32(&mut self) -> R<[u8; 32]> {
        if self.0.len() < 32 { return Err(E::BadData.into()); }
        let (h, t) = self.0.split_at(32);
        self.0 = t;
        let mut b = [0u8; 32];
        b.copy_from_slice(h);
        Ok(b)
    }
    fn end(&self) -> ProgramResult { ok(self.0.is_empty(), E::BadData) }
}
fn mul_div(a: u64, b: u64, c: u64) -> R<u64> {
    if c == 0 { return Err(E::Math.into()); }
    let v = (a as u128) * (b as u128) / (c as u128);
    if v > u64::MAX as u128 { return Err(E::Math.into()); }
    Ok(v as u64)
}
fn add(a: u64, b: u64) -> R<u64> { a.checked_add(b).ok_or(E::Math.into()) }
fn sub(a: u64, b: u64, e: E) -> R<u64> { a.checked_sub(b).ok_or(e.into()) }

// ---------------------------------------------------------------- PDA creation
const SYS: Pubkey = [0u8; 32];
fn create<T>(payer: &AccountInfo, target: &AccountInfo, pid: &Pubkey, seeds: &[&[u8]], disc: u64) -> ProgramResult {
    signer(payer)?;
    let (key, bump) = find_program_address(seeds, pid);
    ok(target.key() == &key, E::BadAccount)?;
    let size = core::mem::size_of::<T>() as u64;
    let rent = Rent::get()?.minimum_balance(size as usize);
    let b = [bump];
    // 시드는 최대 3개다.
    let s0 = Seed::from(seeds[0]);
    let s1 = Seed::from(seeds[1]);
    let s2 = Seed::from(if seeds.len() > 2 { seeds[2] } else { &b });
    let s3 = Seed::from(&b);
    let all = [s0, s1, s2, s3];
    let sg = [Signer::from(if seeds.len() > 2 { &all[..] } else { &all[..3] })];
    // 남이 미리 보낸 소액 때문에 계정 생성이 막히지 않도록 이체, 할당, 지정을 나눠 부른다.
    let have = target.lamports();
    if have < rent {
        let mut d = [0u8; 12];
        d[0] = 2;
        d[4..12].copy_from_slice(&(rent - have).to_le_bytes());
        let m = [AccountMeta::new(payer.key(), true, true), AccountMeta::new(target.key(), true, false)];
        invoke_signed(&Instruction { program_id: &SYS, accounts: &m, data: &d }, &[payer, target], &[])?;
    }
    let mut d = [0u8; 12];
    d[0] = 8;
    d[4..12].copy_from_slice(&size.to_le_bytes());
    let m = [AccountMeta::new(target.key(), true, true)];
    invoke_signed(&Instruction { program_id: &SYS, accounts: &m, data: &d }, &[target], &sg)?;
    let mut d = [0u8; 36];
    d[0] = 1;
    d[4..36].copy_from_slice(pid);
    let m = [AccountMeta::new(target.key(), true, true)];
    invoke_signed(&Instruction { program_id: &SYS, accounts: &m, data: &d }, &[target], &sg)?;
    unsafe { *(target.borrow_mut_data_unchecked().as_mut_ptr() as *mut u64) = disc };
    Ok(())
}

/// 총량관리 노드가 읽을 수 있도록 모든 상태 변경을 같은 꼴의 이벤트로 남긴다.
fn event(tag: &[u8], deal: &Pubkey, a: u64, b: u64, c: u64) {
    pinocchio::log::sol_log_data(&[b"UNB1", tag, deal, &a.to_le_bytes(), &b.to_le_bytes(), &c.to_le_bytes()]);
}

// ---------------------------------------------------------------- entry
pub fn process(pid: &Pubkey, ac: &[AccountInfo], data: &[u8]) -> ProgramResult {
    if data.is_empty() { return Err(E::BadData.into()); }
    let mut r = Rd(&data[1..]);
    match data[0] {
        0 => init_deal(pid, ac, &mut r),
        1 => add_vessel(pid, ac, &mut r),
        2 => file_voyage(pid, ac, &mut r),
        3 => attest(pid, ac, &mut r),
        4 => dispute(pid, ac, &mut r),
        5 => resolve(pid, ac, &mut r),
        6 => settle(pid, ac, &mut r),
        7 => close_quarter(pid, ac, &mut r),
        8 => register(pid, ac, &mut r),
        9 => allot(pid, ac, &mut r),
        10 => activate(pid, ac, &mut r),
        11 => transfer(pid, ac, &mut r),
        12 => restrict(pid, ac, &mut r),
        13 => set_status(pid, ac, &mut r),
        14 => payout(pid, ac, &mut r),
        15 => replace_verifier(pid, ac, &mut r),
        _ => Err(E::BadData.into()),
    }
}

/// [issuer s w, deal w, am, verifier, guardian, system]
fn init_deal(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [issuer, deal_a, am, verifier, guardian, _sys, ..] = ac else { return Err(E::BadAccount.into()) };
    let id = r.u64()?;
    let terms = r.b32()?;
    let (unit_price, units_total) = (r.u64()?, r.u64()?);
    let (price_per_t, share_bps, unc_bps, tol_bps) = (r.u64()?, r.u64()?, r.u64()?, r.u64()?);
    let (dispute_secs, scheduled_q, reserve_target) = (r.u64()?, r.u64()?, r.u64()?);
    let (q_start, q_len) = (r.i64()?, r.i64()?);
    r.end()?;
    let k = [issuer.key(), am.key(), verifier.key(), guardian.key()];
    let mut i = 0;
    while i < 4 {
        let mut j = i + 1;
        while j < 4 { ok(k[i] != k[j], E::RolesNotIndependent)?; j += 1; }
        i += 1;
    }
    ok(unit_price > 0 && units_total > 0 && price_per_t > 0 && share_bps > 0 && share_bps <= 10_000
        && unc_bps <= 2_000 && tol_bps <= 1_000 && dispute_secs >= 3_600 && q_len >= 86_400
        && q_start > 0, E::ParamRange)?;
    unit_price.checked_mul(units_total).ok_or(E::Math)?;
    create::<Deal>(issuer, deal_a, pid, &[b"deal", &id.to_le_bytes()], D_DEAL)?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    d.id = id;
    d.issuer = *issuer.key(); d.am = *am.key(); d.verifier = *verifier.key(); d.guardian = *guardian.key();
    d.terms_hash = terms;
    d.unit_price = unit_price; d.units_total = units_total;
    d.price_per_t = price_per_t; d.share_bps = share_bps; d.unc_bps = unc_bps; d.tol_bps = tol_bps;
    d.dispute_secs = dispute_secs; d.scheduled_q = scheduled_q; d.reserve_target = reserve_target;
    d.q_start = q_start; d.q_len = q_len;
    event(b"deal", deal_a.key(), id, units_total, unit_price);
    Ok(())
}

/// 선박 편입. 설치 전 실측으로 정한 기준선과 이미 체결된 절감공유계약의 해시를 고정한다.
/// [issuer s w, verifier s, deal w, vessel w, operator, system]
fn add_vessel(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [issuer, verifier, deal_a, ves_a, operator, _sys, ..] = ac else { return Err(E::BadAccount.into()) };
    let (imo, contract, g, v) = (r.u64()?, r.b32()?, r.u64()?, r.u64()?);
    r.end()?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    role(issuer, &d.issuer)?;
    role(verifier, &d.verifier)?;
    ok(d.status == SETUP, E::BadStatus)?;
    ok(operator.key() != &d.verifier && operator.key() != &d.guardian, E::RolesNotIndependent)?;
    ok(g > 0 && g < 1_000_000 && v >= 500 && v <= 3_000 && imo >= 1_000_000 && imo <= 9_999_999
        && contract != [0u8; 32], E::ParamRange)?;
    create::<Vessel>(issuer, ves_a, pid, &[b"vessel", deal_a.key(), &imo.to_le_bytes()], D_VESSEL)?;
    let s: &mut Vessel = load(ves_a, pid, D_VESSEL)?;
    s.deal = *deal_a.key(); s.operator = *operator.key(); s.imo = imo; s.contract_hash = contract;
    s.base_g_per_nm = g; s.ref_speed_ckn = v; s.last_end = d.q_start;
    d.vessels = add(d.vessels, 1)?;
    event(b"vessel", deal_a.key(), imo, g, v);
    Ok(())
}

/// 선사의 항차 신고. 시작 시각은 직전 항차의 종료 시각과 정확히 같아야 한다.
/// [operator s w, deal w, vessel w, voyage w, system]
fn file_voyage(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [op, deal_a, ves_a, voy_a, _sys, ..] = ac else { return Err(E::BadAccount.into()) };
    let (start, end, dist, fuel, hash) = (r.i64()?, r.i64()?, r.u64()?, r.u64()?, r.b32()?);
    r.end()?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    ok(d.status == ACTIVE, E::BadStatus)?;
    let s: &mut Vessel = load(ves_a, pid, D_VESSEL)?;
    ok(&s.deal == deal_a.key(), E::BadAccount)?;
    role(op, &s.operator)?;
    ok(start == s.last_end, E::VoyageGap)?;
    ok(end > start && end <= Clock::get()?.unix_timestamp, E::VoyageTime)?;
    ok(dist <= 100_000 && fuel <= 100_000_000, E::ParamRange)?;
    create::<Voyage>(op, voy_a, pid, &[b"voyage", ves_a.key(), &s.next_seq.to_le_bytes()], D_VOYAGE)?;
    let y: &mut Voyage = load(voy_a, pid, D_VOYAGE)?;
    y.vessel = *ves_a.key(); y.seq = s.next_seq; y.start = start; y.end = end;
    y.dist_nm = dist; y.op_fuel_kg = fuel; y.data_hash = hash; y.state = V_FILED;
    s.last_end = end;
    s.next_seq = add(s.next_seq, 1)?;
    d.open_voyages = add(d.open_voyages, 1)?;
    event(b"filed", deal_a.key(), s.imo, y.seq, fuel);
    Ok(())
}

/// 기준선(kg) = 거리 × 기준원단위 × (속력/기준속력)^2 × 적재보정 × 기상보정
fn baseline(s: &Vessel, y: &Voyage, dist: u64, load_bps: u64, wx_bps: u64) -> R<u64> {
    let secs = (y.end - y.start) as u128;
    if secs == 0 { return Err(E::Math.into()); }
    // 속력 = 해리 / 시간, 1/100노트 단위
    let v_ckn = (dist as u128) * 100 * 3_600 / secs;
    let vr = s.ref_speed_ckn as u128;
    // 항해 시간을 줄여 적어 기준선을 부풀리지 못하도록 기준속력의 1.25배에서 자른다.
    let cap = vr * 125 / 100;
    let v_ckn = if v_ckn > cap { cap } else { v_ckn };
    let num = (dist as u128) * (s.base_g_per_nm as u128) * v_ckn * v_ckn
        * (load_bps as u128) * (wx_bps as u128);
    let den = vr * vr * 10_000 * 10_000 * 1_000;
    let kg = num / den;
    if kg > i64::MAX as u128 { return Err(E::Math.into()); }
    Ok(kg as u64)
}

/// 검증기관의 독립 측정. 선사 값과 허용 오차를 넘게 다르면 자동 보류된다.
/// [verifier s, deal, vessel, voyage w]
fn attest(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [vf, deal_a, ves_a, voy_a, ..] = ac else { return Err(E::BadAccount.into()) };
    let (fuel, vdist, hash, lb, wb) = (r.u64()?, r.u64()?, r.b32()?, r.u64()?, r.u64()?);
    r.end()?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    role(vf, &d.verifier)?;
    ok(d.status == ACTIVE, E::BadStatus)?;
    let s: &mut Vessel = load(ves_a, pid, D_VESSEL)?;
    ok(&s.deal == deal_a.key(), E::BadAccount)?;
    let y: &mut Voyage = load(voy_a, pid, D_VOYAGE)?;
    ok(&y.vessel == ves_a.key(), E::BadAccount)?;
    ok(y.state == V_FILED, E::VoyageState)?;
    ok(hash == y.data_hash, E::HashMismatch)?;
    ok((8_000..=12_500).contains(&lb) && (8_000..=12_500).contains(&wb) && fuel <= 100_000_000 && vdist <= 100_000, E::FactorRange)?;
    y.vf_fuel_kg = fuel; y.vf_dist_nm = vdist; y.load_bps = lb; y.wx_bps = wb;
    // 연료는 많이 태운 쪽, 거리는 짧은 쪽을 쓴다. 절감량을 부풀리는 방향으로는 움직이지 않는다.
    let dist = if vdist < y.dist_nm { vdist } else { y.dist_nm };
    y.baseline_kg = baseline(s, y, dist, lb, wb)?;
    let used = if fuel > y.op_fuel_kg { fuel } else { y.op_fuel_kg };
    let mut save = y.baseline_kg as i64 - used as i64;
    if save > 0 {
        let cut = mul_div(y.baseline_kg, d.unc_bps, 10_000)? as i64;
        save = if save > cut { save - cut } else { 0 };
    }
    y.saving_kg = save;
    y.attested_at = Clock::get()?.unix_timestamp;
    let diff = fuel.abs_diff(y.op_fuel_kg);
    let lim = mul_div(y.op_fuel_kg, d.tol_bps, 10_000)?;
    let ddiff = vdist.abs_diff(y.dist_nm);
    let dlim = mul_div(y.dist_nm, d.tol_bps, 10_000)?;
    if diff > lim || ddiff > dlim {
        y.state = V_HELD; y.hold_reason = 1;
        event(b"held", deal_a.key(), s.imo, y.seq, diff);
    } else {
        y.state = V_ATTESTED;
        event(b"attest", deal_a.key(), s.imo, y.seq, save as u64);
    }
    Ok(())
}

/// 이의제기. 수량을 가진 권리자는 누구나 기간 안에 항차를 보류시킬 수 있다.
/// [wallet s, deal, vessel, voyage w, holder]
fn dispute(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [w, deal_a, ves_a, voy_a, h_a, ..] = ac else { return Err(E::BadAccount.into()) };
    r.end()?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    let s: &mut Vessel = load(ves_a, pid, D_VESSEL)?;
    let y: &mut Voyage = load(voy_a, pid, D_VOYAGE)?;
    let h: &mut Holder = load(h_a, pid, D_HOLDER)?;
    ok(&s.deal == deal_a.key() && &y.vessel == ves_a.key() && &h.deal == deal_a.key(), E::BadAccount)?;
    role(w, &h.wallet)?;
    ok(h.units > 0, E::Insufficient)?;
    // 해소된 항차를 다시 막지 못하게 해 이의제기가 반복 방해 수단이 되지 않도록 한다.
    ok(y.state == V_ATTESTED && y.resolved == 0, E::VoyageState)?;
    ok(Clock::get()?.unix_timestamp < y.attested_at + d.dispute_secs as i64, E::WindowClosed)?;
    y.state = V_HELD; y.hold_reason = 2;
    event(b"dispute", deal_a.key(), s.imo, y.seq, 0);
    Ok(())
}

/// 보류 해소. 검증기관과 비상권한자가 함께 서명하고, 절감량은 낮추는 쪽으로만 고칠 수 있다.
/// [verifier s, guardian s, deal, vessel, voyage w]
fn resolve(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [vf, gd, deal_a, ves_a, voy_a, ..] = ac else { return Err(E::BadAccount.into()) };
    let fixed = r.i64()?;
    r.end()?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    role(vf, &d.verifier)?;
    role(gd, &d.guardian)?;
    let s: &mut Vessel = load(ves_a, pid, D_VESSEL)?;
    let y: &mut Voyage = load(voy_a, pid, D_VOYAGE)?;
    ok(&s.deal == deal_a.key() && &y.vessel == ves_a.key(), E::BadAccount)?;
    ok(y.state == V_HELD, E::VoyageState)?;
    ok(fixed <= y.saving_kg && fixed >= -100_000_000, E::ParamRange)?;
    y.saving_kg = fixed;
    y.state = V_ATTESTED;
    y.resolved = 1;
    event(b"resolve", deal_a.key(), s.imo, y.seq, fixed as u64);
    Ok(())
}

/// 이의제기 기간이 지난 항차를 확정한다. 누구나 실행할 수 있다.
/// [anyone s, deal w, vessel w, voyage w]
fn settle(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [any, deal_a, ves_a, voy_a, ..] = ac else { return Err(E::BadAccount.into()) };
    r.end()?;
    signer(any)?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    ok(d.status == ACTIVE, E::BadStatus)?;
    let s: &mut Vessel = load(ves_a, pid, D_VESSEL)?;
    let y: &mut Voyage = load(voy_a, pid, D_VOYAGE)?;
    ok(&s.deal == deal_a.key() && &y.vessel == ves_a.key(), E::BadAccount)?;
    ok(y.state == V_ATTESTED, E::VoyageState)?;
    ok(y.resolved == 1 || Clock::get()?.unix_timestamp >= y.attested_at + d.dispute_secs as i64, E::WindowOpen)?;
    y.state = V_SETTLED;
    s.net_kg = s.net_kg.checked_add(y.saving_kg).ok_or(E::Math)?;
    d.q_net_kg = d.q_net_kg.checked_add(y.saving_kg).ok_or(E::Math)?;
    d.open_voyages = sub(d.open_voyages, 1, E::Math)?;
    event(b"settled", deal_a.key(), s.imo, y.seq, y.saving_kg as u64);
    Ok(())
}

/// 분기 마감. 편입 선박 전부가 분기 말까지 보고했고 미확정 항차가 없어야 한다.
/// [issuer s w, deal w, quarter w, system, vessel...]
fn close_quarter(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [issuer, deal_a, q_a, _sys, fleet @ ..] = ac else { return Err(E::BadAccount.into()) };
    let report = r.b32()?;
    r.end()?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    role(issuer, &d.issuer)?;
    ok(d.status == ACTIVE, E::BadStatus)?;
    let end = d.q_start.checked_add(d.q_len).ok_or(E::Math)?;
    ok(Clock::get()?.unix_timestamp >= end, E::QuarterNotEnded)?;
    ok(d.open_voyages == 0, E::PendingVoyages)?;
    ok(fleet.len() as u64 == d.vessels, E::FleetIncomplete)?;
    let mut i = 0;
    while i < fleet.len() {
        let s: &mut Vessel = load(&fleet[i], pid, D_VESSEL)?;
        ok(&s.deal == deal_a.key(), E::BadAccount)?;
        let mut j = 0;
        while j < i { ok(fleet[j].key() != fleet[i].key(), E::FleetIncomplete)?; j += 1; }
        ok(s.last_end >= end, E::FleetIncomplete)?;
        i += 1;
    }
    let before = d.deficit_kg;
    let net = d.q_net_kg.checked_sub(before as i64).ok_or(E::Math)?;
    let (pool, after) = if net > 0 {
        // kg × 원/t × 몫 / 1000 / 10000
        (mul_div(mul_div(net as u64, d.price_per_t, 1_000)?, d.share_bps, 10_000)?, 0u64)
    } else {
        (0, net.unsigned_abs())
    };
    let (mut rin, mut rout) = (0u64, 0u64);
    let dist = if pool > d.scheduled_q {
        let room = d.reserve_target.saturating_sub(d.reserve);
        let extra = pool - d.scheduled_q;
        rin = if extra < room { extra } else { room };
        pool - rin
    } else {
        let lack = d.scheduled_q - pool;
        rout = if lack < d.reserve { lack } else { d.reserve };
        pool + rout
    };
    d.reserve = add(d.reserve, rin)? - rout;
    d.deficit_kg = after;
    // 단수는 버리지 않고 다음 분기로 넘긴다. dust 는 원의 100만분의 1 단위다.
    let total = (dist as u128) * (SCALE as u128) + d.dust as u128;
    let per = total / d.units_total as u128;
    let acc = (d.acc as u128) + per;
    if acc > u64::MAX as u128 { return Err(E::Math.into()); }
    d.acc = acc as u64;
    d.dust = (total - per * d.units_total as u128) as u64;
    d.distributed = add(d.distributed, dist)?;
    create::<Quarter>(issuer, q_a, pid, &[b"quarter", deal_a.key(), &d.q_index.to_le_bytes()], D_QUARTER)?;
    let q: &mut Quarter = load(q_a, pid, D_QUARTER)?;
    q.deal = *deal_a.key(); q.index = d.q_index; q.start = d.q_start; q.end = end;
    q.net_kg = d.q_net_kg; q.deficit_before = before; q.deficit_after = after;
    q.pool = pool; q.reserve_in = rin; q.reserve_out = rout; q.reserve_after = d.reserve;
    q.distributed = dist; q.report_hash = report;
    d.q_net_kg = 0;
    d.q_index = add(d.q_index, 1)?;
    d.q_start = end;
    event(b"quarter", deal_a.key(), q.index, pool, dist);
    Ok(())
}

/// 권리자 계좌 등록. 실명정보 대신 연계장부 참조 해시만 받는다.
/// [am s w, deal, holder w, wallet, system]
fn register(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [am, deal_a, h_a, wallet, _sys, ..] = ac else { return Err(E::BadAccount.into()) };
    let (class, rh) = (r.u64()?, r.b32()?);
    r.end()?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    role(am, &d.am)?;
    ok(class <= 2 && rh != [0u8; 32], E::ParamRange)?;
    create::<Holder>(am, h_a, pid, &[b"holder", deal_a.key(), wallet.key()], D_HOLDER)?;
    let h: &mut Holder = load(h_a, pid, D_HOLDER)?;
    h.deal = *deal_a.key(); h.wallet = *wallet.key(); h.class = class; h.ref_hash = rh; h.acc_paid = d.acc;
    event(b"holder", deal_a.key(), class, 0, 0);
    Ok(())
}

/// 배정. [issuer s, deal w, holder w]
fn allot(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [issuer, deal_a, h_a, ..] = ac else { return Err(E::BadAccount.into()) };
    let n = r.u64()?;
    r.end()?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    role(issuer, &d.issuer)?;
    ok(d.status == SETUP, E::BadStatus)?;
    let h: &mut Holder = load(h_a, pid, D_HOLDER)?;
    ok(&h.deal == deal_a.key(), E::BadAccount)?;
    let total = add(d.units_allotted, n)?;
    ok(n > 0 && total <= d.units_total, E::OverIssue)?;
    let units = add(h.units, n)?;
    if h.class == CLS_RETAIL {
        let krw = mul_div(units, d.unit_price, 1)?;
        let five = mul_div(d.units_total * d.unit_price, FIVE_PCT_BPS, 10_000)?;
        let cap = if five < RETAIL_CAP_KRW { five } else { RETAIL_CAP_KRW };
        ok(krw <= cap, E::SubscribeLimit)?;
    }
    if h.class == CLS_ORIGINATOR { d.originator_units = add(d.originator_units, n)?; }
    h.units = units;
    d.units_allotted = total;
    event(b"allot", deal_a.key(), n, total, h.class);
    Ok(())
}

/// 종목 개시. 발행총량과 배정총량이 같고 위탁자가 5% 이상을 들고 있어야 한다.
/// [issuer s, guardian s, deal w]
fn activate(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [issuer, gd, deal_a, ..] = ac else { return Err(E::BadAccount.into()) };
    r.end()?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    role(issuer, &d.issuer)?;
    role(gd, &d.guardian)?;
    ok(d.status == SETUP, E::BadStatus)?;
    ok(d.vessels > 0, E::FleetIncomplete)?;
    ok(d.units_allotted == d.units_total, E::NotFullyAllotted)?;
    ok(retained(d, d.originator_units)?, E::RetentionBreach)?;
    d.status = ACTIVE;
    event(b"active", deal_a.key(), d.units_total, d.originator_units, d.vessels);
    Ok(())
}
fn retained(d: &Deal, units: u64) -> R<bool> {
    Ok((units as u128) * 10_000 >= (d.units_total as u128) * (FIVE_PCT_BPS as u128))
}
/// 보유 기간의 배분액을 계좌에 확정한다. 100만분의 1원 단위로 쌓아 1원 미만도 잃지 않는다.
fn accrue(d: &Deal, h: &mut Holder) -> ProgramResult {
    if h.units == 0 { h.acc_paid = d.acc; return Ok(()); }
    let gained = ((d.acc - h.acc_paid) as u128) * (h.units as u128);
    if gained > u64::MAX as u128 { return Err(E::Math.into()); }
    h.payable_micro = add(h.payable_micro, gained as u64)?;
    h.acc_paid = d.acc;
    Ok(())
}

/// 계좌대체. 계좌관리기관만 기재를 요청할 수 있다.
/// [am s, wallet s, deal w, from w, to w]
fn transfer(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [am, w, deal_a, f_a, t_a, ..] = ac else { return Err(E::BadAccount.into()) };
    let n = r.u64()?;
    r.end()?;
    ok(f_a.key() != t_a.key(), E::SelfTransfer)?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    role(am, &d.am)?;
    ok(d.status == ACTIVE, E::BadStatus)?;
    let f: &mut Holder = load(f_a, pid, D_HOLDER)?;
    let t: &mut Holder = load(t_a, pid, D_HOLDER)?;
    ok(&f.deal == deal_a.key() && &t.deal == deal_a.key(), E::BadAccount)?;
    role(w, &f.wallet)?;
    ok(f.frozen == 0 && t.frozen == 0, E::Frozen)?;
    ok(n > 0 && f.units >= add(n, f.pledged)?, E::Insufficient)?;
    accrue(d, f)?;
    accrue(d, t)?;
    if f.class == CLS_ORIGINATOR {
        let left = sub(d.originator_units, n, E::Math)?;
        ok(retained(d, left)?, E::RetentionBreach)?;
        d.originator_units = left;
    }
    if t.class == CLS_ORIGINATOR { d.originator_units = add(d.originator_units, n)?; }
    f.units -= n;
    t.units = add(t.units, n)?;
    event(b"move", deal_a.key(), n, f.units, t.units);
    Ok(())
}

/// 질권 설정과 처분제한. [am s, guardian s, deal, holder w]
fn restrict(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [am, gd, deal_a, h_a, ..] = ac else { return Err(E::BadAccount.into()) };
    let (pledged, frozen) = (r.u64()?, r.u64()?);
    r.end()?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    role(am, &d.am)?;
    role(gd, &d.guardian)?;
    let h: &mut Holder = load(h_a, pid, D_HOLDER)?;
    ok(&h.deal == deal_a.key(), E::BadAccount)?;
    ok(pledged <= h.units, E::Insufficient)?;
    ok(frozen <= 1, E::ParamRange)?;
    h.pledged = pledged; h.frozen = frozen;
    event(b"restrict", deal_a.key(), pledged, frozen, h.units);
    Ok(())
}

/// 비상 정지와 재개. [guardian s, deal w]
fn set_status(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [gd, deal_a, ..] = ac else { return Err(E::BadAccount.into()) };
    let st = r.u64()?;
    r.end()?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    role(gd, &d.guardian)?;
    ok((d.status == ACTIVE && st == HALTED) || (d.status == HALTED && st == ACTIVE), E::BadStatus)?;
    d.status = st;
    event(b"status", deal_a.key(), st, 0, 0);
    Ok(())
}

/// 확정 배분액의 지급 기록. 원화는 오프체인으로 나가고 원장에는 지급 참조 해시만 남는다.
/// [am s, deal w, holder w]
fn payout(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [am, deal_a, h_a, ..] = ac else { return Err(E::BadAccount.into()) };
    let pref = r.b32()?;
    r.end()?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    role(am, &d.am)?;
    let h: &mut Holder = load(h_a, pid, D_HOLDER)?;
    ok(&h.deal == deal_a.key(), E::BadAccount)?;
    ok(d.status == ACTIVE, E::BadStatus)?;
    ok(h.frozen == 0, E::Frozen)?;
    accrue(d, h)?;
    let amt = h.payable_micro / SCALE;
    ok(amt > 0, E::NothingDue)?;
    h.payable_micro -= amt * SCALE;
    d.paid = add(d.paid, amt)?;
    let mut b = [0u8; 8];
    b.copy_from_slice(&pref[..8]);
    event(b"payout", deal_a.key(), amt, d.paid, u64::from_le_bytes(b));
    Ok(())
}

/// 검증기관이 응답하지 않을 때의 교체. 새 검증기관은 어떤 선사, 발행 쪽 역할과도 같은 키일 수 없다.
/// [issuer s, guardian s, deal w, new_verifier, vessel...]
fn replace_verifier(pid: &Pubkey, ac: &[AccountInfo], r: &mut Rd) -> ProgramResult {
    let [issuer, gd, deal_a, nv, fleet @ ..] = ac else { return Err(E::BadAccount.into()) };
    r.end()?;
    let d: &mut Deal = load(deal_a, pid, D_DEAL)?;
    role(issuer, &d.issuer)?;
    role(gd, &d.guardian)?;
    ok(fleet.len() as u64 == d.vessels, E::FleetIncomplete)?;
    let n = nv.key();
    ok(n != &d.issuer && n != &d.am && n != &d.guardian, E::RolesNotIndependent)?;
    let mut i = 0;
    while i < fleet.len() {
        let s: &mut Vessel = load(&fleet[i], pid, D_VESSEL)?;
        ok(&s.deal == deal_a.key(), E::BadAccount)?;
        let mut j = 0;
        while j < i { ok(fleet[j].key() != fleet[i].key(), E::FleetIncomplete)?; j += 1; }
        ok(&s.operator != n, E::RolesNotIndependent)?;
        i += 1;
    }
    d.verifier = *n;
    event(b"verifier", deal_a.key(), 0, 0, 0);
    Ok(())
}
