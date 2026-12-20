"""Read the site's published, anonymous JSON and images into a private release directory."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import httpx

HOST = "books.winstonmo.com"
IMAGE = re.compile(r"/api/catalog/(?:works/[\w-]+/(?:cover|recommendation-image)|recommendation-issues/[\w-]+/items/[a-f0-9-]{36}/cover|people/[\w-]+/portrait|knowledge-media/[\w-]+/[\w-]+/file|editorial-media/[\w-]+)/")
MEDIA_TYPES = {"image/jpeg", "image/png", "image/webp", "image/avif"}
BASE = "/api/catalog/"


def canonical(path):
    url = urlsplit(path)
    if url.netloc not in ("", HOST) or not url.path.startswith(BASE) or ".." in url.path:
        raise ValueError("outside public catalogue")
    query = urlencode(sorted(parse_qsl(url.query, keep_blank_values=True)))
    return url.path + ("?" + query if query else "")


def images(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from images(v)
    elif isinstance(value, list):
        for v in value:
            yield from images(v)
    elif isinstance(value, str) and value.startswith(("/api/catalog/", "https://" + HOST + BASE)):
        url = urlsplit(value)
        if IMAGE.fullmatch(url.path) and all(k in ("rendition", "edition_id", "v", "size") and
                re.fullmatch(r"[\w-]+", v) for k, v in parse_qsl(url.query)):
            yield canonical(value)


def without_avatars(data):
    # A curator can replace the private account avatar independently of the article.
    if isinstance(data, dict):
        for k, v in data.items():
            if k == "portrait_url" and isinstance(v, str) and "/curator-avatar/" in v:
                data[k] = ""
            else:
                without_avatars(v)
    elif isinstance(data, list):
        for v in data:
            without_avatars(v)


def collect(out):
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    index, routes, media = {}, [], set()
    client = httpx.Client(base_url="http://127.0.0.1:18489", trust_env=False, timeout=30,
                          headers={"Host": HOST, "X-Forwarded-Proto": "https"})

    def fetch(path, image=False):
        key = canonical(path)
        if key in index:
            return json.loads((out / index[key]["hash"]).read_bytes()) if not image else None
        for attempt in range(4):
            time.sleep(.65)
            client.cookies.clear()
            r = client.get(key)
            if r.status_code != 429:
                break
            time.sleep(int(r.headers.get("retry-after", 60)) + 1)
        r.raise_for_status()
        mime = r.headers["content-type"].partition(";")[0]
        if mime not in (MEDIA_TYPES if image else {"application/json"}) or "set-cookie" in r.headers:
            raise ValueError(("unexpected response", key, mime))
        if not image:
            data = r.json()
            media.update(images(data))
            without_avatars(data)
        content = r.content if image else json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        digest = hashlib.sha256(content).hexdigest()
        (out / digest).write_bytes(content)
        index[key] = {"hash": digest, "type": mime}
        if len(index) % 20 == 0:
            print(len(index), "anonymous resources", flush=True)
        return None if image else data

    for endpoint in ("site-config/", "welcome/", "home/", "theory-system/overview/",
                     "theory-system/nodes/?page=1&type=theory_tradition&has_works=true&sort=name",
                     "recommendation-issues/?view=directory"):
        fetch(BASE + endpoint)
    routes.extend(["/", "/welcome", "/home", "/about", "/help", "/theories"])
    for category, page in [("works", "library"), ("scholars", "scholars"), ("topics", "topics"),
                           ("recommendation-issues", "recommendations"), ("theory-system/reading-paths", "theories/reading-paths")]:
        start = BASE + category + "/"
        rows = []
        for n in range(1, 101):
            params = {"ordering": "-created_at,title"} if category == "works" else {}
            if n > 1:
                params["page"] = str(n)
            payload = fetch(start + "?" + urlencode(params))
            rows.extend(payload["results"])
            routes.append("/" + page + ("?page=" + str(n) if n > 1 else ""))
            if not payload["next"]:
                break
        if not rows or len(rows) != payload["count"] or len({r["id"] for r in rows}) != len(rows):
            raise ValueError(("incomplete or repeated records", category))
        print(category, len(rows), flush=True)
        if category == "works":
            (out / "works.json").write_text(json.dumps(rows, ensure_ascii=False))
        for row in rows:
            slug = row["edition"]["public_slug"] if category == "works" else row["slug"]
            if not re.fullmatch(r"[\w.-]+", slug) or slug in (".", ".."):
                raise ValueError("invalid slug")
            slug = quote(slug, safe="")
            routes.append("/" + ("works" if category == "works" else page) + "/" + slug)
            fetch(start + slug + "/" + ("?section=overview" if category in ("topics", "scholars") else ""))
    supplements(out, index, fetch)
    (out / "routes.json").write_text(json.dumps(routes))
    for key in sorted(media):
        fetch(key, image=True)
    (out / "index.json").write_text(json.dumps(index))
    print(len(routes), "paths", len(index), "resources", len(media), "images")
    client.close()


def supplements(out, index, fetch):
    fetch(BASE + "about-blocks/")
    for category, kind in (("scholars", "scholar"), ("topics", "topic"),
                           ("recommendation-issues", "issue"), ("theory-system/reading-paths", "reading_path")):
        for key in list(index):
            if not re.fullmatch(BASE + category + r"/[^/?]+/(?:\?section=overview)?", key):
                continue
            identity = json.loads((out / index[key]["hash"]).read_bytes())["id"]
            if not re.fullmatch(r"[a-f0-9-]{36}", identity):
                raise ValueError("invalid publication id")
            fetch(f"{BASE}content-placements/{kind}/{identity}/")


if __name__ == "__main__":
    os.umask(0o077)
    collect(Path(sys.argv[1]))
