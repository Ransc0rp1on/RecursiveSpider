# 🕷️ RecursiveSpider

**v2.0.0** — A fast, multi-threaded recursive directory downloader that crawls open web directory listings (Apache/Nginx/Lighttpd) and downloads all files while preserving the original folder structure.

RecursiveSpider is ideal for:
- Authorized web security assessments
- OSINT data extraction
- Backups of publicly accessible directory listings
- Automating large file collection tasks

> ⚠️ Only download data you are authorized to access. You are responsible for complying with applicable laws and the target's terms of service.

---

## ✨ Features

- 🔍 **Recursive crawling** of directory listings with optional depth limit
- 🔄 **Preserves directory structure** exactly as on the server
- ⚡ **Multi-threaded downloads** (configurable)
- 🧭 **Automatic detection of subdirectories & files**
- 🛡️ **Retries with backoff** for transient HTTP errors (429/5xx)
- 🎯 **File filtering** by include/exclude extensions
- 🧪 **Dry-run mode** to preview what would be downloaded
- 📊 **Text + optional JSON report** with full statistics
- 📁 **Safe local paths** — sanitized, path-traversal protected, query-string aware
- ⏱️ **Global request throttling** across crawler and download threads
- 🔒 **SSL verification optional** (disabled by default)
- 📦 Works on Windows, Linux, and macOS
- 🧹 Atomic downloads via `.part` files; partial files are cleaned up on failure

---

## 📥 Installation

```bash
git clone https://github.com/Ransc0rp1on/RecursiveSpider.git
cd RecursiveSpider
pip install -r requirements.txt
```

## 🚀 Usage

Basic usage:

```bash
python dump.py http://example.com/files
```

Custom output directory:

```bash
python dump.py http://example.com/files -o ./my_downloads
```

Slower requests (to avoid detection):

```bash
python dump.py http://example.com/files -d 2
```

Single-threaded download:

```bash
python dump.py http://example.com/files -t 1
```

Preview files without downloading:

```bash
python dump.py http://example.com/files --dry-run --json-report -o ./preview
```

Only download specific file types, limited depth:

```bash
python dump.py http://example.com/files --include-ext pdf,zip,sql --max-depth 2
```

Exclude images and stylesheets:

```bash
python dump.py http://example.com/files --exclude-ext jpg,png,gif,css,js
```

Show version:

```bash
python dump.py --version
```

## ⚙️ Options

| Option | Description | Default |
|---|---|---|
| `url` | Base URL to crawl | required |
| `-o, --output` | Output directory | `./downloaded_files` |
| `-d, --delay` | Minimum delay between requests (seconds) | `1` |
| `-t, --threads` | Maximum concurrent downloads | `3` |
| `--timeout` | Per-request timeout (seconds) | `30` |
| `--retries` | Retries for failed requests | `3` |
| `--max-depth` | Max directory depth to crawl (`0` = unlimited) | `0` |
| `--include-ext` | Comma-separated extensions to include | all |
| `--exclude-ext` | Comma-separated extensions to exclude | none |
| `--user-agent` | Custom User-Agent header | browser UA |
| `--verify-ssl` | Enable SSL certificate verification | disabled |
| `--overwrite` | Re-download files that already exist | off |
| `--dry-run` | Crawl and list files without downloading | off |
| `--json-report` | Also write `download_report.json` | off |
| `--allow-outside-scope` | Follow links outside base domain/path | off |
| `-q, --quiet` | Suppress per-file progress output | off |
| `--version` | Show tool version | — |

## 📄 Reports

A report is always written to `<output>/download_report.txt` containing scanned directories, downloaded files, skipped files, failed files, failed directories, and run statistics. Add `--json-report` to also generate `<output>/download_report.json`.

## 🧪 Tests

```bash
PYTHONPATH=. python -m unittest discover -s tests -v
```

## 🏷️ Releases

Pushing a `v*` tag triggers the GitHub Actions release workflow, which runs the test suite, builds a source archive, and publishes a GitHub Release with the archive attached.

## 📜 Changelog

See [CHANGELOG.md](CHANGELOG.md).
