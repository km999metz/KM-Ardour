#!/usr/bin/env python3
"""Fetch the pinned Ardour macOS dependency sources without executing them.

The manifest's SHA-256 values pin the bytes reviewed for this build.  They are
reproducibility checks, not independent upstream signatures.  HTTPS certificate
verification remains enabled, including on redirects.  No archive is extracted.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import ssl
import stat
import sys
import tempfile
import time
import urllib.parse
import urllib.request


BUILD_TOOLS_COMMIT = "3cbf14d1c2c556f327534141c848ff63460df91f"
MAX_JOBS = 6
CHUNK_SIZE = 1024 * 1024


def require_https(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError(f"Only HTTPS source URLs are allowed: {url!r}")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Source URLs must not contain credentials")
    return url


class HTTPSOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require_https(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def make_opener():
    # Use the platform certificate trust store; never allow an HTTP downgrade.
    return urllib.request.build_opener(
        HTTPSOnlyRedirectHandler(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )


def file_digest(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(block)
            size += len(block)
    return digest.hexdigest(), size


def load_manifest(path: Path) -> list[dict]:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("build_tools_commit") != BUILD_TOOLS_COMMIT:
        raise ValueError("Manifest does not match the reviewed build-tools commit")
    sources = manifest.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ValueError("Manifest must contain a nonempty sources list")
    filenames = set()
    for source in sources:
        if not isinstance(source, dict):
            raise ValueError("Each source must be an object")
        filename = source.get("filename", "")
        if (
            not isinstance(filename, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*", filename)
            or filename in filenames
        ):
            raise ValueError(f"Invalid or duplicate source filename: {filename!r}")
        filenames.add(filename)
        require_https(source.get("url", ""))
        if not re.fullmatch(r"[0-9a-f]{64}", source.get("sha256", "")):
            raise ValueError(f"Invalid SHA-256 for {filename}")
        if type(source.get("size")) is not int or source["size"] <= 0:
            raise ValueError(f"Invalid size for {filename}")
        if not isinstance(source.get("original_url"), str):
            raise ValueError(f"Missing original recipe URL for {filename}")
    return sources


def download_bytes(
    url: str,
    destination: Path,
    timeout: float,
    *,
    expected_size: int | None = None,
    deadline_seconds: float = 600,
) -> tuple[str, int, str]:
    """Download to an already isolated temporary path and hash the response."""
    require_https(url)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "KM-Ardour-source-fetch/1", "Accept-Encoding": "identity"},
    )
    digest = hashlib.sha256()
    size = 0
    started = time.monotonic()
    with make_opener().open(request, timeout=timeout) as response:
        resolved_url = require_https(response.geturl())
        if response.status != 200:
            raise ValueError(f"Unexpected HTTP status {response.status}")
        content_type = response.headers.get("Content-Type", "").lower()
        if "text/html" in content_type or "application/xhtml" in content_type:
            raise ValueError("Server returned an HTML page instead of a source file")
        advertised_size = response.headers.get("Content-Length")
        if expected_size is not None and advertised_size is not None:
            if int(advertised_size) != expected_size:
                raise ValueError(
                    f"HTTP size {advertised_size} differs from pinned size {expected_size}"
                )
        with destination.open("wb") as handle:
            while True:
                if time.monotonic() - started > deadline_seconds:
                    raise TimeoutError("Source download exceeded its total time limit")
                block = response.read(CHUNK_SIZE)
                if not block:
                    break
                size += len(block)
                if expected_size is not None and size > expected_size:
                    raise ValueError("Source response exceeds its pinned size")
                digest.update(block)
                handle.write(block)
            handle.flush()
            os.fsync(handle.fileno())
    return digest.hexdigest(), size, resolved_url


def fetch_source(source: dict, cache: Path, timeout: float, attempts: int, verify_only: bool) -> str:
    filename = source["filename"]
    destination = cache / filename
    expected = (source["sha256"], source["size"])
    if destination.exists() or destination.is_symlink():
        if not stat.S_ISREG(destination.lstat().st_mode):
            raise ValueError(f"{filename}: cache entry is not a regular file")
        if file_digest(destination) == expected:
            return f"verified {filename}"
        if verify_only:
            raise ValueError(f"{filename}: cached size or SHA-256 mismatch")
    elif verify_only:
        raise FileNotFoundError(f"{filename}: missing from source cache")

    last_error = None
    for attempt in range(1, attempts + 1):
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{filename}.", suffix=".part", dir=cache)
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            actual_hash, actual_size, _ = download_bytes(
                source["url"], temporary, timeout, expected_size=source["size"]
            )
            if (actual_hash, actual_size) != expected:
                raise ValueError(
                    f"size/SHA-256 mismatch: got {actual_size} bytes, {actual_hash}"
                )
            # A bad existing entry remains untouched until its replacement is verified.
            os.replace(temporary, destination)
            return f"downloaded {filename}"
        except Exception as error:
            last_error = error
            if attempt < attempts:
                time.sleep(min(attempt, 3))
        finally:
            temporary.unlink(missing_ok=True)
    raise RuntimeError(f"{filename}: failed after {attempts} attempts: {last_error}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path(__file__).with_name("official-stack-sources.json"))
    parser.add_argument("--cache-dir", "--cache", dest="cache", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=MAX_JOBS, help="Concurrent downloads (1–6; default 6)")
    parser.add_argument("--timeout", type=float, default=30, help="Socket timeout in seconds (default 30)")
    parser.add_argument("--attempts", type=int, default=3, help="Total attempts per source (default 3)")
    parser.add_argument("--verify-only", action="store_true", help="Hash every cached source without network access")
    parser.add_argument("--only", action="append", default=[], metavar="FILENAME", help="Check/fetch only this source; repeat as needed")
    args = parser.parse_args()
    if not 1 <= args.jobs <= MAX_JOBS:
        parser.error("--jobs must be between 1 and 6")
    if args.timeout <= 0 or args.attempts < 1:
        parser.error("--timeout and --attempts must be positive")
    try:
        sources = load_manifest(args.manifest)
        if args.only:
            requested = set(args.only)
            missing = requested - {source["filename"] for source in sources}
            if missing:
                raise ValueError("Unknown requested sources: " + ", ".join(sorted(missing)))
            sources = [source for source in sources if source["filename"] in requested]
        args.cache.mkdir(parents=True, exist_ok=True)
        cache = args.cache.resolve()
        errors = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as executor:
            futures = {
                executor.submit(fetch_source, source, cache, args.timeout, args.attempts, args.verify_only): source
                for source in sources
            }
            for future in concurrent.futures.as_completed(futures):
                try:
                    print(future.result(), flush=True)
                except Exception as error:
                    errors.append(str(error))
                    print(f"ERROR: {error}", file=sys.stderr, flush=True)
        print(f"Sources verified: {len(sources) - len(errors)}/{len(sources)}", flush=True)
        return 1 if errors else 0
    except (OSError, ValueError, TypeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
