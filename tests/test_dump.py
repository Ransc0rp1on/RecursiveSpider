import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from dump import RecursiveDirectoryDownloader, parse_extensions


DIRECTORIES = {
    "/files/": """
        <html><body><h1>Index of /files</h1>
        <a href="../">Parent Directory</a>
        <a href="?C=N;O=D">Name</a>
        <a href="a.txt">a.txt</a>
        <a href="sub/">sub/</a>
        <a href="../outside/secret.txt">secret</a>
        <a href="disguised">disguised</a>
        </body></html>
    """,
    "/files/sub/": """
        <html><body><h1>Index of /files/sub</h1>
        <a href="../">Parent Directory</a>
        <a href="b.txt">b.txt</a>
        <a href="deep/">deep/</a>
        </body></html>
    """,
    "/files/sub/deep/": """
        <html><body><h1>Index of /files/sub/deep</h1>
        <a href="../">Parent Directory</a>
        <a href="c.txt">c.txt</a>
        </body></html>
    """,
    "/outside/": """
        <html><body><a href="secret.txt">secret.txt</a></body></html>
    """,
}

FILES = {
    "/files/a.txt": (b"alpha", "text/plain"),
    "/files/sub/b.txt": (b"beta", "text/plain"),
    "/files/sub/deep/c.txt": (b"gamma", "text/plain"),
    "/files/disguised": (b"<html><title>Index of /files/disguised</title></html>", "text/html"),
    "/outside/secret.txt": (b"SECRET-OUTSIDE-SCOPE", "text/plain"),
}


class TestHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        path = urlparse(self.path).path
        if path in DIRECTORIES:
            body = DIRECTORIES[path].encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path in FILES:
            body, ctype = FILES[path]
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


class RecursiveSpiderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), TestHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.port}/files/"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def make_downloader(self, tmpdir, **kwargs):
        defaults = dict(
            base_url=self.base_url,
            output_dir=tmpdir,
            delay=0,
            max_threads=2,
            retries=0,
            quiet=True,
        )
        defaults.update(kwargs)
        return RecursiveDirectoryDownloader(**defaults)

    def test_recursive_download_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = self.make_downloader(tmp)
            d.start_download()
            d.generate_report(json_report=True)

            self.assertEqual(len(d.scanned_dirs), 3)
            self.assertEqual(len(d.downloaded_files), 3)
            self.assertEqual(len(d.failed_downloads), 0)
            self.assertIn("disguised", " ".join(d.skipped_files))

            self.assertEqual(Path(tmp, "files/a.txt").read_text(), "alpha")
            self.assertEqual(Path(tmp, "files/sub/b.txt").read_text(), "beta")
            self.assertEqual(Path(tmp, "files/sub/deep/c.txt").read_text(), "gamma")
            self.assertFalse(os.path.exists(os.path.join(tmp, "outside/secret.txt")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "files/disguised")))

            with open(os.path.join(tmp, "download_report.json")) as f:
                report = json.load(f)
            self.assertEqual(report["version"], "2.0.0")
            self.assertEqual(report["stats"]["files_downloaded"], 3)

    def test_dry_run_does_not_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = self.make_downloader(tmp, dry_run=True)
            d.start_download()
            d.generate_report()
            self.assertEqual(len(d.planned_files), 4)
            self.assertEqual(len(d.downloaded_files), 0)
            self.assertFalse(os.path.exists(os.path.join(tmp, "files/a.txt")))

    def test_max_depth(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = self.make_downloader(tmp, max_depth=1)
            d.start_download()
            downloaded_paths = {urlparse(u).path for u in d.downloaded_files}
            self.assertIn("/files/a.txt", downloaded_paths)
            self.assertIn("/files/sub/b.txt", downloaded_paths)
            self.assertNotIn("/files/sub/deep/c.txt", downloaded_paths)

    def test_extension_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = self.make_downloader(tmp, include_ext=parse_extensions("txt"))
            d.start_download()
            self.assertEqual({urlparse(u).path for u in d.downloaded_files},
                             {"/files/a.txt", "/files/sub/b.txt", "/files/sub/deep/c.txt"})
            self.assertEqual(len(d.skipped_files), 0)

    def test_existing_file_skip_and_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "files/a.txt")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w") as f:
                f.write("old")

            d = self.make_downloader(tmp)
            d.start_download()
            self.assertIn("http://127.0.0.1:%d/files/a.txt" % self.port, d.skipped_files)
            self.assertEqual(Path(target).read_text(), "old")

        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "files/a.txt")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w") as f:
                f.write("old")

            d = self.make_downloader(tmp, overwrite=True)
            d.start_download()
            self.assertEqual(Path(target).read_text(), "alpha")

    def test_path_safety_and_query_dedupe(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = self.make_downloader(tmp)
            outside = d.get_local_path("http://example.com/files/../../etc/passwd")
            self.assertTrue(outside.startswith(os.path.abspath(tmp)))
            self.assertNotIn("..", outside)
            q1 = d.get_local_path("http://example.com/files/dl.php?id=1")
            q2 = d.get_local_path("http://example.com/files/dl.php?id=2")
            self.assertNotEqual(q1, q2)

    def test_parse_extensions(self):
        self.assertEqual(parse_extensions("pdf, .ZIP , txt"), {".pdf", ".zip", ".txt"})
        self.assertEqual(parse_extensions(""), set())


if __name__ == "__main__":
    unittest.main()
