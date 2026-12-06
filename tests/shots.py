"""헤드리스 브라우저로 장면을 끝까지 눌러 보고 화면을 저장한다. python tests/shots.py [port]"""
import glob
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else '8737'
OUT = Path(__file__).parents[1] / 'shots'
EXE = sorted(glob.glob(os.path.expanduser('~/AppData/Local/ms-playwright/chromium_headless_shell-*/**/*.exe'), recursive=True))
EXE = [e for e in EXE if 'headless' in os.path.basename(e)][-1]
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=EXE)
    errs = []
    for name, w, h, dark in (('d', 1440, 900, False), ('dark', 1440, 900, True), ('m', 375, 812, False)):
        pg = b.new_page(viewport=dict(width=w, height=h), color_scheme='dark' if dark else 'light')
        pg.on('console', lambda m: m.type == 'error' and errs.append(m.text))
        pg.on('pageerror', lambda e: errs.append(str(e)))
        pg.goto(f'http://127.0.0.1:{PORT}/')
        pg.wait_for_selector('#log li')
        for i in range(9):
            if i:
                pg.click('#next')
                pg.wait_for_function(f"document.querySelectorAll('#steps button')[{i}].classList.contains('now') && !document.querySelector('#reset').disabled")
                pg.wait_for_timeout(900)
            ov = pg.evaluate('document.documentElement.scrollWidth - innerWidth')
            assert ov <= 0, (name, i, ov)
            if name == 'd' or i in (0, 5, 8):
                pg.screenshot(path=OUT / f'{name}_{i}.png', full_page=True)
        if name == 'd':
            pg.check('#tamper')
            assert '불일치' in pg.inner_text('#recon')
            pg.screenshot(path=OUT / 'd_tamper.png', full_page=True)
            pg.click('#reset')
            pg.wait_for_timeout(500)
            pg.fill('[name=shave]', '8')
            pg.click('#form button[type=submit]')
            pg.wait_for_selector('#log li.hd')
            pg.screenshot(path=OUT / 'd_try.png', full_page=True)
    b.close()
    print('console errors:', errs)
