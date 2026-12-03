"""Inventar limitat la lista de încărcări și transferuri prin interfața oficială."""

from collections import Counter, defaultdict
from contextlib import contextmanager
import csv
from dataclasses import dataclass, field
from difflib import SequenceMatcher
import errno
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import tempfile
import time
import unicodedata
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen


def title_key(value):
    return ' '.join(unicodedata.normalize('NFC', value).replace('_', ' ').split()).casefold()


ROMAN_VALUES = {
    'i': 1, 'ii': 2, 'iii': 3, 'iv': 4, 'v': 5, 'vi': 6, 'vii': 7, 'viii': 8, 'ix': 9,
    'x': 10, 'xi': 11, 'xii': 12, 'xiii': 13, 'xiv': 14, 'xv': 15, 'xvi': 16, 'xvii': 17,
    'xviii': 18, 'xix': 19, 'xx': 20,
}
ROMAN_ALT = '|'.join(sorted(ROMAN_VALUES, key=len, reverse=True))
MARKER_RE = re.compile(
    rf'\b(?P<class_kw>clasa|cls)(?:\s*(?:a\s+)?(?P<class_d>\d+)(?:\s+(?P<class_d2>1[0-2]|[1-9]))?|\s+(?:a\s+)?(?P<class_r>{ROMAN_ALT})(?:\s+(?P<class_r2>{ROMAN_ALT}))?)(?:\s*a)?\b'
    rf'|\b(?P<vol_kw>volumul|volum|vol|tomul|tom)(?:\s*(?:a\s+)?(?P<vol_d>\d+)|\s+(?:a\s+)?(?P<vol_r>{ROMAN_ALT}))\b'
    rf'|\bv\s*(?P<v_d>\d+)\b'
    rf'|\b(?P<ed_kw>editia|ed)(?:\s*(?:a\s+)?(?P<ed_d>\d+)|\s+(?:a\s+)?(?P<ed_r>{ROMAN_ALT}))(?:\s*a)?\b'
    rf'|\b(?P<part_kw>partea|parte|cartea|carte|capitolul|cap|tema)(?:\s*(?:a\s+)?(?P<part_d>\d+)|\s+(?:a\s+)?(?P<part_r>{ROMAN_ALT}))(?:\s*a)?\b'
    rf'|\ba\s+(?P<ord_r>{ROMAN_ALT})\s+a\b'
    rf'|(?<!\d)(?P<num>\d+)(?!\d)'
    rf'|(?:^|\s)(?P<end_r>{ROMAN_ALT})$'
)


def fold_ascii(value):
    text = unicodedata.normalize('NFD', value)
    return ''.join(ch for ch in text if unicodedata.category(ch) != 'Mn').casefold()


def strip_local_suffix(stem, title):
    value = stem.strip()
    title_has_copy = bool(re.search(r'\(\d+\)\s*$', title))
    title_has_compress = bool(re.search(r'compress(?:ed)?\s*$', title, re.I))
    for _ in range(2):
        changed = False
        if not title_has_copy:
            updated = re.sub(r'[\s_]*\(\d+\)$', '', value).strip()
            if updated != value:
                value, changed = updated, True
        if not title_has_compress:
            updated = re.sub(r'(?:[\s_-]+compress(?:ed)?)+$', '', value, flags=re.I).strip()
            if updated != value:
                value, changed = updated, True
        if not changed:
            break
    return value


def analyze_loose(value):
    spaced = re.sub(r'[^0-9a-z]+', ' ', fold_ascii(value)).strip()
    markers = []
    parts = []
    last = 0
    for match in MARKER_RE.finditer(spaced):
        parts.append(spaced[last:match.start()])
        fragment = match.group(0)
        if match.group('class_d'):
            first = int(match.group('class_d'))
            markers.append(('class', first))
            replacement = re.sub(r'\d+', str(first), fragment, count=1)
            if match.group('class_d2'):
                second = int(match.group('class_d2'))
                markers.append(('class', second))
                replacement = re.sub(r'(\d+)(\s+)(\d+)', f'{first}\\g<2>{second}', fragment, count=1)
            parts.append(replacement)
        elif match.group('class_r'):
            first = ROMAN_VALUES[match.group('class_r')]
            markers.append(('class', first))
            replacement = re.sub(rf'\b{re.escape(match.group("class_r"))}\b', str(first), fragment, count=1)
            if match.group('class_r2'):
                second = ROMAN_VALUES[match.group('class_r2')]
                markers.append(('class', second))
                replacement = re.sub(rf'\b{re.escape(match.group("class_r2"))}\b', str(second), replacement, count=1)
            parts.append(replacement)
        elif match.group('vol_d') or match.group('v_d'):
            raw = match.group('vol_d') or match.group('v_d')
            number = int(raw)
            markers.append(('vol', number))
            parts.append(re.sub(r'\d+', str(number), fragment, count=1))
        elif match.group('vol_r'):
            number = ROMAN_VALUES[match.group('vol_r')]
            markers.append(('vol', number))
            parts.append(re.sub(rf'\b{re.escape(match.group("vol_r"))}\b', str(number), fragment, count=1))
        elif match.group('ed_d'):
            number = int(match.group('ed_d'))
            markers.append(('ed', number))
            parts.append(re.sub(r'\d+', str(number), fragment, count=1))
        elif match.group('ed_r'):
            number = ROMAN_VALUES[match.group('ed_r')]
            markers.append(('ed', number))
            parts.append(re.sub(rf'\b{re.escape(match.group("ed_r"))}\b', str(number), fragment, count=1))
        elif match.group('part_d'):
            number = int(match.group('part_d'))
            markers.append(('part', number))
            parts.append(re.sub(r'\d+', str(number), fragment, count=1))
        elif match.group('part_r'):
            number = ROMAN_VALUES[match.group('part_r')]
            markers.append(('part', number))
            parts.append(re.sub(rf'\b{re.escape(match.group("part_r"))}\b', str(number), fragment, count=1))
        elif match.group('ord_r'):
            number = ROMAN_VALUES[match.group('ord_r')]
            markers.append(('num', number))
            parts.append(f'a {number} a')
        elif match.group('num'):
            number = int(match.group('num'))
            markers.append(('num', number))
            parts.append(str(number))
        elif match.group('end_r'):
            number = ROMAN_VALUES[match.group('end_r')]
            markers.append(('num', number))
            prefix = ' ' if fragment.startswith(' ') else ''
            parts.append(prefix + str(number))
        last = match.end()
    parts.append(spaced[last:])
    return ' '.join(''.join(parts).split()), markers


def compatible_markers(left, right):
    if [number for _, number in left] != [number for _, number in right]:
        return False
    for (kind_l, _), (kind_r, _) in zip(left, right):
        if kind_l != 'num' and kind_r != 'num' and kind_l != kind_r:
            return False
    return True


def edit_distance(left, right):
    if left == right:
        return 0
    if len(left) < len(right):
        left, right = right, left
    row = list(range(len(right) + 1))
    for i, char in enumerate(left, 1):
        prev = row[0]
        row[0] = i
        for j, other in enumerate(right, 1):
            cost = 0 if char == other else 1
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + cost)
    return row[-1]


def matches_with_dropped_diacritics(original, target_compact):
    tokens = []
    for ch in unicodedata.normalize('NFC', original):
        if not ch.isalnum():
            continue
        folded = fold_ascii(ch)
        if not folded:
            continue
        optional = ord(ch) >= 128
        for fch in folded:
            if fch.isalnum():
                tokens.append((fch, optional))
    if not tokens or not target_compact:
        return False
    mandatory_count = sum(1 for _, optional in tokens if not optional)
    if mandatory_count == 0 or len(target_compact) < mandatory_count:
        return False
    reachable = {0}
    target_len = len(target_compact)
    for fch, optional in tokens:
        nxt = set(reachable) if optional else set()
        for pos in reachable:
            if pos < target_len and target_compact[pos] == fch:
                nxt.add(pos + 1)
        if not nxt:
            return False
        reachable = nxt
    return target_len in reachable


def similar_token(left, right):
    dist = edit_distance(left, right)
    longest = max(len(left), len(right))
    if longest <= 2:
        return dist == 1 and (left in right or right in left)
    if longest <= 5:
        return dist <= 1
    return dist <= 2 and SequenceMatcher(None, left, right).ratio() >= 0.75


def is_similar_name(title, stem):
    cleaned = strip_local_suffix(stem, title)
    if not cleaned:
        return False
    norm_title, markers_title = analyze_loose(title)
    norm_stem, markers_stem = analyze_loose(cleaned)
    if not norm_title or not norm_stem:
        return False
    if not compatible_markers(markers_title, markers_stem):
        return False
    compact_title = norm_title.replace(' ', '')
    compact_stem = norm_stem.replace(' ', '')
    if compact_title == compact_stem:
        return True
    raw_compact_title = re.sub(r'[^0-9a-z]+', '', fold_ascii(title))
    raw_compact_stem = re.sub(r'[^0-9a-z]+', '', fold_ascii(cleaned))
    if (matches_with_dropped_diacritics(title, raw_compact_stem)
            or matches_with_dropped_diacritics(cleaned, raw_compact_title)):
        return True
    if min(len(compact_title), len(compact_stem)) < 4:
        return False
    ratio = SequenceMatcher(None, compact_title, compact_stem).ratio()
    tokens_title = norm_title.split()
    tokens_stem = norm_stem.split()
    if len(tokens_title) == len(tokens_stem):
        if ratio < 0.85:
            return False
        diffs = [(a, b) for a, b in zip(tokens_title, tokens_stem) if a != b]
        return bool(diffs) and all(similar_token(a, b) for a, b in diffs)
    dist = edit_distance(compact_title, compact_stem)
    return min(len(compact_title), len(compact_stem)) >= 12 and dist <= 2 and ratio >= 0.92


def scribd_url(url, profile=False):
    parts = urlsplit(url)
    host = parts.hostname or ''
    pattern = r'/user/\d+/[^/]+/uploads/?' if profile else r'/(?:document|doc)/(\d+)(?:/[^/]*)?/?'
    match = re.fullmatch(pattern, parts.path)
    if (parts.scheme not in ('http', 'https') or parts.username or parts.password
            or parts.port not in (None, 80, 443)
            or not (host == 'scribd.com' or host.endswith('.scribd.com')) or not match):
        raise ValueError('URL Scribd invalid pentru ' + ('profilul /uploads.' if profile else 'document.'))
    return match


@dataclass
class Document:
    id: str
    title: str
    url: str
    status: str = 'lipsește'
    candidates: list = field(default_factory=list)
    reason: str = ''


class Node:
    def __init__(self, tag='', attrs=(), parent=None):
        self.tag, self.attrs, self.parent, self.children = tag, dict(attrs), parent, []

    def text(self):
        return ''.join(c if isinstance(c, str) else c.text() for c in self.children)

    def nodes(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.nodes()


class Tree(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.root = self.current = Node()
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.current)
        self.current.children.append(node)
        if tag not in {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        node = self.current
        while node.parent:
            if node.tag == tag:
                self.current = node.parent
                return
            node = node.parent

    def handle_data(self, data):
        if self.current.tag not in ('script', 'style'):
            self.current.children.append(data)


class ProfileNotReady(ValueError):
    """DOM încă incomplet sau structură de inventar nerecunoscută."""


class ClientChallenge(ValueError):
    """Pagina challenge nu este un inventar și nu se reîncearcă automat."""


def check_profile_title(title):
    title = title_key(title)
    if 'client challenge' in title:
        raise ClientChallenge('Client Challenge primit de la Scribd; inventarul nu poate fi citit. Proba este oprită.')
    if any(marker in title for marker in ('access denied', 'just a moment')):
        raise ValueError(f'Acces blocat de Scribd: {title}.')
    if any(marker in title for marker in ('sign in', 'log in')):
        raise ValueError('Autentificare necesară: pagina primită este pagina de conectare.')


def has_class(node, value):
    return value in (node.attrs.get('class') or '').split()


def upload_regions(nodes):
    """Structura profilului public observată în Chromium, fără ID-uri generate."""
    regions = []
    for scope in nodes:
        if not has_class(scope, 'auto__profiles_view_all'):
            continue
        children = [child for child in scope.children if isinstance(child, Node)]
        # Headerul și .content sunt frați; footerul și Load more rămân în afara listei.
        heading_index = next((index for index, child in enumerate(children)
                              if any(n.tag == 'h1' and re.match(r'^uploads\s+by\b', title_key(n.text()))
                                     for n in child.nodes())), None)
        if heading_index is None:
            continue
        for content in children[heading_index + 1:]:
            if not has_class(content, 'content'):
                continue
            for grid in content.children:
                if isinstance(grid, Node) and has_class(grid, 'document_grid'):
                    regions.extend(child for child in grid.children
                                   if isinstance(child, Node) and child.tag == 'ul'
                                   and has_class(child, 'document_cells'))
    return regions


def parse_profile(html, url):
    scribd_url(url, profile=True)
    tree = Tree(html).root
    nodes = list(tree.nodes())
    page_title = ' '.join(n.text() for n in nodes if n.tag == 'title').casefold()
    check_profile_title(page_title)
    # Acceptăm exclusiv containerele listei de profil, niciodată toate linkurile paginii.
    regions = upload_regions(nodes)
    if not regions:
        for node in nodes:
            markers = ' '.join(node.attrs.get(k) or '' for k in ('id', 'class', 'data-testid', 'data-e2e'))
            if re.search(r'(?:^|[\s_-])(?:uploads|uploaded[-_]documents|profile[-_]uploads|profile[-_]documents|document[-_]list)(?:$|[\s_-])', markers, re.I):
                regions.append(node)
    if not regions:
        raise ProfileNotReady('Profil necitit: lista de încărcări nu a fost identificată în DOM. Titlul paginii: ' + (page_title or '(absent)'))
    allowed = {id(n) for region in regions for n in region.nodes()}
    documents, seen = [], set()
    for node in nodes:
        if id(node) not in allowed or node.tag != 'a':
            continue
        parent = node
        excluded = False
        while parent:
            marker = ' '.join(parent.attrs.get(k) or '' for k in ('id', 'class', 'data-testid', 'data-e2e', 'aria-label'))
            if (parent.tag in ('nav', 'aside', 'footer') or re.search(r'recommend|related|suggest', marker, re.I)
                    or 'hidden' in parent.attrs or parent.attrs.get('aria-hidden') == 'true'
                    or re.search(r'display\s*:\s*none|visibility\s*:\s*hidden', parent.attrs.get('style') or '', re.I)):
                excluded = True
            parent = parent.parent
        if excluded:
            continue
        link = urljoin(url, node.attrs.get('href', ''))
        try:
            doc_id = scribd_url(link).group(1)
        except ValueError:
            continue
        card_title = next((n.text() for n in node.nodes() if has_class(n, 'under_title') and n.text().strip()), None)
        title = card_title or node.attrs.get('title') or node.attrs.get('aria-label') or node.text()
        title = ' '.join(title.split())
        if not title:
            continue
        if doc_id not in seen:
            seen.add(doc_id)
            documents.append(Document(doc_id, title, 'https://www.scribd.com' + urlsplit(link).path))
    if not documents:
        raise ProfileNotReady('Inventar neconfirmat: lista nu conține documente identificabile; nu raportez zero documente.')
    return documents


def load_remaining_pages(page, args, documents, check_profile):
    target_path = urlsplit(args.url).path.rstrip('/')
    state = {'ended': False, 'limit': None}

    def on_response(resp):
        parts = urlsplit(resp.url)
        if parts.path.rstrip('/') == target_path and 'page=' in parts.query:
            if resp.status in (429, 507):
                state['limit'] = resp.status
            elif resp.status in (301, 302, 303, 307, 308, 404):
                state['ended'] = True

    page.on('response', on_response)
    load_more = page.locator('.auto__profiles_view_all .load_more')
    cells = page.locator('.auto__profiles_view_all .document_cells li.document_cell')
    for _ in range(100):
        check_profile_title(page.title())
        check_profile(page.url)
        if state['limit']:
            raise ServiceLimit(f"Limitare explicită HTTP {state['limit']} la paginarea profilului.")
        if state['ended'] or load_more.count() == 0:
            break
        control = load_more.first
        classes = (control.get_attribute('class') or '').split()
        end_marker = control.locator('.empty_text')
        if 'empty' in classes or (end_marker.count() > 0 and end_marker.first.is_visible()):
            break
        previous_docs = len(documents)
        previous_cells = cells.count()
        control.scroll_into_view_if_needed(timeout=args.timeout * 1000)
        step_deadline = time.monotonic() + min(args.timeout, 15)
        while True:
            check_profile_title(page.title())
            check_profile(page.url)
            if state['limit']:
                raise ServiceLimit(f"Limitare explicită HTTP {state['limit']} la paginarea profilului.")
            if state['ended']:
                break
            if end_marker.count() > 0 and end_marker.first.is_visible():
                state['ended'] = True
                break
            current_classes = (control.get_attribute('class') or '').split()
            if previous_cells > 0:
                if cells.count() > previous_cells and 'loading' not in current_classes:
                    break
            elif len(parse_profile(page.content(), args.url)) > previous_docs:
                break
            remaining = step_deadline - time.monotonic()
            if remaining <= 0:
                break
            page.wait_for_timeout(min(250, remaining * 1000))
        documents = parse_profile(page.content(), args.url)
        if state['ended'] or len(documents) <= previous_docs:
            break
        if args.delay > 0:
            page.wait_for_timeout(min(args.delay, 2) * 1000)
    return documents


def fetch_profile(args):
    scribd_url(args.url, profile=True)
    if getattr(args, 'all_pages', False) and not (args.session or args.reader == 'browser'):
        raise ValueError('--all-pages necesită citirea prin browser (--reader browser).')

    def check_profile(final_url):
        scribd_url(final_url, profile=True)
        if urlsplit(final_url).path.rstrip('/') != urlsplit(args.url).path.rstrip('/'):
            raise ValueError('Profil necitit: redirecționare către alt profil; nu îl explorez.')

    if args.session or args.reader == 'browser':
        with official_session(args) as context:
            page = context.new_page()
            response = page.goto(args.url, wait_until='domcontentloaded', timeout=args.timeout * 1000)
            check_profile_title(page.title())
            if response and response.status >= 400:
                raise ValueError(f'Profil necitit: HTTP {response.status}')
            deadline = time.monotonic() + args.timeout
            while True:
                check_profile_title(page.title())
                check_profile(page.url)
                try:
                    documents = parse_profile(page.content(), args.url)
                    break
                except ProfileNotReady as exc:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ProfileNotReady(f'{exc} Lista nu a apărut în {args.timeout} secunde.') from exc
                    page.wait_for_timeout(min(200, remaining * 1000))
            if getattr(args, 'all_pages', False):
                documents = load_remaining_pages(page, args, documents, check_profile)
            return documents
    request = Request(args.url, headers={'User-Agent': 'Mozilla/5.0 (CulegPDF)'})
    with urlopen(request, timeout=args.timeout) as response:
        check_profile(response.url)
        html = response.read().decode('utf-8', errors='replace')
    return parse_profile(html, args.url)


def readable_pdf(path):
    from pypdf import PdfReader
    try:
        if not path.is_file():
            return False, 'fișier inexistent'
        with path.open('rb') as stream:
            reader = PdfReader(stream, strict=True)
            if reader.is_encrypted:
                return False, 'PDF criptat; deschiderea necesită verificare'
            if len(reader.pages) < 1:
                return False, 'PDF fără pagini'
            for page in reader.pages:
                page.get_contents()
        return True, ''
    except Exception as exc:
        return False, f'PDF care nu se deschide: {exc}'


def inventory(documents, dest, bindings):
    files = defaultdict(list)
    all_files = []
    if dest.exists() and not dest.is_dir():
        raise ValueError('--dest trebuie să fie un folder.')
    if dest.exists():
        def scan_error(exc):
            raise exc
        for folder, dirs, names in os.walk(dest, onerror=scan_error):
            dirs.sort()
            for name in sorted(names):
                path = Path(folder) / name
                if path.suffix.casefold() == '.pdf':
                    files[title_key(path.stem)].append(path)
                    all_files.append(path)
    titles = Counter(title_key(d.title) for d in documents)
    owners = defaultdict(set)
    claimed = set()
    for doc in documents:
        key = title_key(doc.title)
        paths = [Path(bindings[doc.id]).resolve()] if doc.id in bindings else list(files[key])
        doc.candidates = paths
        if doc.id in bindings or paths:
            for path in paths:
                claimed.add(path.resolve())
        # Un titlu deja ambiguu nu contrazice o asociere explicită pentru alt ID.
        if doc.id in bindings or (titles[key] == 1 and len(paths) == 1):
            for path in paths:
                owners[path.resolve()].add(doc.id)
    unclaimed = [path for path in all_files if path.resolve() not in claimed]
    similar_matches = {}
    similar_owners = defaultdict(set)
    for doc in documents:
        if doc.id not in bindings and not doc.candidates:
            matches = [path for path in unclaimed if is_similar_name(doc.title, path.stem)]
            if matches:
                similar_matches[doc.id] = matches
                for path in matches:
                    similar_owners[path.resolve()].add(doc.id)
    for doc in documents:
        key = title_key(doc.title)
        doc.status, doc.reason = 'lipsește', ''
        if doc.id not in bindings and titles[key] > 1:
            if not doc.candidates and doc.id in similar_matches:
                doc.candidates = similar_matches[doc.id]
            doc.status, doc.reason = 'de verificat', 'mai multe documente au același titlu; asociază explicit ID → fișier'
        elif len(doc.candidates) > 1:
            doc.status, doc.reason = 'de verificat', 'mai multe fișiere au același nume normalizat'
        elif doc.candidates:
            valid, reason = readable_pdf(doc.candidates[0])
            if len(owners[doc.candidates[0].resolve()]) > 1:
                valid, reason = False, 'același fișier este candidat pentru mai multe ID-uri'
            doc.status = 'existent' if valid else 'de verificat'
            doc.reason = reason
        elif doc.id in similar_matches:
            matches = similar_matches[doc.id]
            doc.candidates = matches
            doc.status = 'de verificat'
            if len(matches) > 1:
                doc.reason = 'mai multe fișiere asemănătoare; verifică și asociază explicit ID → fișier'
            elif len(similar_owners[matches[0].resolve()]) > 1:
                doc.reason = 'același fișier asemănător este candidat pentru mai multe ID-uri; verifică și asociază explicit ID → fișier'
            else:
                doc.reason = 'nume asemănător (potrivire neexactă); verifică și asociază explicit ID → fișier'
    return documents


def load_state(path, dest):
    if not path.exists():
        state = {'version': 1, 'dest': str(dest.resolve()), 'bindings': {}, 'results': {}, 'problems': {}}
    else:
        state = json.loads(path.read_text(encoding='utf-8'))
    if state.get('version') != 1 or state.get('dest') != str(dest.resolve()):
        raise ValueError('Progres incompatibil sau asociat altei destinații; alege alt --state.')
    if (not isinstance(state.get('bindings'), dict) or not isinstance(state.get('results'), dict)
            or not isinstance(state.get('problems', {}), dict)):
        raise ValueError('Progres invalid.')
    state.setdefault('problems', {})
    # CSV-ul poate recupera problemele și dacă s-a ales alt fișier --state.
    report = dest / 'raport_probleme.csv'
    if report.exists():
        with report.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != ['titlu', 'url', 'motiv']:
                raise ValueError('raport_probleme.csv are un format necunoscut; nu îl suprascriu.')
            for row in reader:
                doc_id = scribd_url(row['url']).group(1)
                state['problems'].setdefault(doc_id, {'title': row['titlu'], 'url': row['url'], 'reason': row['motiv']})
    return state


def save_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(state, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_reports(dest, problems):
    """Înlocuire atomică per raport; CSV primul pentru recuperarea la reluare."""
    rows = list({problem['url']: problem for problem in problems.values()}.values())
    for name in ('raport_probleme.csv', 'linkuri_cu_probleme.txt'):
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='', dir=dest, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                if name.endswith('.csv'):
                    writer = csv.writer(stream)
                    writer.writerow(['titlu', 'url', 'motiv'])
                    writer.writerows((row['title'], row['url'], row['reason']) for row in rows)
                else:
                    stream.writelines(row['url'] + '\n' for row in rows)
                stream.flush()
                os.fsync(stream.fileno())
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
        try:
            temporary.replace(dest / name)
        finally:
            temporary.unlink(missing_ok=True)


def record_result(state, doc):
    state['results'][doc.id] = {'title': doc.title, 'url': doc.url, 'status': doc.status, 'reason': doc.reason}
    if doc.status in ('existent', 'descărcat'):
        state['problems'].pop(doc.id, None)
    elif doc.status == 'de verificat':
        state['problems'][doc.id] = {'title': doc.title, 'url': doc.url, 'reason': doc.reason}


def checkpoint(path, state, dest):
    save_state(path, state)
    write_reports(dest, state['problems'])


class ServiceLimit(Exception):
    pass


def check_service(page, response=None):
    if response and response.status in (429, 507):
        raise ServiceLimit(f'Limitare explicită HTTP {response.status}; lot oprit.')
    if response and response.status >= 400:
        raise ValueError(f'Pagina oficială a răspuns HTTP {response.status}.')
    text = page.locator('body').inner_text().casefold()
    if re.search(r'too many requests|you(?: have|\x27ve) reached (?:your |the )?(?:daily )?download limit|download limit (?:has been )?reached|ai atins limita de descărc', text):
        raise ServiceLimit('Limită explicită de descărcare; lot oprit.')
    if re.search(r'log in to download|sign in to download|autentificare necesară', text):
        raise ValueError('Autentificare necesară pentru descărcarea oficială.')
    if re.search(r'subscribe to download|upgrade to download|subscription required', text):
        raise ValueError('Documentul cere abonament.')


@contextmanager
def official_session(args):
    from playwright.sync_api import sync_playwright
    # Sesiunea este importată read-only; nu salvăm cookie-uri la închidere.
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, channel=args.channel)
        try:
            options = {'storage_state': str(args.session)} if args.session else {}
            context = browser.new_context(**options, accept_downloads=True)
            try:
                yield context
            finally:
                context.close()
        finally:
            browser.close()


def official_transfer(context, doc, temporary, timeout):
    page = context.new_page()
    try:
        response = page.goto(doc.url, wait_until='domcontentloaded', timeout=timeout * 1000)
        check_service(page, response)
        if scribd_url(page.url).group(1) != doc.id:
            raise ValueError('Redirecționare către alt document; nu îl descarc.')
        # Doar controlul oficial al paginii documentului; fără endpointuri deduse.
        control = page.locator('[data-e2e="download_button"], [data-e2e="download-button"], [data-testid="download-button"]').or_(
            page.get_by_role('button', name=re.compile(r'^(Download|Descărcați)(?:\s+PDF)?$', re.I))
        ).filter(visible=True)
        try:
            control.first.wait_for(state='visible', timeout=timeout * 1000)
        except Exception as exc:
            check_service(page)
            raise ValueError('Opțiunea oficială de descărcare este indisponibilă în sesiune.') from exc
        if control.count() != 1:
            raise ValueError('Opțiunea oficială de descărcare nu este disponibilă sau nu este identificată unic în sesiune.')
        downloads = []

        def on_download(transfer):
            downloads.append(transfer)

        page.on('download', on_download)
        control.click(timeout=timeout * 1000)
        # Ignorăm bannerul de cookie-uri (Osano), care are tot role="dialog".
        dialog = page.locator('[role="dialog"]:not(.osano-cm-dialog):not([aria-label*="cookie" i])').filter(visible=True)
        deadline = time.monotonic() + timeout
        while not downloads and dialog.count() != 1:
            check_service(page)
            if time.monotonic() >= deadline:
                raise ValueError('Nu a început transferul și nu apare dialogul oficial; verifică sesiunea/abonamentul.')
            page.wait_for_timeout(100)
        check_service(page)
        if downloads:
            transfer = downloads[0]
        else:
            dialog_text = dialog.first.inner_text().casefold()
            if re.search(r'start\s+\d+-day\s+free\s+trial|free\s+trial|download\s+free\s+for\s+\d+\s+days|subscribe|upgrade\s+to\s+download|upload\s+to\s+download|cancel\s+anytime', dialog_text):
                raise ValueError('Documentul cere abonament activ în sesiunea Scribd (dialogul oferă probă gratuită / abonament).')
            if re.search(r'sign\s+in|log\s+in|autentificare', dialog_text):
                raise ValueError('Autentificare necesară pentru descărcarea oficială.')
            pdf_option = dialog.first.get_by_role('radio', name=re.compile(r'^PDF', re.I))
            if pdf_option.count() == 1:
                pdf_option.check(timeout=timeout * 1000)
                button = dialog.first.get_by_role('button', name=re.compile(r'^(Download|Descărcați)(?:\s+(?:as\s+)?PDF)?(?:\s*\([^)]*\))?$', re.I)).filter(visible=True)
                if button.count() != 1:
                    raise ValueError('Butonul oficial de confirmare nu este identificat unic.')
            elif pdf_option.count() == 0:
                pdf_name = re.compile(r'^(Download|Descărcați)\s+(?:as\s+)?PDF(?:\s*\([^)]*\))?$', re.I)
                button = dialog.first.get_by_role('button', name=pdf_name).or_(
                    dialog.first.get_by_role('link', name=pdf_name)
                ).filter(visible=True)
                if button.count() != 1:
                    raise ValueError('Documentul nu oferă format PDF în dialogul oficial.')
            else:
                raise ValueError('Documentul nu oferă format PDF identificat unic în dialogul oficial.')
            try:
                with page.expect_download(timeout=timeout * 1000) as event:
                    button.click(timeout=timeout * 1000)
                transfer = event.value
            except Exception:
                check_service(page)
                raise
        if not transfer.suggested_filename.casefold().endswith('.pdf'):
            transfer.cancel()
            raise ValueError('Transferul oferă alt format decât PDF.')
        transfer.save_as(str(temporary))
        failure = transfer.failure()
        if failure:
            raise ValueError(f'Transfer eșuat: {failure}')
        transfer.delete()
    finally:
        page.close()


def clean_name(title):
    from culegpdf import filename
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', title).strip(' .')[:120].rstrip(' .') or 'Document'
    return filename(value + '.pdf')


def publish(temporary, dest, doc):
    from culegpdf import save_pdf
    valid, reason = readable_pdf(temporary)
    if not valid:
        raise ValueError(reason)
    name = clean_name(doc.title)
    target = dest / name
    if target.exists():
        target = dest / f'{Path(name).stem} [{doc.id}].pdf'
    save_pdf(temporary, target)
    return target.resolve()


def show(documents, downloaded=0):
    for doc in documents:
        print(f'{doc.status}: {doc.title} [ID {doc.id}]')
        print(f'  {doc.url}')
        for path in doc.candidates:
            print(f'  fișier: {path}')
        if not doc.candidates:
            print('  fișier: —')
        if doc.reason:
            print(f'  motiv: {doc.reason}')
    counts = Counter(d.status for d in documents)
    print(f"Total: {len(documents)}; existente: {counts['existent']}; descărcate: {downloaded}; lipsește: {counts['lipsește']}; de verificat: {counts['de verificat']}.")


def run(args):
    digest = hashlib.sha256(str(args.dest.resolve()).encode()).hexdigest()[:16]
    state_path = args.state or Path('.local') / 'scribd' / f'{digest}.json'
    state = load_state(state_path, args.dest)
    for binding in args.associate:
        doc_id, separator, value = binding.partition('=')
        if not separator or not doc_id.isdigit() or not value:
            raise ValueError('--associate trebuie să fie ID=/cale/fișier.pdf')
        state['bindings'][doc_id] = str(Path(value).resolve())
    try:
        documents = inventory(fetch_profile(args), args.dest, state['bindings'])
    except Exception:
        if not args.dry_run:
            args.dest.mkdir(parents=True, exist_ok=True)
            checkpoint(state_path, state, args.dest)
            print(f"Linkuri cu probleme cunoscute rămase: {len(state['problems'])}; lista: {args.dest / 'linkuri_cu_probleme.txt'}")
        else:
            for problem in state['problems'].values():
                print(f"Problemă nerezolvată: {problem['title']} | {problem['url']} | {problem['reason']}")
        raise
    for doc in documents:
        record_result(state, doc)
    if args.dry_run:
        show(documents)
        for problem in state['problems'].values():
            print(f"Problemă nerezolvată: {problem['title']} | {problem['url']} | {problem['reason']}")
        print(f"Linkuri cu probleme: {len({p['url'] for p in state['problems'].values()})} (doar în terminal).")
        print('DRY-RUN: doar citirea profilului și a bibliotecii; fără transferuri sau scrieri de progres/asocieri.')
        return 0
    args.dest.mkdir(parents=True, exist_ok=True)
    # Persistăm și inventarul încă neîncercat; progresul anterior nu dovedește existența unui PDF.
    checkpoint(state_path, state, args.dest)
    queue = [d for d in documents if d.status == 'lipsește']
    downloaded = 0
    try:
        if queue:
            if not args.session:
                for doc in queue:
                    doc.status, doc.reason = 'de verificat', 'Autentificare necesară: furnizează --session cu storage_state Playwright. Niciun transfer încercat.'
                    record_result(state, doc)
                    checkpoint(state_path, state, args.dest)
                return 1
            with official_session(args) as context:
                for doc in queue[:args.limit]:
                    stop = False
                    try:
                        # Transferul temporar stă pe același volum cu destinația.
                        with tempfile.TemporaryDirectory(prefix='.culegpdf-', dir=args.dest) as root:
                            temporary = Path(root) / 'transfer.pdf'
                            official_transfer(context, doc, temporary, args.timeout)
                            target = publish(temporary, args.dest, doc)
                        state['bindings'][doc.id] = str(target)
                        doc.status, doc.candidates = 'descărcat', [target]
                        downloaded += 1
                    except KeyboardInterrupt:
                        doc.status, doc.reason = 'de verificat', 'Transfer întrerupt; verifică fișierele înainte de reluare.'
                        raise
                    except Exception as exc:
                        doc.reason = str(exc)
                        doc.status = 'de verificat'
                        stop = (isinstance(exc, ServiceLimit)
                                or (isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT))
                                or bool(re.search(r'ENOSPC|EDQUOT|no space left|disk full|not enough (?:disk )?space', str(exc), re.I)))
                    finally:
                        record_result(state, doc)
                        checkpoint(state_path, state, args.dest)
                    if stop:
                        print('Lot oprit; progres păstrat.')
                        break
                    time.sleep(args.delay)
    finally:
        show(documents, downloaded)
        current_ids = {doc.id for doc in documents}
        for doc_id, problem in state['problems'].items():
            if doc_id not in current_ids:
                print(f"Problemă păstrată din altă rulare: {problem['title']} | {problem['url']} | {problem['reason']}")
        print(f'Progres: {state_path}')
        print(f"Linkuri cu probleme rămase: {len({p['url'] for p in state['problems'].values()})}; lista: {args.dest / 'linkuri_cu_probleme.txt'}")
    return int(bool(state['problems']) or any(d.status in ('lipsește', 'de verificat') for d in documents))


def add_parser(commands, positive):
    parser = commands.add_parser('scribd-profile', help='Inventariază o singură pagină Scribd și verifică biblioteca PDF.')
    parser.add_argument('--url', required=True)
    parser.add_argument('--dest', required=True, type=Path)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--all-pages', action='store_true', help='Derulează lista /uploads a aceluiași profil până la capătul paginării (numai cu --reader browser).')
    parser.add_argument('--state', type=Path, help='Progres JSON local (implicit .local/scribd/<dest-hash>.json).')
    parser.add_argument('--associate', action='append', default=[], metavar='ID=FIȘIER', help='Asociere explicită; repetabilă, salvată numai la rulare reală.')
    parser.add_argument('--session', type=Path, help='Sesiune Playwright storage_state JSON, citită fără modificări.')
    parser.add_argument('--reader', choices=('http', 'browser'), default='browser', help='Citirea profilului: browser fără cont implicit, cu așteptare finită a listei; HTTP explicit. --session implică browser.')
    parser.add_argument('--channel', choices=('chromium', 'chrome'), default='chromium')
    parser.add_argument('--limit', type=positive)
    parser.add_argument('--timeout', type=positive, default=45)
    parser.add_argument('--delay', type=float, default=2)
    parser.set_defaults(func=run)
