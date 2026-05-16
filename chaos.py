from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import re
from urllib.parse import urljoin
from dataclasses import dataclass
import time
import threading
import logging
import asyncio
from typing import Callable

import requests
from playwright.async_api import async_playwright

try:
    from rich.progress import Progress, BarColumn, TextColumn, TaskProgressColumn, TimeRemainingColumn
    from rich.live import Live
    from rich.table import Table
    HAS_RICH = True
except ImportError:
    HAS_RICH = False

BASE_URL = "https://chaos.projectdiscovery.io/"
DOWNLOAD_DIR = Path("chaos_zips")
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
MAX_WORKERS = 16  # Increased for better parallelization
CHUNK_SIZE = 16_384
TIMEOUT = (10, 60)
MAX_RETRIES = 3
BACKOFF_FACTOR = 1.0
ZIP_RE = re.compile(r'href=["\']([^"\']+\.zip)["\']', re.IGNORECASE)

logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


@dataclass
class Status:
    total: int = 0
    downloaded: int = 0
    skipped: int = 0
    failed: int = 0
    in_progress: int = 0
    lock: threading.Lock = threading.Lock()
    
    def update_progress(self, callback: Callable | None = None) -> None:
        """Called when a task completes to update progress display"""
        if callback:
            callback(self)



async def collect_zip_urls() -> list[str]:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.goto(BASE_URL, wait_until="networkidle")
        
        # Extract all href attributes containing .zip
        urls = await page.evaluate("""
            () => {
                const links = Array.from(document.querySelectorAll('a'));
                return links
                    .map(a => a.href)
                    .filter(href => href && href.includes('.zip'));
            }
        """)
        
        await browser.close()
        return sorted(set(urls))


def download_file(url: str, status: Status) -> tuple[str, str]:
    filename = url.split("/")[-1]
    dest = DOWNLOAD_DIR / filename

    with status.lock:
        status.in_progress += 1

    try:
        if dest.exists():
            with status.lock:
                status.skipped += 1
            return filename, "skipped"

        # Try HEAD first to avoid downloading empty files
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                head = requests.head(url, timeout=TIMEOUT, allow_redirects=True)
                head.raise_for_status()
                cl = head.headers.get("Content-Length")
                if cl is not None:
                    try:
                        if int(cl) == 0:
                            with status.lock:
                                status.skipped += 1
                            return filename, "skipped"
                    except ValueError:
                        pass
                break
            except Exception as exc:
                if attempt >= MAX_RETRIES:
                    logger.warning("HEAD failed for %s: %s", url, exc)
                else:
                    backoff = BACKOFF_FACTOR * (2 ** (attempt - 1))
                    time.sleep(backoff)

        # GET with streaming; peek first chunk to detect emptiness
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                with requests.get(url, stream=True, timeout=TIMEOUT) as response:
                    response.raise_for_status()
                    iterator = response.iter_content(chunk_size=CHUNK_SIZE)
                    try:
                        first_chunk = next(iterator)
                    except StopIteration:
                        with status.lock:
                            status.skipped += 1
                        return filename, "skipped"

                    if not first_chunk:
                        with status.lock:
                            status.skipped += 1
                        return filename, "skipped"

                    # write file
                    with open(dest, "wb") as fout:
                        fout.write(first_chunk)
                        for chunk in iterator:
                            if chunk:
                                fout.write(chunk)

                with status.lock:
                    status.downloaded += 1
                return filename, "downloaded"
            except Exception as exc:
                logger.warning("Download attempt %d failed for %s: %s", attempt, url, exc)
                if attempt < MAX_RETRIES:
                    backoff = BACKOFF_FACTOR * (2 ** (attempt - 1))
                    time.sleep(backoff)
                else:
                    with status.lock:
                        status.failed += 1
                    return filename, "failed"
    finally:
        with status.lock:
            status.in_progress -= 1


def main() -> None:
    zip_urls = asyncio.run(collect_zip_urls())
    print(f"\n🔍 Found {len(zip_urls)} zip files to process\n")
    status = Status(total=len(zip_urls))
    
    if HAS_RICH:
        # Use rich progress bar with visual display
        with Progress(
            TextColumn("[bold blue]{task.description}", justify="right"),
            BarColumn(bar_width=40),
            TaskProgressColumn(),
            TimeRemainingColumn(),
        ) as progress:
            task = progress.add_task("[cyan]Downloading...", total=len(zip_urls))
            
            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
                futures = {executor.submit(download_file, url, status): url for url in zip_urls}
                
                for future in as_completed(futures):
                    try:
                        filename, result = future.result()
                        progress.update(task, advance=1)
                        
                    except Exception as exc:
                        logger.error("Unexpected error: %s", exc)
                        progress.update(task, advance=1)
        
        # Display final summary as a table
        from rich.console import Console
        from rich.table import Table
        
        console = Console()
        table = Table(title="📊 Download Summary", show_header=True, header_style="bold magenta")
        table.add_column("Status", style="cyan")
        table.add_column("Count", justify="right", style="green")
        table.add_column("Percentage", justify="right", style="yellow")
        
        total = status.total
        table.add_row("✅ Downloaded", str(status.downloaded), f"{(status.downloaded/total*100):.1f}%")
        table.add_row("⏭️  Skipped", str(status.skipped), f"{(status.skipped/total*100):.1f}%")
        table.add_row("❌ Failed", str(status.failed), f"{(status.failed/total*100):.1f}%")
        table.add_row("📊 Total", str(total), "100.0%")
        
        console.print(table)
    else:
        # Fallback: Simple text-based progress
        print("📥 Starting downloads with parallel workers...\n")
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = {executor.submit(download_file, url, status): url for url in zip_urls}
            completed = 0
            for future in as_completed(futures):
                try:
                    filename, result = future.result()
                    completed += 1
                    progress_pct = (completed / len(zip_urls)) * 100
                    bar_len = 40
                    filled = int(bar_len * completed / len(zip_urls))
                    bar = "█" * filled + "░" * (bar_len - filled)
                    print(f"\r[{bar}] {progress_pct:.1f}% ({completed}/{len(zip_urls)}) Downloaded: {status.downloaded} | Skipped: {status.skipped} | Failed: {status.failed}", end="", flush=True)
                except Exception as exc:
                    logger.error("Unexpected error: %s", exc)
        print()  # New line after progress bar
        
        # Text-based summary
        total = status.total
        print("\n📊 Download Summary:")
        print(f"  ✅ Downloaded: {status.downloaded} ({(status.downloaded/total*100):.1f}%)")
        print(f"  ⏭️  Skipped:    {status.skipped} ({(status.skipped/total*100):.1f}%)")
        print(f"  ❌ Failed:     {status.failed} ({(status.failed/total*100):.1f}%)")
        print(f"  📊 Total:      {total}")


if __name__ == "__main__":
    main()

