"""시연 영상: 실제 페이지를 눌러 가며 1920x1080 화면을 찍고 자막 띠를 얹는다. 소리는 없다."""
import glob, os, shutil, subprocess, sys
from pathlib import Path
from playwright.sync_api import sync_playwright
D = Path(__file__).parent
F = Path(os.environ['TEMP']) / 'claude' / 'busan-blockchain_render'
shutil.rmtree(F, ignore_errors=True); F.mkdir(parents=True)
EXE = [e for e in sorted(glob.glob(os.path.expanduser('~/AppData/Local/ms-playwright/chromium_headless_shell-*/**/*.exe'), recursive=True)) if 'headless' in os.path.basename(e)][-1]
FF = sorted(glob.glob(os.path.expanduser('~/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_*/ffmpeg-*-full_build/bin/ffmpeg.exe')))[-1]
CSS = '''
html{zoom:1.3}body{overflow:hidden;padding-bottom:96px}
.lead,.say,.go,footer,.bar .status,.skip{display:none!important}
main{padding-top:14px;max-width:none}.scene{margin:0 0 12px}.steps button{font-size:16px}
.bar{height:52px}.panel{padding:16px 20px}
.fleet{grid-column:span 7}.log{grid-column:span 5}.grid{gap:14px}#chart svg{height:410px}#log{font-size:17px}#log small{font-size:15px}.log .hint,.keys{font-size:16px}#chart text{font-size:17px}.sum dt{font-size:16px}.top .quarter,.top .recon,.top .try{visibility:hidden}.quarter table,.recon table{font-size:18px}.quarter th,.recon th{font-size:16px}
#cap{position:fixed;left:0;right:0;bottom:0;height:92px;background:#083c46;color:#fff;display:flex;flex-direction:column;justify-content:center;padding:0 40px;font:700 31px/1.25 Pretendard;letter-spacing:-.02em;z-index:9}
#cap small{font:500 21px/1.3 Pretendard;color:#b9d6d4;letter-spacing:0}
#full{position:fixed;inset:0;background:#083c46;color:#fff;z-index:10;display:flex;flex-direction:column;justify-content:center;padding:0 110px;font-family:Pretendard}
#full h1{color:#fff;font-size:92px;margin:0 0 26px}#full p{font-size:34px;line-height:1.5;color:#cfe4e2;margin:0;max-width:1300px}
.hot{outline:4px solid #b23a2c;outline-offset:3px}#log li.hot{outline:0;box-shadow:inset 0 0 0 3px #b23a2c;margin:0 -2px;padding:9px 8px}
#chart rect.new{animation:none!important}
'''
FPS = 30
segs = []  # (png, seconds)
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=EXE)
    pg = b.new_page(viewport=dict(width=1920, height=1080), color_scheme='light')
    pg.goto('http://127.0.0.1:8738/'); pg.wait_for_selector('#log li')
    pg.add_style_tag(content=CSS)
    pg.evaluate("()=>{const c=document.createElement('div');c.id='cap';document.body.append(c);const f=document.createElement('div');f.id='full';document.body.append(f)}")
    n = 0
    def snap(sec):
        global n
        q = F / f'{n:03d}.png'; pg.screenshot(path=q); segs.append((q, sec)); n += 1
    def need(t):  # 한국어 초당 10자 + 여유
        return max(3.0, len(t.replace(' ', '')) / 10 + 1.2)
    def full(h, t, sec=None):
        pg.evaluate("([h,t])=>{const f=document.getElementById('full');f.style.display='flex';f.innerHTML='<h1>'+h+'</h1><p>'+t+'</p>'}", [h, t])
        snap(sec or need(h + t))
    def cap(t, s, hot=None, scroll=0, sec=None):
        pg.evaluate("([t,s,h,y])=>{document.getElementById('full').style.display='none';document.getElementById('cap').innerHTML=t+'<small>'+s+'</small>';document.querySelectorAll('.hot').forEach(e=>e.classList.remove('hot'));document.body.classList.toggle('top',y===0);if(h)document.querySelectorAll(h).forEach(e=>e.classList.add('hot'));scrollTo(0,y)}", [t, s, hot, scroll])
        pg.wait_for_timeout(120)
        snap(sec or need(t + s))
    def scene(i):
        pg.click(f'#steps button[data-i="{i}"]', force=True)
        pg.wait_for_function(f"document.querySelectorAll('#steps button')[{i}].classList.contains('now') && !document.querySelector('#reset').disabled")
        pg.wait_for_timeout(250)
    full('덜 태운 만큼만 배분됩니다', '선박 탄소저감 설비의 절감을 항차마다 증빙하고, 확인된 양만 배분액으로 확정하는 솔라나 원장 「덜태움」의 시연입니다.')
    full('무엇을 막나', '나쁜 항차 빼기, 연료 줄여 적기, 같은 절감을 두 번 쓰기. 모든 동작은 로컬 솔라나 VM에서 실제 트랜잭션으로 실행됩니다.')
    cap('발행 규칙을 원장에 새깁니다', '일반투자자 한도를 넘긴 배정과 위탁자 보유가 없는 개시가 거절됩니다', '#log li.no')
    scene(1); cap('선사가 신고하고 검증기관이 따로 잽니다', '옅은 막대는 이의제기 기간, 숫자는 순절감 톤')
    scene(2); cap('손실 항차를 건너뛰고 신고해 봅니다', '직전 항차 종료 시각과 이어지지 않아 거절, 같은 기간을 다시 올려도 거절', '#log li.no')
    cap('손실 항차는 그대로 남습니다', '시험선 다의 아래쪽 막대가 손실입니다', '.fleet')
    scene(3); cap('연료를 6% 적게 적어 봅니다', '검증기관 값과 1.5% 넘게 벌어져 항차가 스스로 보류됩니다', '#log li.hd, #log li.no')
    scene(4); cap('권리자가 항차를 멈춰 세웁니다', '보류 중에 절감량을 올려 확정하려는 시도는 거절됩니다', '#log li.no')
    scene(5); cap('빠진 것이 있으면 마감되지 않습니다', '보류가 남은 마감, 한 척을 뺀 마감이 모두 거절됩니다', '#log li.no')
    cap('마감되면 적립한 뒤 배분액이 확정됩니다', '1분기 순절감 220.3톤, 배분 6,000만 원, 적립 7,881만 7,980원 (가상 자료)', '.sum')
    scene(6); cap('의무보유 5%와 기재 권한을 지킵니다', '5%를 깨는 대체, 권한 없는 지갑, 처분제한 계좌가 거절됩니다', '#log li.no')
    scene(7); cap('손실 분기에는 적립금 한도 안에서만 보충합니다', '덜 태우지 못한 78.8톤은 다음 분기 실적에서 먼저 빠집니다', '.fleet')
    y = pg.evaluate("document.querySelector('.quarter').getBoundingClientRect().top + scrollY - 20")
    cap('분기별로 무엇이 들어가고 나갔는지 남습니다', '투자자 몫, 적립, 보충, 확정 배분액과 운용보고서 초안 해시', '.quarter', y)
    scene(8)
    pg.evaluate("document.getElementById('tamper').checked=true;drawRecon()")
    y = pg.evaluate("document.querySelector('.recon').getBoundingClientRect().top + scrollY - 20")
    cap('연계장부를 몰래 고치면 총량이 어긋납니다', '원장에는 이름이 없고 참조 해시와 수량만 있습니다', '.recon', y)
    pg.evaluate("document.getElementById('tamper').checked=false;scrollTo(0,0)")
    scene(0)
    pg.evaluate("document.querySelector('[name=shave]').value=8;document.querySelector('#form').requestSubmit()")
    pg.wait_for_selector('#log li.hd'); pg.wait_for_timeout(300)
    cap('직접 숫자를 바꿔 속여 볼 수도 있습니다', '연료를 8% 줄여 적은 항차가 바로 보류됐습니다', '#log li.hd')
    full('조건을 하나씩 지워 봤습니다', '안전 조건을 지운 변형 프로그램 82개를 테스트가 모두 잡았습니다. 자동 테스트 81개 통과, 원장에 적힌 개인정보 0개.')
    full('증권은 증권 원장에,<br>증빙은 솔라나에', '선박, 권리자, 금액은 모두 시험용 가상 자료이며 투자 권유가 아닙니다.')
    b.close()
X = 0.16
tot = sum(s for _, s in segs) - X * (len(segs) - 1)
cmd = [FF, '-y', '-v', 'error']
for q, s in segs:
    cmd += ['-loop', '1', '-framerate', str(FPS), '-t', f'{s:.3f}', '-i', str(q)]
fc, last, off = '', '0:v', 0
for i in range(1, len(segs)):
    off += segs[i - 1][1] - X
    fc += f'[{last}][{i}:v]xfade=transition=fade:duration={X}:offset={off:.3f}[v{i}];'
    last = f'v{i}'
fc += f'[{last}]format=yuv420p[v]'
out = D / '덜태움_시연영상.mp4'
cmd += ['-filter_complex', fc, '-map', '[v]', '-c:v', 'libx264', '-crf', '18', '-preset', 'slow', '-r', str(FPS), '-movflags', '+faststart', str(out)]
subprocess.run(cmd, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
print('expected', round(tot, 1), out.stat().st_size)
