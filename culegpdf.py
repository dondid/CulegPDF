"""Colectează linkuri din cataloage și descarcă PDF-uri cu Playwright sau HTTP."""

import argparse
from contextlib import contextmanager
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import tempfile
import time
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import Request, urlopen


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("Valoarea trebuie să fie pozitivă.")
    return number


def normalize(value, base=None):
    url = urljoin(base, value) if base else value
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"URL HTTP(S) invalid: {value}")
    return quote(url, safe=":/?#[]@!$&'()*+,;=%")


def filename(url):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", unquote(urlsplit(url).path.split("/")[-1]))
    if not name.lower().endswith(".pdf") or name in (".pdf", "..pdf"):
        raise ValueError("Linkul trebuie să conțină un nume de fișier .pdf.")
    if name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        name = "_" + name
    return name


def pdf(path):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return stream.read(5) == b"%PDF-"


def existing(dest, url, name):
    target = dest / name
    if pdf(target):
        return target
    parts = urlsplit(url).path.split("/")
    legacy = dest / (parts[-2] + "_" + name[:160])
    return legacy if pdf(legacy) else None


class Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hrefs = []
        self.values = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if value:
                self.values.append(value)
                if tag == "a" and key == "href":
                    self.hrefs.append(value)


def read_html(url):
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (CulegPDF)"})
    with urlopen(request, timeout=30) as response:
        html = response.read().decode(response.headers.get_content_charset() or "utf-8", errors="replace")
    links = Links()
    links.feed(html)
    return links


def write_list(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text("".join(value + "\n" for value in values), encoding="utf-8")
    temporary.replace(path)


def extract(args):
    config = json.loads(args.site.read_text(encoding="utf-8"))
    books, urls = {}, {}
    book_re = re.compile(config["book_pattern"])
    pdf_re = re.compile(r"[^\s'\"<>\(\)]+\.pdf(?:\?[^\s'\"<>\(\)]*)?", re.I)
    for number in range(1, args.pages + 1):
        url = config["catalog"] if number == 1 else config["pagination"].format(page=number)
        links = read_html(normalize(url))
        for href in links.hrefs:
            if book_re.search(href):
                books[normalize(href, url)] = None
        for value in links.values:
            for match in pdf_re.findall(value):
                urls[normalize(match, url)] = None
        time.sleep(args.delay)
    for book in list(books)[:args.limit_books]:
        links = read_html(book)
        for value in links.values:
            for match in pdf_re.findall(value):
                urls[normalize(match, book)] = None
        time.sleep(args.delay)
    if not urls:
        raise ValueError("Nu am găsit PDF-uri; lista de ieșire nu a fost modificată.")
    write_list(args.output, urls)
    print(f"{len(urls)} linkuri salvate în {args.output}")
    return 0


@contextmanager
def browser(args):
    from playwright.sync_api import sync_playwright

    args.temp_dir.mkdir(parents=True, exist_ok=True)
    if args.profile_dir is not None:
        args.profile_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.temp_dir) as temporary, \
         tempfile.TemporaryDirectory(prefix="culegpdf-profil-", dir=args.profile_dir) as profile_temporary:
        root = Path(temporary)
        profile = Path(profile_temporary) / "profil"
        (profile / "Default").mkdir(parents=True)
        (profile / "Default" / "Preferences").write_text(json.dumps({
            "plugins": {"always_open_pdf_externally": True}
        }), encoding="utf-8")
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                str(profile), channel=args.channel, headless=not args.headed,
                accept_downloads=True, downloads_path=str(root / "transferuri"),
            )
            try:
                yield context, root
            finally:
                context.close()


@contextmanager
def http_session(args):
    args.temp_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.temp_dir) as temporary:
        yield None, Path(temporary)


def save_pdf(temporary, target):
    if not pdf(temporary):
        raise ValueError("Răspunsul nu începe cu %PDF-.")
    if target.exists():
        raise ValueError("Destinația există deja; nu o suprascriu.")
    # Modul exclusiv protejează și de un fișier apărut între timp.
    # Copierea funcționează inclusiv între volume Linux și Windows.
    output = target.open("xb")
    try:
        with output:
            with temporary.open("rb") as source:
                shutil.copyfileobj(source, output)
    except BaseException:
        target.unlink()
        raise


def transfer_http(url, target, root, timeout):
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (CulegPDF)"})
    temporary = root / "carte.part"
    with urlopen(request, timeout=timeout) as response:
        with temporary.open("wb") as output:
            shutil.copyfileobj(response, output)
    save_pdf(temporary, target)


def transfer(context, url, target, root, timeout):
    from playwright.sync_api import Error

    page = context.new_page()
    try:
        with page.expect_download(timeout=timeout) as event:
            try:
                page.goto(url, wait_until="commit", timeout=timeout)
            except Error as exc:
                if not any(marker in str(exc) for marker in ("Download is starting", "net::ERR_ABORTED")):
                    raise
        temporary = root / "carte.part"
        event.value.save_as(str(temporary))
        save_pdf(temporary, target)
        event.value.delete()
    finally:
        page.close()


def download(args):
    rows = list(dict.fromkeys(row.strip() for row in args.list.read_text(encoding="utf-8-sig").splitlines() if row.strip() and not row.lstrip().startswith("#")))
    pending, seen, available = {}, set(), 0
    for row in rows:
        try:
            url = normalize(row, args.base_url)
            name = filename(url)
            if name.casefold() in seen:
                raise ValueError("Nume repetat: verifică manual linkurile.")
            seen.add(name.casefold())
            found = existing(args.dest, url, name)
            if found:
                available += 1
                print(f"EXISTĂ: {found.name}")
                continue
            pending[row] = (url, name)
            print(f"LIPSEȘTE: {name}")
        except (ValueError, OSError) as exc:
            pending[row] = None
            print(f"DE VERIFICAT: {row}: {exc}")
    print(f"{len(rows)} linkuri: {available} existente, {len(pending)} rămase.")
    if args.dry_run:
        # Toate operațiile cu efecte secundare trebuie să rămână după acest retur.
        print("DRY-RUN: fără rețea, browser, redenumiri sau scrieri de fișiere.")
        return 0
    args.dest.mkdir(parents=True, exist_ok=True)
    # Salvează și linkurile încă neîncercate, inclusiv la întrerupere.
    write_list(args.remaining, pending)
    if not any(pending.values()):
        return int(bool(pending))
    try:
        with (http_session(args) if args.transport == "http" else browser(args)) as (context, root):
            for row, item in list(pending.items()):
                if item is None:
                    continue
                if args.limit is not None and args.limit == 0:
                    break
                if args.limit is not None:
                    args.limit -= 1
                url, name = item
                try:
                    if args.transport == "http":
                        transfer_http(url, args.dest / name, root, args.timeout)
                    else:
                        transfer(context, url, args.dest / name, root, args.timeout * 1000)
                    del pending[row]
                    print(f"SALVAT: {name}", flush=True)
                except Exception as exc:
                    print(f"EȘEC: {name}: {exc}", flush=True)
                write_list(args.remaining, pending)
                time.sleep(args.delay)
    finally:
        write_list(args.remaining, pending)
        print(f"Linkuri rămase: {args.remaining} ({len(pending)})")
    return int(bool(pending))


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    collect = commands.add_parser("extract", help="Extrage o listă dintr-un catalog HTML.")
    collect.add_argument("--site", type=Path, required=True)
    collect.add_argument("--pages", type=positive, default=1)
    collect.add_argument("--limit-books", type=positive, default=None)
    collect.add_argument("--output", type=Path, required=True)
    collect.set_defaults(func=extract)
    fetch = commands.add_parser("download", help="Verifică sau descarcă lista de PDF-uri.")
    fetch.add_argument("--list", type=Path, required=True)
    fetch.add_argument("--dest", type=Path, required=True)
    fetch.add_argument("--temp-dir", type=Path, required=True)
    fetch.add_argument("--profile-dir", type=Path,
                       help="Folder pentru profilul temporar al browserului (implicit: directorul temporar al sistemului, inclusiv TMPDIR).")
    fetch.add_argument("--remaining", type=Path, required=True)
    fetch.add_argument("--base-url", help="Bază explicită pentru liste cu linkuri relative.")
    fetch.add_argument("--dry-run", action="store_true", help="Verifică local lista, fără rețea sau scrieri de fișiere.")
    fetch.add_argument("--limit", type=positive, help="Numărul maxim de transferuri încercate.")
    fetch.add_argument("--transport", choices=("browser", "http"), default="browser",
                       help="browser (implicit) sau HTTP direct, fără profil Chromium.")
    fetch.add_argument("--channel", choices=("chromium", "chrome"), default="chromium")
    fetch.add_argument("--headed", action="store_true", help="Deschide fereastra browserului.")
    fetch.add_argument("--timeout", type=positive, default=300)
    fetch.set_defaults(func=download)
    from scribd_profile import add_parser
    add_parser(commands, positive)
    for command in (collect, fetch):
        command.add_argument("--delay", type=float, default=2)
    return root


def main():
    args = parser().parse_args()
    if args.delay < 0:
        raise SystemExit("--delay trebuie să fie >= 0.")
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("Întrerupt. Reia folosind lista rămasă.")
        return 130
    except Exception as exc:
        print(f"Eroare: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
