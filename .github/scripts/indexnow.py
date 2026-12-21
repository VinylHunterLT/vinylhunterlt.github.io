"""Notify IndexNow only about canonical URLs changed since the last accepted batch."""
import hashlib
import json
import re
import sys
import urllib.request
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

HOST = "vinil.lt"
KEY = "c906e38629a04a979373d72245b39d30"
BASE = "https://" + HOST
KEY_URL = f"{BASE}/{KEY}.txt"
ENDPOINT = "https://www.bing.com/indexnow"
NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
# A check timestamp alone is not a new offer, price or inventory change.
CHECKED = re.compile(rb"\(tikrinta \d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?\)")


def urls(xml):
    root = ET.fromstring(xml)
    if root.tag != "{" + NS["s"] + "}urlset":
        raise ValueError("Expected sitemap URL set")
    result = set()
    for element in root.findall("s:url/s:loc", NS):
        url = element.text.strip()
        parts = urllib.parse.urlsplit(url)
        if (parts.scheme, parts.netloc, parts.query, parts.fragment) != ("https", HOST, "", ""):
            raise ValueError("Unexpected sitemap URL")
        if not re.fullmatch(r"/(?:[a-zA-Z0-9._~-]+/)*", parts.path) or ".." in parts.path.split("/"):
            raise ValueError("Unsupported sitemap path")
        result.add(url)
    if BASE + "/" not in result or len(result) < 3:
        raise ValueError("Empty or incomplete sitemap")
    return result


def snapshot(site, canonical):
    output = {}
    for url in sorted(canonical):
        rel = urllib.parse.urlsplit(url).path.strip("/")
        path = site / rel / "index.html"
        content = CHECKED.sub(b"(tikrinta)", path.read_bytes())
        output[url] = hashlib.sha256(content).hexdigest()
    return output


def changes(previous, current):
    return sorted(url for url in previous.keys() | current.keys()
                  if previous.get(url) != current.get(url))


def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Vinil.lt IndexNow/1.0", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(request, timeout=30) as response:
        if response.status != 200 or urllib.parse.urlsplit(response.geturl()).netloc != HOST:
            raise RuntimeError("Unexpected verification response")
        return response.read()


def notify(batch):
    payload = json.dumps({"host": HOST, "key": KEY, "keyLocation": KEY_URL, "urlList": batch}).encode()
    request = urllib.request.Request(ENDPOINT, data=payload,
                                     headers={"Content-Type": "application/json; charset=utf-8",
                                              "User-Agent": "Vinil.lt IndexNow/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            if response.status not in (200, 202):
                raise RuntimeError(f"Unexpected IndexNow HTTP {response.status}")
            print(f"IndexNow HTTP {response.status}: {len(batch)} URLs accepted for processing", flush=True)
    except urllib.error.HTTPError as error:
        detail = error.read(400).decode("utf-8", errors="replace")
        raise RuntimeError(f"IndexNow HTTP {error.code}: {detail}") from None


def main():
    site, state = map(Path, sys.argv[1:])
    if get(KEY_URL).decode().strip() != KEY:
        raise RuntimeError("Public verification key does not match")
    canonical = urls((site / "sitemap.xml").read_bytes())
    if urls(get(BASE + "/sitemap.xml")) != canonical:
        raise RuntimeError("Live sitemap differs from deployed commit; retry on next run")
    current = snapshot(site, canonical)
    previous = json.loads(state.read_text()) if state.exists() else {}
    pending = changes(previous, current)
    print(f"Canonical: {len(current)}, new: {len(current.keys() - previous.keys())}, "
          f"removed: {len(previous.keys() - current.keys())}, "
          f"updated: {sum(previous[u] != current[u] for u in previous.keys() & current.keys())}")
    for start in range(0, len(pending), 10000):
        notify(pending[start:start+10000])
    if not pending:
        print("No changes; no request sent.")
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps(current, sort_keys=True), encoding="utf-8")


if __name__ == "__main__":
    main()
