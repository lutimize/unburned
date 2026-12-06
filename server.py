"""로컬 실행: python server.py [port]. 정적 파일과 /api/run 을 127.0.0.1 에서만 연다."""
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / 'api'))
from run import handler  # noqa: E402


class H(SimpleHTTPRequestHandler):
    def do_POST(self):
        if self.path != '/api/run':
            return self.send_error(404)
        handler.do_POST(self)

    reply = handler.reply
    log_message = handler.log_message


if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8737
    print(f'http://127.0.0.1:{port}', flush=True)
    ThreadingHTTPServer(('127.0.0.1', port), partial(H, directory=str(Path(__file__).parent / 'public'))).serve_forever()
