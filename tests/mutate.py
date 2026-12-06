"""안전 조건을 하나씩 지워 다시 빌드하고, 테스트가 실제로 깨지는지 확인한다. 살아남은 변형을 출력한다."""
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
SRC = ROOT / 'program/src/lib.rs'
orig = SRC.read_text(encoding='utf8')
so = ROOT / 'chain/unburned.so'
keep = so.read_bytes()
NO = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
BASH = shutil.which('bash') if sys.platform != 'win32' else r'C:\Program Files\Git\bin\bash.exe'
sites = []
body = orig.index('fn init_deal')
for m in re.finditer(r'\bok\(', orig):
    if m.start() > body:
        sites.append((m.start(), m.end(), 'ok(true || '))
for m in re.finditer(r'    role\([^;]*\)\?;', orig):
    if m.start() > body:
        sites.append((m.start(), m.end(), ''))
alive, killed, broken = [], 0, 0
try:
    for a, b, new in sites:
        SRC.write_text(orig[:a] + new + orig[b:], encoding='utf8', newline='\n')
        r = subprocess.run([BASH, str(ROOT / 'build.sh')], capture_output=True, creationflags=NO)
        line = orig.count('\n', 0, a) + 1
        if r.returncode:
            broken += 1
            alive.append(f'{line}: build failed')
            continue
        t = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-x', str(ROOT / 'tests/test_program.py')],
                           capture_output=True, creationflags=NO)
        if t.returncode == 0:
            alive.append(f'{line}: {orig[a:orig.index(chr(10), a)].strip()}')
        else:
            killed += 1
finally:
    SRC.write_text(orig, encoding='utf8', newline='\n')
    so.write_bytes(keep)
print(f'{len(sites)} mutants, killed {killed}, build failed {broken}, survived {len(alive) - broken}')
print('\n'.join(alive))
