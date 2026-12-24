#!/usr/bin/env python3
"""RecursiveSpider - recursively download files from open web directory listings."""

import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from queue import Queue
from urllib.parse import unquote, urljoin, urlparse

import requests
import urllib3
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

__version__ = "2.0.0"

DEFAULT_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
HTML_SUFFIXES = (".html", ".htm", ".xhtml")


def parse_extensions(value):
    """Parse a comma-separated extension list into normalized suffixes."""
    if not value:
        return set()
    exts = set()
    for raw in value.split(","):
        ext = raw.strip().lower()
        if not ext:
            continue
        if not ext.startswith("."):
            ext = "." + ext
        exts.add(ext)
    return exts


def sanitize_filename_part(part):
    """Remove characters that are unsafe in file names."""
    sanitized = re.sub(r'[\x00-\x1f<>:"|?*]', "_", part)
    sanitized = sanitized.rstrip(" .")
    return sanitized or "_"


class RecursiveDirectoryDownloader:
    def __init__(
        self,
        base_url,
        output_dir="./downloaded_files",
        delay=1.0,
        max_threads=3,
        verify_ssl=False,
        timeout=30,
        retries=3,
        max_depth=0,
        include_ext=None,
        exclude_ext=None,
        user_agent=DEFAULT_USER_AGENT,
        overwrite=False,
        dry_run=False,
        quiet=False,
        allow_outside_scope=False,
        session=None,
    ):
        self.base_url = base_url.rstrip("/") + "/"
        self.output_dir = output_dir
        self.output_dir_abs = os.path.abspath(output_dir)
        self.delay = max(0.0, float(delay))
        self.verify_ssl = verify_ssl
        self.timeout = timeout
        self.retries = max(0, int(retries))
        self.max_depth = max(0, int(max_depth))
        self.include_ext = {e.lower() for e in (include_ext or set())}
        self.exclude_ext = {e.lower() for e in (exclude_ext or set())}
        self.overwrite = overwrite
        self.dry_run = dry_run
        self.quiet = quiet
        self.allow_outside_scope = allow_outside_scope

        parsed_base = urlparse(self.base_url)
        self.base_netloc = parsed_base.netloc.lower()
        base_path = parsed_base.path or "/"
        self.base_root = base_path if base_path.endswith("/") else base_path + "/"

        self.max_threads = max(1, int(max_threads))
        self.session = session or self._build_session(user_agent)

        self.downloaded_files = set()
        self.skipped_files = set()
        self.failed_downloads = set()
        self.planned_files = set()
        self.scanned_dirs = set()
        self.known_files = set()
        self.failed_directories = set()

        self.file_queue = Queue()
        self.stop_event = threading.Event()
        self._lock = threading.Lock()
        self._rate_lock = threading.Lock()
        self._last_request = 0.0
        self._start_time = None
        self._duration = 0.0

    def _build_session(self, user_agent):
        session = requests.Session()
        session.headers.update({"User-Agent": user_agent})
        if self.retries:
            retry = Retry(
                total=self.retries,
                connect=self.retries,
                read=self.retries,
                status=self.retries,
                backoff_factor=0.5,
                status_forcelist=RETRY_STATUS_CODES,
                allowed_methods=frozenset(["GET", "HEAD"]),
                raise_on_status=False,
            )
            adapter = HTTPAdapter(
                max_retries=retry,
                pool_connections=self.max_threads,
                pool_maxsize=self.max_threads,
            )
            session.mount("http://", adapter)
            session.mount("https://", adapter)
        return session

    def log(self, message):
        if not self.quiet:
            print(message, flush=True)

    def _throttle(self):
        """Enforce a minimum delay between outgoing requests across all threads."""
        if self.delay <= 0:
            return
        with self._rate_lock:
            now = time.monotonic()
            wait = self.delay - (now - self._last_request)
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()

    def is_in_scope(self, url):
        """Keep crawling within the base URL path/domain unless explicitly disabled."""
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        if self.allow_outside_scope:
            return True
        if parsed.netloc.lower() != self.base_netloc:
            return False
        path = parsed.path or "/"
        return path == self.base_root.rstrip("/") or path.startswith(self.base_root)

    def _file_allowed(self, url):
        suffix = os.path.splitext(urlparse(url).path.lower())[1]
        if self.include_ext and suffix not in self.include_ext:
            return False
        if suffix in self.exclude_ext:
            return False
        return True

    def parse_directory_listing(self, html_content, base_url):
        """Parse a directory listing and extract in-scope files and subdirectories."""
        soup = BeautifulSoup(html_content, "html.parser")
        items = {"files": [], "directories": []}

        page_url = base_url if base_url.endswith("/") else base_url + "/"
        for link in soup.find_all("a", href=True):
            href = (link.get("href") or "").strip()
            if not href or href.startswith(("#", "?", "javascript:", "mailto:", "tel:")):
                continue
            if href in ("..", "../", "./", "/"):
                continue
            if "Parent Directory" in link.get_text():
                continue

            full_url = urljoin(page_url, href)
            parsed = urlparse(full_url)
            if parsed.scheme not in ("http", "https"):
                continue
            full_url = parsed._replace(fragment="").geturl()

            if not self.is_in_scope(full_url):
                continue
            if full_url.rstrip("/") == page_url.rstrip("/"):
                continue

            if parsed.path.endswith("/"):
                items["directories"].append(full_url)
            elif self._file_allowed(full_url):
                items["files"].append(full_url)

        items["files"] = list(dict.fromkeys(items["files"]))
        items["directories"] = list(dict.fromkeys(items["directories"]))
        return items

    def get_directory_contents(self, url):
        """Fetch and parse one directory listing."""
        if self.stop_event.is_set():
            return {"files": [], "directories": []}
        try:
            self.log(f"Scanning directory: {url}")
            self._throttle()
            response = self.session.get(url, timeout=self.timeout, verify=self.verify_ssl)
            response.raise_for_status()
            return self.parse_directory_listing(response.text, response.url)
        except Exception as e:
            self.log(f"Error scanning {url}: {e}")
            with self._lock:
                self.failed_directories.add(url)
            return {"files": [], "directories": []}

    def get_local_path(self, url):
        """Convert a URL into a sanitized local path that cannot escape output_dir."""
        parsed = urlparse(url)
        raw_path = unquote(parsed.path or "/")

        parts = []
        for raw_part in raw_path.replace("\\", "/").split("/"):
            part = raw_part.strip()
            if part in ("", ".", ".."):
                continue
            part = sanitize_filename_part(part)
            if part:
                parts.append(part)
        if not parts:
            parts = ["index.html"]

        if parsed.query:
            stem, ext = os.path.splitext(parts[-1])
            digest = hashlib.sha1(parsed.query.encode("utf-8")).hexdigest()[:8]
            parts[-1] = f"{stem}__{digest}{ext}"

        candidate = os.path.normpath(os.path.join(self.output_dir_abs, *parts))
        if os.path.commonpath([self.output_dir_abs, candidate]) != self.output_dir_abs:
            raise ValueError(f"Refusing unsafe local path for URL: {url}")
        return candidate

    def download_file(self, file_url, local_path):
        """Download one file atomically into local_path."""
        if self.stop_event.is_set():
            return False
        if not self.overwrite and os.path.exists(local_path):
            self.log(f"File already exists, skipping: {local_path}")
            with self._lock:
                self.skipped_files.add(file_url)
            return True

        tmp_path = local_path + ".part"
        try:
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            self.log(f"Downloading: {file_url}")
            self._throttle()
            response = self.session.get(
                file_url, stream=True, timeout=self.timeout, verify=self.verify_ssl
            )
            response.raise_for_status()

            content_type = response.headers.get("content-type", "").lower()
            chunk_iter = response.iter_content(chunk_size=8192)
            first_chunk = b""
            for chunk in chunk_iter:
                if chunk:
                    first_chunk = chunk
                    break

            if content_type.startswith("text/html") or "text/html" in content_type:
                suffix = os.path.splitext(local_path)[1].lower()
                if "index of" in first_chunk.decode("utf-8", "ignore").lower() and suffix not in HTML_SUFFIXES:
                    self.log(f"Skipping directory listing disguised as file: {file_url}")
                    with self._lock:
                        self.skipped_files.add(file_url)
                    return False

            with open(tmp_path, "wb") as f:
                if first_chunk:
                    f.write(first_chunk)
                for chunk in chunk_iter:
                    if chunk:
                        f.write(chunk)

            if not os.path.exists(tmp_path) or os.path.getsize(tmp_path) <= 0:
                raise Exception("Downloaded file is empty or doesn't exist")

            os.replace(tmp_path, local_path)
            with self._lock:
                self.downloaded_files.add(file_url)
            self.log(f"✓ Successfully downloaded: {os.path.basename(local_path)}")
            return True

        except Exception as e:
            self.log(f"✗ Failed to download {file_url}: {e}")
            with self._lock:
                self.failed_downloads.add(file_url)
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            return False

    def worker(self):
        """Consume download jobs from the queue."""
        while True:
            item = self.file_queue.get()
            try:
                if item is None:
                    return
                if self.stop_event.is_set():
                    continue
                file_url, local_path = item
                self.download_file(file_url, local_path)
            finally:
                self.file_queue.task_done()

    def _enqueue_file(self, file_url):
        with self._lock:
            if file_url in self.known_files:
                return
            self.known_files.add(file_url)

        local_path = self.get_local_path(file_url)
        if self.dry_run:
            with self._lock:
                self.planned_files.add(file_url)
            self.log(f"[dry-run] Would download: {file_url} -> {local_path}")
            return
        self.file_queue.put((file_url, local_path))

    def crawl_directory(self, url, depth=0):
        """Iteratively crawl a directory tree up to max_depth (0 = unlimited)."""
        stack = [(url, depth)]
        while stack and not self.stop_event.is_set():
            current_url, current_depth = stack.pop()
            with self._lock:
                if current_url in self.scanned_dirs:
                    continue
                self.scanned_dirs.add(current_url)

            contents = self.get_directory_contents(current_url)

            for file_url in contents["files"]:
                self._enqueue_file(file_url)

            if self.max_depth > 0 and current_depth >= self.max_depth:
                continue
            for dir_url in reversed(contents["directories"]):
                with self._lock:
                    already_scanned = dir_url in self.scanned_dirs
                if not already_scanned:
                    self.log(f"Found subdirectory: {dir_url}")
                    stack.append((dir_url, current_depth + 1))

    def start_download(self):
        """Run the crawl and download session."""
        self._start_time = time.time()
        threads = []
        try:
            if not self.dry_run:
                for _ in range(self.max_threads):
                    t = threading.Thread(target=self.worker, daemon=True)
                    t.start()
                    threads.append(t)

            self.log("Starting recursive directory crawl...")
            self.crawl_directory(self.base_url)

            if not self.dry_run:
                self.file_queue.join()
        finally:
            self.stop_event.set()
            if not self.dry_run:
                for _ in range(self.max_threads):
                    self.file_queue.put(None)
                for t in threads:
                    t.join(timeout=5)
            self._duration = time.time() - self._start_time

    def generate_report(self, json_report=False):
        """Write text (and optionally JSON) report to the output directory."""
        os.makedirs(self.output_dir, exist_ok=True)
        report_path = os.path.join(self.output_dir, "download_report.txt")

        with open(report_path, "w", encoding="utf-8") as f:
            f.write("RecursiveSpider Download Report\n")
            f.write("=" * 60 + "\n")
            f.write(f"Tool Version: {__version__}\n")
            f.write(f"Generated: {datetime.now(timezone.utc).isoformat()}\n")
            f.write(f"Base URL: {self.base_url}\n")
            f.write(f"Total directories scanned: {len(self.scanned_dirs)}\n")
            f.write(f"Total files downloaded: {len(self.downloaded_files)}\n")
            f.write(f"Total files skipped (existing/listing): {len(self.skipped_files)}\n")
            f.write(f"Total failed downloads: {len(self.failed_downloads)}\n")
            if self.dry_run:
                f.write(f"Total files planned (dry-run): {len(self.planned_files)}\n")
            f.write(f"Failed directories: {len(self.failed_directories)}\n")
            f.write(f"Output directory: {self.output_dir}\n")
            f.write(f"SSL Verification: {'Enabled' if self.verify_ssl else 'Disabled'}\n")
            f.write(f"Duration: {self._duration:.2f}s\n")
            f.write(f"Max depth: {self.max_depth if self.max_depth else 'unlimited'}\n\n")

            f.write("Scanned directories:\n")
            for directory in sorted(self.scanned_dirs):
                f.write(f"  📁 {directory}\n")

            f.write("\nDownloaded files:\n")
            for file_url in sorted(self.downloaded_files):
                f.write(f"  ✓ {file_url}\n")

            if self.skipped_files:
                f.write("\nSkipped files:\n")
                for file_url in sorted(self.skipped_files):
                    f.write(f"  - {file_url}\n")

            if self.dry_run:
                f.write("\nPlanned files (dry-run):\n")
                for file_url in sorted(self.planned_files):
                    f.write(f"  → {file_url}\n")

            if self.failed_downloads:
                f.write("\nFailed downloads:\n")
                for file_url in sorted(self.failed_downloads):
                    f.write(f"  ✗ {file_url}\n")

            if self.failed_directories:
                f.write("\nFailed directories:\n")
                for directory in sorted(self.failed_directories):
                    f.write(f"  ✗ {directory}\n")

        if json_report:
            json_path = os.path.join(self.output_dir, "download_report.json")
            data = {
                "version": __version__,
                "base_url": self.base_url,
                "output_dir": self.output_dir,
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "duration_seconds": round(self._duration, 2),
                "verify_ssl": self.verify_ssl,
                "dry_run": self.dry_run,
                "stats": {
                    "directories_scanned": len(self.scanned_dirs),
                    "files_downloaded": len(self.downloaded_files),
                    "files_skipped": len(self.skipped_files),
                    "downloads_failed": len(self.failed_downloads),
                    "files_planned": len(self.planned_files),
                    "directories_failed": len(self.failed_directories),
                },
                "scanned_directories": sorted(self.scanned_dirs),
                "downloaded_files": sorted(self.downloaded_files),
                "skipped_files": sorted(self.skipped_files),
                "failed_downloads": sorted(self.failed_downloads),
                "planned_files": sorted(self.planned_files),
                "failed_directories": sorted(self.failed_directories),
            }
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)

        print(f"\nReport generated: {report_path}")
        if json_report:
            print(f"JSON report generated: {os.path.join(self.output_dir, 'download_report.json')}")
        return report_path


def build_parser():
    parser = argparse.ArgumentParser(
        description="RecursiveSpider - recursively download files from open directory listings"
    )
    parser.add_argument("url", help="Base URL to download from")
    parser.add_argument(
        "-o", "--output", default="./downloaded_files",
        help="Output directory (default: ./downloaded_files)",
    )
    parser.add_argument(
        "-d", "--delay", type=float, default=1.0,
        help="Minimum delay between requests in seconds (default: 1)",
    )
    parser.add_argument(
        "-t", "--threads", type=int, default=3,
        help="Maximum number of concurrent downloads (default: 3)",
    )
    parser.add_argument(
        "--timeout", type=float, default=30,
        help="Per-request timeout in seconds (default: 30)",
    )
    parser.add_argument(
        "--retries", type=int, default=3,
        help="Number of retries for failed requests (default: 3)",
    )
    parser.add_argument(
        "--max-depth", type=int, default=0,
        help="Maximum directory depth to crawl; 0 = unlimited (default: 0)",
    )
    parser.add_argument(
        "--include-ext", default="",
        help="Comma-separated file extensions to include (e.g. pdf,zip,sql)",
    )
    parser.add_argument(
        "--exclude-ext", default="",
        help="Comma-separated file extensions to exclude (e.g. jpg,png,css)",
    )
    parser.add_argument(
        "--user-agent", default=DEFAULT_USER_AGENT,
        help="Custom User-Agent header",
    )
    parser.add_argument(
        "--verify-ssl", action="store_true",
        help="Verify SSL certificates (disabled by default)",
    )
    parser.add_argument(
        "--overwrite", action="store_true",
        help="Re-download files that already exist locally",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Crawl and list files without downloading them",
    )
    parser.add_argument(
        "--json-report", action="store_true",
        help="Also write download_report.json next to the text report",
    )
    parser.add_argument(
        "--allow-outside-scope", action="store_true",
        help="Allow following links outside the base domain/path (off by default)",
    )
    parser.add_argument(
        "-q", "--quiet", action="store_true",
        help="Suppress per-file progress output",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.url.lower().startswith(("http://", "https://")):
        parser.error("URL must start with http:// or https://")
    if args.threads < 1:
        parser.error("--threads must be at least 1")
    if args.delay < 0:
        parser.error("--delay must be 0 or greater")
    if args.retries < 0:
        parser.error("--retries must be 0 or greater")
    if args.max_depth < 0:
        parser.error("--max-depth must be 0 or greater")

    downloader = RecursiveDirectoryDownloader(
        base_url=args.url,
        output_dir=args.output,
        delay=args.delay,
        max_threads=args.threads,
        verify_ssl=args.verify_ssl,
        timeout=args.timeout,
        retries=args.retries,
        max_depth=args.max_depth,
        include_ext=parse_extensions(args.include_ext),
        exclude_ext=parse_extensions(args.exclude_ext),
        user_agent=args.user_agent,
        overwrite=args.overwrite,
        dry_run=args.dry_run,
        quiet=args.quiet,
        allow_outside_scope=args.allow_outside_scope,
    )

    interrupted = False
    try:
        print(f"RecursiveSpider v{__version__}")
        print(f"Starting recursive download from: {args.url}")
        print(f"Output directory: {args.output}")
        print(f"Delay between requests: {args.delay}s")
        print(f"Max concurrent downloads: {args.threads}")
        print(f"SSL Verification: {args.verify_ssl}")
        print("=" * 60)

        downloader.start_download()

    except KeyboardInterrupt:
        interrupted = True
        print("\nDownload interrupted by user")
        downloader.stop_event.set()
    except Exception as e:
        print(f"An error occurred: {e}")
    finally:
        try:
            downloader.generate_report(json_report=args.json_report)
        except Exception as e:
            print(f"Failed to generate report: {e}")

    print("\nDownload completed!")
    print(f"Directories scanned: {len(downloader.scanned_dirs)}")
    print(f"Successfully downloaded: {len(downloader.downloaded_files)} files")
    print(f"Skipped: {len(downloader.skipped_files)} files")
    print(f"Failed downloads: {len(downloader.failed_downloads)} files")
    if downloader.dry_run:
        print(f"Planned (dry-run): {len(downloader.planned_files)} files")
    print(f"Duration: {downloader._duration:.2f}s")

    if interrupted:
        return 130
    return 1 if downloader.failed_downloads else 0


if __name__ == "__main__":
    sys.exit(main())
