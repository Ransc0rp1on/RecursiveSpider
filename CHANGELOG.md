# Changelog

All notable changes to RecursiveSpider are documented here.

## [2.0.0] - 2026-12-25

### Added
- Proper versioned CLI with `--version` (`RecursiveSpider 2.0.0`).
- Retry logic with exponential backoff for transient HTTP errors (429/5xx).
- `--timeout`, `--retries`, `--max-depth`, `--user-agent`, `--overwrite` options.
- File filtering via `--include-ext` and `--exclude-ext`.
- `--dry-run` mode to preview files without downloading.
- `--json-report` option for machine-readable `download_report.json`.
- `--allow-outside-scope` opt-in flag; crawling now stays within the base URL domain/path by default.
- `-q/--quiet` mode to suppress per-file progress output.
- `requirements.txt`, `.gitignore`, unit tests, and a tag-triggered GitHub release workflow.
- Changelog and expanded README documentation.

### Changed
- Atomic downloads using `.part` files; failed/partial files are cleaned up.
- Global request throttling now applies to both directory crawling and file downloads.
- Improved directory-listing parsing: skips parent/sort links, strips URL fragments, deduplicates links, and resolves relative URLs against the final redirected URL.
- Local path generation uses URL decoding, sanitizes unsafe filename characters, prevents path traversal outside the output directory, and avoids query-string collisions.
- HTML directory listings disguised as files are skipped without downloading.
- Better reporting: tracks skipped files, failed directories, duration, and tool version.
- Non-zero exit code when downloads fail; 130 on keyboard interrupt.

### Fixed
- Consecutive URL deduplication and thread-safe tracking of downloaded/failed/skipped files.
- Keyboard interrupt now cleanly stops workers and still writes the report.
- README usage examples now reference the actual script name (`dump.py`).

## [1.0.0] - 2026-12-25

### Initial
- Recursive directory-listing crawler with multi-threaded downloads and text report.
