import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import culegpdf


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "lista.txt"
        self.source.write_text("https://example.org/a.pdf\nhttps://example.org/b.pdf\n", encoding="utf-8")
        self.dest = self.root / "pdf"
        self.dest.mkdir()
        self.report = self.root / "ramase.txt"

    def args(self, *extra):
        return culegpdf.parser().parse_args([
            "download", "--list", str(self.source), "--dest", str(self.dest),
            "--temp-dir", str(self.root / "temp"), "--remaining", str(self.report),
            "--delay", "0", *extra,
        ])

    def run_download(self, *extra):
        with contextlib.redirect_stdout(io.StringIO()):
            return culegpdf.download(self.args(*extra))

    def test_dry_run_does_not_write_or_open_browser(self):
        (self.dest / "a.pdf").write_bytes(b"%PDF-1.7\n")
        self.report.write_text("raport anterior", encoding="utf-8")
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        with patch("culegpdf.browser", side_effect=AssertionError("Browser pornit")), \
             patch("culegpdf.urlopen", side_effect=AssertionError("Rețea accesată")), \
             patch("culegpdf.transfer", side_effect=AssertionError("Transfer pornit")), \
             patch.object(Path, "mkdir", side_effect=AssertionError("Folder creat")), \
             patch.object(Path, "rename", side_effect=AssertionError("Fișier redenumit")), \
             patch.object(Path, "write_text", side_effect=AssertionError("Fișier scris")):
            self.assertEqual(self.run_download("--dry-run"), 0)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        self.assertFalse((self.root / "temp").exists())

    def test_dry_run_with_missing_destination_and_invalid_links(self):
        self.dest = self.root / "nu-exista"
        self.source.write_text("nu-este-url\nhttps://example.org/a.pdf\nhttps://other.org/a.pdf\n")
        with patch("culegpdf.browser", side_effect=AssertionError("Browser pornit")):
            self.assertEqual(self.run_download("--dry-run"), 0)
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.report.exists())
        self.assertFalse((self.root / "temp").exists())

    def test_browser_startup_failure_preserves_pending_list(self):
        with patch("culegpdf.browser", side_effect=RuntimeError("Browser indisponibil")):
            with self.assertRaises(RuntimeError), contextlib.redirect_stdout(io.StringIO()):
                culegpdf.download(self.args())
        self.assertEqual(self.source.read_text(), self.report.read_text())

    def test_browser_profile_is_separate_from_downloads_and_cleaned_on_error(self):
        profiles = self.root / "profiles"
        args = self.args("--profile-dir", str(profiles))
        with patch("playwright.sync_api.sync_playwright") as start:
            chromium = start.return_value.__enter__.return_value.chromium
            with self.assertRaisesRegex(RuntimeError, "transfer întrerupt"):
                with culegpdf.browser(args) as (context, root):
                    call = chromium.launch_persistent_context.call_args
                    profile = Path(call.args[0])
                    self.assertTrue(profile.is_relative_to(profiles))
                    self.assertFalse(profile.is_relative_to(args.temp_dir))
                    self.assertEqual(root.parent, args.temp_dir)
                    self.assertEqual(call.kwargs["downloads_path"], str(root / "transferuri"))
                    prefs = json.loads((profile / "Default" / "Preferences").read_text())
                    self.assertTrue(prefs["plugins"]["always_open_pdf_externally"])
                    raise RuntimeError("transfer întrerupt")
            context.close.assert_called_once()
            self.assertFalse(root.exists())
            self.assertFalse(profile.parent.exists())

    def test_dry_run_does_not_create_profile_directory(self):
        profiles = self.root / "profiles"
        self.assertEqual(self.run_download("--profile-dir", str(profiles), "--dry-run"), 0)
        self.assertFalse(profiles.exists())

    def fake_transfer_context(self, content=b"%PDF-1.7\n"):
        context = MagicMock()
        event = context.new_page.return_value.expect_download.return_value.__enter__.return_value
        event.value.save_as.side_effect = lambda path: Path(path).write_bytes(content)
        return context

    def test_http_download_without_browser_and_cleanup(self):
        response = io.BytesIO(b"%PDF-1.7\n")
        with patch("culegpdf.urlopen", return_value=response), \
             patch("culegpdf.browser", side_effect=AssertionError("Browser pornit")):
            self.assertEqual(self.run_download("--transport", "http", "--limit", "1"), 1)
        self.assertEqual((self.dest / "a.pdf").read_bytes(), b"%PDF-1.7\n")
        self.assertEqual(self.report.read_text(), "https://example.org/b.pdf\n")
        self.assertEqual(list((self.root / "temp").iterdir()), [])

    def test_http_rejects_html_and_retains_failed_links(self):
        with patch("culegpdf.urlopen", side_effect=lambda *a, **k: io.BytesIO(b"<html>eroare</html>")):
            self.assertEqual(self.run_download("--transport", "http"), 1)
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(self.report.read_text(), self.source.read_text())

    def test_http_dry_run_does_not_open_network_or_create_session(self):
        with patch("culegpdf.urlopen", side_effect=AssertionError("Rețea accesată")), \
             patch("culegpdf.http_session", side_effect=AssertionError("Sesiune pornită")):
            self.assertEqual(self.run_download("--transport", "http", "--dry-run"), 0)
        self.assertFalse(self.report.exists())
        self.assertFalse((self.root / "temp").exists())

    def test_transfer_between_volumes_without_rename(self):
        context = self.fake_transfer_context()
        target = self.dest / "a.pdf"
        with patch.object(Path, "rename", side_effect=OSError("Volumes diferite")):
            culegpdf.transfer(context, "https://example.org/a.pdf", target, self.root, 1000)
        self.assertEqual(target.read_bytes(), b"%PDF-1.7\n")
        context.new_page.return_value.close.assert_called_once()

    def test_transfer_refuses_overwrite_and_invalid_pdf(self):
        target = self.dest / "a.pdf"
        target.write_bytes(b"fisier existent")
        with self.assertRaises(ValueError):
            culegpdf.transfer(self.fake_transfer_context(), "https://example.org/a.pdf", target, self.root, 1000)
        self.assertEqual(target.read_bytes(), b"fisier existent")
        missing = self.dest / "b.pdf"
        with self.assertRaises(ValueError):
            culegpdf.transfer(self.fake_transfer_context(b"<html>eroare</html>"), "https://example.org/b.pdf", missing, self.root, 1000)
        self.assertFalse(missing.exists())

    def test_interrupted_local_copy_removes_partial_pdf(self):
        target = self.dest / "a.pdf"
        def interrupted(source, output):
            output.write(b"%PDF-")
            raise KeyboardInterrupt()
        with patch("culegpdf.shutil.copyfileobj", interrupted), self.assertRaises(KeyboardInterrupt):
            culegpdf.transfer(self.fake_transfer_context(), "https://example.org/a.pdf", target, self.root, 1000)
        self.assertFalse(target.exists())

    def test_remaining_includes_failed_and_unattempted_urls(self):
        @contextlib.contextmanager
        def fake_browser(args):
            yield None, self.root

        with patch("culegpdf.browser", fake_browser), patch("culegpdf.transfer", side_effect=ValueError("eșec")):
            self.assertEqual(self.run_download("--limit", "1"), 1)
        self.assertEqual(self.source.read_text(), self.report.read_text())

    def test_retry_can_use_same_file_as_report(self):
        @contextlib.contextmanager
        def fake_browser(args):
            yield None, self.root

        def transfer(context, url, target, root, timeout):
            target.write_bytes(b"%PDF-1.7\n")

        with patch("culegpdf.browser", fake_browser), patch("culegpdf.transfer", transfer):
            self.run_download("--remaining", str(self.source), "--limit", "1")
        self.assertEqual(self.source.read_text(), "https://example.org/b.pdf\n")
        self.assertTrue(culegpdf.pdf(self.dest / "a.pdf"))

    def test_legacy_file_is_recognized_without_rename(self):
        legacy = self.dest / "id_a.pdf"
        legacy.write_bytes(b"%PDF-1.7\n")
        self.assertEqual(culegpdf.existing(self.dest, "https://example.org/id/a.pdf", "a.pdf"), legacy)
        self.assertFalse((self.dest / "a.pdf").exists())

    def test_catalog_resolves_relative_and_onclick_links(self):
        config = self.root / "site.json"
        config.write_text(json.dumps({
            "catalog": "https://example.org/catalog/",
            "pagination": "https://example.org/catalog/{page}/",
            "book_pattern": "/carte/",
        }))
        def html(url):
            links = culegpdf.Links()
            links.feed('<a href="/carte/unu">Carte</a>' if url.endswith("/catalog/") else '<button onclick="window.open(\'/pdf/Carte%20unu.pdf\')">PDF</button>')
            return links
        output = self.root / "extras.txt"
        args = culegpdf.parser().parse_args(["extract", "--site", str(config), "--output", str(output), "--delay", "0"])
        with patch("culegpdf.read_html", html), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(culegpdf.extract(args), 0)
        self.assertEqual(output.read_text(), "https://example.org/pdf/Carte%20unu.pdf\n")


if __name__ == "__main__":
    unittest.main()
