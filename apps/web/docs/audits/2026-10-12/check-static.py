"""Check built HTML references without fetching external services.

Usage: python3 check-static.py /tmp/avku-final-build
"""
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlparse, unquote
from collections import Counter
import json
import sys
from datetime import datetime, timezone

root = Path(sys.argv[1]).resolve()

class Document(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.links = [], []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get('id'):
            self.ids.append(attrs['id'])
        for key in ('src', 'href', 'poster'):
            if attrs.get(key):
                self.links.append((tag, key, attrs[key]))

docs = {}
for path in root.rglob('*.html'):
    doc = Document()
    doc.feed(path.read_text())
    docs[path] = doc

failures, dynamic = [], []
checked = 0
for path, doc in docs.items():
    duplicate_ids = [ident for ident, count in Counter(doc.ids).items() if count > 1]
    if duplicate_ids:
        failures.append({'file': str(path.relative_to(root)), 'duplicate_ids': duplicate_ids})
    for tag, key, value in doc.links:
        url = urlparse(value)
        if url.scheme and url.scheme not in ('http', 'https'):
            continue
        if url.netloc and url.netloc != 'avku.org':
            continue
        if url.path.startswith('/api/'):
            dynamic.append(url.path)
            continue
        target = (root / unquote(url.path).lstrip('/') if url.path.startswith('/') or url.netloc
                  else path.parent / unquote(url.path))
        if not url.path:
            target = path
        elif target.is_dir():
            target = target / 'index.html'
        elif url.path == '/404':
            target = root / '404.html'  # Astro's special error-page output.
        elif not target.suffix:
            target = target / 'index.html'
        target = target.resolve()
        checked += 1
        if not target.exists():
            failures.append({'file': str(path.relative_to(root)), 'link': value, 'missing_file': str(target)})
        elif url.fragment and target in docs and unquote(url.fragment) not in docs[target].ids:
            failures.append({'file': str(path.relative_to(root)), 'link': value, 'missing_anchor': unquote(url.fragment)})

result = {
    'checked_at_utc': datetime.now(timezone.utc).isoformat(),
    'html_documents_checked': len(docs),
    'local_links_and_assets_checked': checked,
    'dynamic_api_not_static_checked': sorted(set(dynamic)),
    'external_urls_fetched': False,
    'failures': failures,
}
Path(__file__).with_name('static-validation.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
print(json.dumps(result, ensure_ascii=False, indent=2))
assert not failures
