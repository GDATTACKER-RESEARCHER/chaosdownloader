Loads https://chaos.projectdiscovery.io/ in a headless browser
Waits for all .zip download links to appear
Extracts every https://chaos-data.projectdiscovery.io/*.zip link
Downloads each file into a local chaos_zips folder
Run it

**Install dependencies:**

pip install playwright requests

python -m playwright install chromium

Notes
The script is designed for the dynamic React page and will scrape the displayed zip download links.
It skips files already downloaded.
