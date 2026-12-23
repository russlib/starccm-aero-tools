#!/usr/bin/env python3
"""Show finished runs in your browser. Nothing is uploaded.

  python viewer/start.py              open the example run
  python viewer/start.py --run NAME   open viewer/site/runs/NAME

The page is served to this computer only. Press Ctrl+C or close the window to stop.
"""
import argparse
import functools
import http.server
import re
import threading
import webbrowser
from pathlib import Path

SITE = Path(__file__).resolve().parent / 'site'
RUN = r'[a-z0-9]+(?:-[a-z0-9]+)*'
# Windows can register .js as text/plain, which browsers refuse to run.
TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
         '.json': 'application/json', '.png': 'image/png', '.woff2': 'font/woff2', '.txt': 'text/plain; charset=utf-8'}
POLICY = ("default-src 'self'; img-src 'self' data:; frame-src https://www.youtube-nocookie.com; "
          "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.allowed():
            super().do_GET()

    def do_HEAD(self):
        if self.allowed():
            super().do_HEAD()

    def allowed(self):
        """Answer only requests addressed to this computer, so another website cannot read your results."""
        if self.headers.get('Host', '') in ('127.0.0.1:%d' % self.server.server_port, 'localhost:%d' % self.server.server_port):
            return True
        self.send_error(403)
        return False

    def list_directory(self, path):
        self.send_error(404)

    def guess_type(self, path):
        return TYPES.get(Path(path).suffix.lower(), 'application/octet-stream')

    def end_headers(self):
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('Content-Security-Policy', POLICY)
        self.send_header('X-Content-Type-Options', 'nosniff')
        super().end_headers()

    def log_message(self, *args):
        pass


def make_server(port=8765, site=SITE):
    handler = functools.partial(Handler, directory=str(site))
    try:
        return http.server.ThreadingHTTPServer(('127.0.0.1', port), handler)
    except OSError:   # the port is taken: let the system pick a free one
        return http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--run', default='example', help='folder name in viewer/site/runs')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-browser', action='store_true', help='only print the address')
    args = parser.parse_args()
    if not re.fullmatch(RUN, args.run) or not (SITE / 'runs' / args.run / 'run.json').is_file():
        raise SystemExit('No run called %r in %s' % (args.run, SITE / 'runs'))
    server = make_server(args.port)
    address = 'http://127.0.0.1:%d/?run=%s' % (server.server_port, args.run)
    print('Viewer open at %s\nClose this window to stop it.' % address, flush=True)
    if not args.no_browser:
        threading.Timer(0.3, webbrowser.open, [address]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
