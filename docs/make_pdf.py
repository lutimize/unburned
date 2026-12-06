import glob, os
from pathlib import Path
from playwright.sync_api import sync_playwright
D = Path(__file__).parent
EXE = [e for e in sorted(glob.glob(os.path.expanduser('~/AppData/Local/ms-playwright/chromium_headless_shell-*/**/*.exe'), recursive=True)) if 'headless' in os.path.basename(e)][-1]
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=EXE)
    pg = b.new_page(viewport=dict(width=1280, height=720))
    pg.goto((D / 'deck.html').as_uri())
    pg.wait_for_timeout(800)
    for i, o in enumerate(pg.evaluate("[...document.querySelectorAll('.p')].map(s=>{let r=s.getBoundingClientRect(),m=0;s.querySelectorAll('*').forEach(e=>{let q=e.getBoundingClientRect();m=Math.max(m,q.bottom-r.top)});return [s.scrollHeight,Math.round(m)]})")):
        print(i + 1, o)
    pg.pdf(path=D / '덜태움_프로젝트_소개서.pdf', width='1280px', height='720px', print_background=True)
    b.close()
