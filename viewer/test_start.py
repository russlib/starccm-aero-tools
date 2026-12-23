import http.client
import json
import re
import threading
import unittest
from pathlib import Path

import start


class ViewerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = start.make_server(0)
        cls.port = cls.server.server_port
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path, host=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request('GET', path, headers={'Host': host or '127.0.0.1:%d' % self.port})
            response = connection.getresponse()
            return response.status, response.getheader('Content-Type', ''), response.read()
        finally:
            connection.close()

    def test_listens_on_this_computer_only(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')

    def test_refuses_other_host_names(self):
        self.assertEqual(self.get('/', host='attacker.example')[0], 403)

    def test_serves_no_listing_or_outside_file(self):
        for path in ('/runs/', '/../start.py', '/%2e%2e/start.py', '/missing.html'):
            with self.subTest(path=path):
                self.assertEqual(self.get(path)[0], 404)
        # Windows Python answers a backslash path with a redirect back inside the site folder.
        status, _, body = self.get('/..%5cstart.py')
        self.assertIn(status, (301, 404))
        self.assertNotIn(b'argparse', body)

    def test_page_scripts_and_styles_load(self):
        status, kind, body = self.get('/')
        self.assertEqual((status, kind), (200, 'text/html; charset=utf-8'))
        links = re.findall(r'(?:src|href)="([^":#?]+\.(js|css))[^"]*"', body.decode())
        self.assertGreater(len(links), 5)
        for link, suffix in links:
            with self.subTest(link=link):
                status, kind, _ = self.get('/' + link.lstrip('./'))
                self.assertEqual(status, 200)
                self.assertIn('javascript' if suffix == 'js' else 'css', kind)

    def test_example_run_is_complete(self):
        folder = start.SITE / 'runs' / 'example'
        run = json.loads((folder / 'run.json').read_text(encoding='utf-8'))
        for name in run['files']:
            with self.subTest(name=name):
                status, kind, body = self.get('/runs/example/' + name)
                self.assertEqual((status, kind), (200, 'application/json'))
                json.loads(body)
        text = ''.join((folder / name).read_text(encoding='utf-8') for name in run['files'])
        images = {path.stem for path in (folder / 'images').glob('*.png')}
        self.assertTrue(images)
        self.assertEqual({stem for stem in images if stem not in text}, set())
        # Every still named in the data has its picture.
        for name in run['files']:
            if '-stills' in name:
                stills = json.loads((folder / name).read_text(encoding='utf-8'))['stills']
                named = {image[size]['sha256'] for group in stills['streamlines'] for image in group['images']
                         for size in ('full', 'web')}
                self.assertTrue(named, name)
                self.assertEqual(named - images, set(), name)


if __name__ == '__main__':
    unittest.main()
