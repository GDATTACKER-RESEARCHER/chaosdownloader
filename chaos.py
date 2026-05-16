from pathlib import Path
import re
import requests
from playwright.sync_api import sync_playwright

BASE_URL = "https://chaos.projectdiscovery.io/"
DOWNLOAD_DIR = Path("chaos_zips")
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)


def collect_zip_urls() -> list[str]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(BASE_URL, wait_until="networkidle")
        page.wait_for_selector('a[href$=".zip"]', timeout=30000)
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(1500)

        zip_links = page.locator('a[href$=".zip"]')
        urls = []
        for i in range(zip_links.count()):
            href = zip_links.nth(i).get_attribute("href")
            if not href:
                continue
            if href.startswith("/"):
                href = page.url.rstrip("/") + href
            urls.append(href)

        browser.close()

    return sorted(set(urls))


def download_file(url: str) -> None:
    filename = url.split("/")[-1]
    dest = DOWNLOAD_DIR / filename
    if dest.exists():
        print(f"Skipping already downloaded: {filename}")
        return

    print(f"Downloading: {filename}")
    with requests.get(url, stream=True, timeout=60) as response:
        response.raise_for_status()
        with open(dest, "wb") as fout:
            for chunk in response.iter_content(chunk_size=16_384):
                if chunk:
                    fout.write(chunk)


def main() -> None:
    zip_urls = collect_zip_urls()
    print(f"Found {len(zip_urls)} zip files")
    for url in zip_urls:
        try:
            download_file(url)
        except Exception as exc:
            print(f"Failed to download {url}: {exc}")


if __name__ == "__main__":
    main()
