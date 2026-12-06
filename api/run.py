"""POST /api/run {scenes, custom}. 요청마다 새 로컬 솔라나 VM 을 만들어 다시 실행한다. 저장하는 것이 없다."""
import json
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'chain'))
import demo  # noqa: E402

MAX_BODY = 20_000


def answer(body):
    """(상태코드, 응답) 을 돌려준다. server.py 와 테스트가 함께 쓴다."""
    try:
        req = json.loads(body or b'{}')
        scenes = int(req.get('scenes', 0))
        custom = req.get('custom', [])
        if not 0 <= scenes <= len(demo.Demo.SCENES) or not isinstance(custom, list) or len(custom) > demo.MAX_ACTIONS \
                or not all(isinstance(c, dict) for c in custom):
            raise ValueError('bad request')
    except (ValueError, TypeError, AttributeError):
        return 400, {'error': '요청 형식이 맞지 않습니다.'}
    try:
        return 200, demo.run(scenes, custom)
    except (ValueError, TypeError, OverflowError) as e:
        return 400, {'error': f'입력값을 확인해 주세요. ({e})'}


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get('content-length') or 0)
        if n > MAX_BODY:
            return self.reply(413, {'error': '요청이 너무 큽니다.'})
        self.reply(*answer(self.rfile.read(n)))

    def reply(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('content-type', 'application/json; charset=utf-8')
        self.send_header('cache-control', 'no-store')
        self.send_header('content-length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass
