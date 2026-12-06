import glob, os
from pathlib import Path
from playwright.sync_api import sync_playwright
OUT = Path(__file__).parent
EXE = [e for e in sorted(glob.glob(os.path.expanduser('~/AppData/Local/ms-playwright/chromium_headless_shell-*/**/*.exe'), recursive=True)) if 'headless' in os.path.basename(e)][-1]
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=EXE)
    pg = b.new_page(viewport=dict(width=1440, height=900), device_scale_factor=2, color_scheme='light')
    pg.goto('http://127.0.0.1:8738/')
    pg.wait_for_selector('#log li')
    for i in (3, 5, 7):
        pg.click(f'#steps button[data-i="{i}"]')
        pg.wait_for_timeout(1500)
        pg.locator('.fleet').screenshot(path=OUT / f's{i}_fleet.png')
        pg.locator('.log').screenshot(path=OUT / f's{i}_log.png')
        pg.locator('.quarter').screenshot(path=OUT / f's{i}_quarter.png')
    pg.screenshot(path=OUT / 'full.png', clip=dict(x=0, y=0, width=1440, height=980), full_page=True)
    b.close()
