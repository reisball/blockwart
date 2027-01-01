"""Check internal Markdown links, fragments and embedded images offline."""

from pathlib import Path
from urllib.parse import unquote, urlsplit
import re

root = Path(__file__).resolve().parents[1]
files = [*root.glob("*.md"), *root.glob("docs/*.md"), *root.glob("skills/*/*.md")]
count = 0
for page in files:
    text = page.read_text(encoding="utf-8")
    urls = re.findall(r"\[[^\]]*\]\(([^)]+)\)", text) + re.findall(
        r'<img\s+[^>]*src="([^"]+)"', text
    )
    for url in urls:
        target = urlsplit(url)
        if target.scheme in ("https", "http"):
            continue
        assert not target.scheme and not target.netloc, (page, url)
        path = (page.parent / unquote(target.path)).resolve() if target.path else page
        assert path.is_relative_to(root) and path.is_file(), (page, url)
        assert path.name in {p.name for p in path.parent.iterdir()}, (page, url)
        if target.fragment:
            headings = re.findall(r"^#+\s+(.+)$", path.read_text(encoding="utf8"), re.M)
            slugs = {
                re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings
            }
            assert target.fragment in slugs, (page, url)
        count += 1
assert count > 40
print("OK", len(files), "Markdown files,", count, "internal links and images")
