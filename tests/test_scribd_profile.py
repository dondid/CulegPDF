import contextlib
import csv
import errno
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from pypdf import PdfWriter
import culegpdf
import scribd_profile as sp

URL = 'https://www.scribd.com/user/123/Example/uploads'


def html(*links):
    return '<title>Example uploads</title><div class="profile_uploads">' + ''.join(
        f'<a href="{url}" title="{title}">{title}</a>' for url, title in links) + '</div>'


def public_html(cells='', extra=''):
    # Structură observată, cu ID-uri și titluri fictive; fără inventar personal.
    return ('<title>Uploads by Example | Scribd</title>'
            '<div class="auto__profiles_view_all" id="autogen_id_123">'
            '<div class="scribd header"><div class="header_container"><h1>Uploads by Example</h1></div></div>'
            '<div class="content"><div class="document_grid has_document_cells">'
            '<ul class="auto__shared_carousels_document_cells document_cells">' + cells + '</ul></div>'
            + extra + '</div><div class="load_more"><a href="?page=1">Load more</a></div></div>')


def public_cell(doc_id='1', title='Carte exemplu', host='ro.scribd.com'):
    return (f'<li class="document_cell object_cell"><a class="doc_link" href="https://{host}/document/{doc_id}/Slug">'
            '<div class="thumb"><img alt="Imagine"></div><div class="plan_label">Document</div>'
            f'<div class="under_title_wrapper"><div class="under_title">{title}</div>'
            '<div class="uploader_container">uploaded by Example</div></div></a></li>')


def docs():
    return [sp.Document('1', 'Prima Carte', 'https://www.scribd.com/document/1/Prima'),
            sp.Document('2', 'A doua', 'https://www.scribd.com/document/2/A-doua')]


def pdf(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    with path.open('wb') as stream:
        writer.write(stream)


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dest = self.root / 'library'
        self.dest.mkdir()
        self.state = self.root / 'state.json'

    def args(self, *extra):
        return culegpdf.parser().parse_args(['scribd-profile', '--url', URL, '--dest', str(self.dest),
            '--state', str(self.state), '--delay', '0', *extra])

    def run_profile(self, *extra):
        with contextlib.redirect_stdout(io.StringIO()):
            return sp.run(self.args(*extra))

    def test_scoped_order_and_id_dedup(self):
        source = '<a href="/document/9/outside">Outside</a>' + html(
            ('/document/2/first', 'First'), ('https://ro.scribd.com/doc/2/other', 'Other'),
            ('https://scribd.com.evil.test/document/7/no', 'Wrong'), ('/document/1/last', 'Last'))
        source = source.replace('</div>', '<aside class="recommendations"><a href="/document/8/no">No</a></aside></div>')
        result = sp.parse_profile(source, URL)
        self.assertEqual([(d.id, d.title) for d in result], [('2', 'First'), ('1', 'Last')])

    def test_observed_public_grid_and_clean_card_titles(self):
        source = '<a href="/document/9/outside">Outside</a>' + public_html(
            public_cell('2', 'Prima carte') + public_cell('2', 'Alt titlu', 'www.scribd.com')
            + public_cell('1', 'A doua carte'),
            '<section><h2>Recommendations</h2><div class="document_grid"><ul class="document_cells">'
            + public_cell('8', 'Recomandare') + '</ul></div></section>')
        source += '<footer><a href="/document/7/footer">Footer</a></footer>'
        result = sp.parse_profile(source, URL)
        self.assertEqual([(d.id, d.title) for d in result], [('2', 'Prima carte'), ('1', 'A doua carte')])
        self.assertNotIn('uploaded by', result[0].title)
        self.assertEqual(result[0].url, 'https://www.scribd.com/document/2/Slug')

    def test_observed_grid_requires_upload_heading_and_excludes_hidden_cells(self):
        source = public_html(public_cell('1', 'Vizibil') + '<div style="display: none">'
                             + public_cell('2', 'Ascuns') + '</div>')
        self.assertEqual([d.id for d in sp.parse_profile(source, URL)], ['1'])
        with self.assertRaises(sp.ProfileNotReady):
            sp.parse_profile(source.replace('Uploads by Example</h1>', 'Recommendations</h1>'), URL)

    def test_client_challenge_is_distinct_from_unknown_dom(self):
        with self.assertRaisesRegex(sp.ClientChallenge, 'Client Challenge'):
            sp.parse_profile('<title>Client Challenge</title>', URL)
        with self.assertRaises(sp.ProfileNotReady):
            sp.parse_profile('<title>Uploads by Example | Scribd</title>', URL)

    def browser_page(self):
        context = MagicMock()
        page = context.new_page.return_value
        page.goto.return_value.status = 200
        page.url = URL
        page.title.return_value = 'Uploads by Example | Scribd'
        return context, page

    def test_browser_waits_for_public_list_without_session(self):
        args = self.args('--dry-run')
        self.assertIsNone(args.session)
        self.assertEqual(args.reader, 'browser')
        context, page = self.browser_page()
        page.content.side_effect = ['<title>Uploads by Example | Scribd</title>', public_html(), public_html(public_cell())]
        with patch.object(sp, 'official_session', return_value=contextlib.nullcontext(context)):
            result = sp.fetch_profile(args)
        self.assertEqual([d.id for d in result], ['1'])
        self.assertEqual(page.wait_for_timeout.call_count, 2)
        page.locator.assert_not_called()  # Nici Load more, nici navigare în documente.
        page.goto.assert_called_once()

    def test_browser_list_timeout_is_finite(self):
        context, page = self.browser_page()
        page.content.return_value = public_html()
        with patch.object(sp, 'official_session', return_value=contextlib.nullcontext(context)), \
             patch.object(sp.time, 'monotonic', side_effect=[0, 0.5, 1.1]), \
             self.assertRaisesRegex(sp.ProfileNotReady, 'Lista nu a apărut în 1 secunde'):
            sp.fetch_profile(self.args('--dry-run', '--timeout', '1'))
        page.wait_for_timeout.assert_called_once()

    def test_browser_stops_immediately_on_client_challenge(self):
        context, page = self.browser_page()
        page.title.return_value = 'Client Challenge'
        with patch.object(sp, 'official_session', return_value=contextlib.nullcontext(context)), \
             self.assertRaises(sp.ClientChallenge):
            sp.fetch_profile(self.args('--dry-run'))
        page.wait_for_timeout.assert_not_called()
        page.content.assert_not_called()

    def test_browser_stops_on_challenge_while_waiting(self):
        context, page = self.browser_page()
        page.title.side_effect = ['Uploads by Example | Scribd', 'Uploads by Example | Scribd', 'Client Challenge']
        page.content.return_value = public_html()
        with patch.object(sp, 'official_session', return_value=contextlib.nullcontext(context)), \
             self.assertRaises(sp.ClientChallenge):
            sp.fetch_profile(self.args('--dry-run'))
        page.wait_for_timeout.assert_called_once()

    def test_browser_all_pages_loads_next_page_and_stops_on_redirect(self):
        context, page = self.browser_page()
        state = {'html': public_html(public_cell('1', 'Prima')), 'cells': 1, 'scrolls': 0}
        callbacks = {}

        def register(name, cb):
            setattr(cb, '_pw_impl_instance_', object())
            callbacks[name] = cb

        page.on.side_effect = register
        page.content.side_effect = lambda: state['html']

        load_more = MagicMock()
        load_more.count.return_value = 1
        control = load_more.first
        control.get_attribute.return_value = 'auto__shared_load_more load_more load_more_btn'
        end_marker = control.locator.return_value
        end_marker.count.return_value = 1
        end_marker.first.is_visible.return_value = False

        def on_scroll(**kwargs):
            state['scrolls'] += 1
            if state['scrolls'] == 1:
                state['html'] = public_html(public_cell('1', 'Prima') + public_cell('2', 'A doua'))
                state['cells'] = 2
            else:
                resp = MagicMock(url=URL + '?page=3', status=301)
                callbacks['response'](resp)

        control.scroll_into_view_if_needed.side_effect = on_scroll
        cells = MagicMock()
        cells.count.side_effect = lambda: state['cells']
        page.locator.side_effect = lambda selector: load_more if 'load_more' in selector else cells

        with patch.object(sp, 'official_session', return_value=contextlib.nullcontext(context)):
            result = sp.fetch_profile(self.args('--dry-run', '--all-pages'))
        self.assertEqual([d.id for d in result], ['1', '2'])
        self.assertEqual(state['scrolls'], 2)

    def test_all_pages_requires_browser_reader(self):
        with self.assertRaisesRegex(ValueError, '--all-pages'):
            sp.fetch_profile(self.args('--dry-run', '--reader', 'http', '--all-pages'))

    def test_unknown_empty_login_and_challenge_are_failures(self):
        for source in ['<title>Client Challenge</title>', '<title>Sign in</title>', html(),
                       '<main><a href="/document/1/one">One</a></main>']:
            with self.subTest(source=source), self.assertRaises(ValueError):
                sp.parse_profile(source, URL)

    def test_reject_other_profiles_and_hosts(self):
        for url in ['https://evil.com/user/1/Test/uploads', 'https://scribd.com/user/1/Test',
                    'https://scribd.com@evil.com/user/1/Test/uploads']:
            with self.assertRaises(ValueError):
                sp.parse_profile(html(('/document/1/a', 'A')), url)

    def test_recursive_manual_case_and_repeated_whitespace(self):
        path = self.dest / 'nested' / 'PRIMA   carte.PDF'
        pdf(path)
        result = sp.inventory(docs(), self.dest, {})
        self.assertEqual(result[0].status, 'existent')
        self.assertEqual(result[0].candidates, [path])
        self.assertEqual(result[1].status, 'lipsește')

    def test_underscores_case_spaces_match_without_renaming_on_disk(self):
        path = self.dest / 'Comertul_Cu_Amanuntul.pdf'
        pdf(path)
        extra = self.dest / 'Alt__Titlu   cu_spatii .PDF'
        pdf(extra)
        documents = [
            sp.Document('10', 'Comertul cu amanuntul', 'https://www.scribd.com/document/10/Comertul'),
            sp.Document('11', 'Alt titlu cu spatii', 'https://www.scribd.com/document/11/Alt'),
        ]
        result = sp.inventory(documents, self.dest, {})
        self.assertEqual(result[0].status, 'existent')
        self.assertEqual(result[0].candidates, [path])
        self.assertEqual(result[1].status, 'existent')
        self.assertEqual(result[1].candidates, [extra])
        # Transformarea este folosită doar la comparație; numele de pe disc rămân neschimbate.
        self.assertTrue(path.exists())
        self.assertTrue(extra.exists())
        self.assertFalse((self.dest / 'Comertul cu amanuntul.pdf').exists())
        # Un PDF deteriorat cu potrivire exactă unică nu este marcat „existent”.
        path.write_bytes(b'%PDF-1.7\ncorupt')
        result = sp.inventory(documents, self.dest, {})
        self.assertEqual(result[0].status, 'de verificat')
        self.assertEqual(result[0].candidates, [path])
        self.assertIn('nu se deschide', result[0].reason)

    def test_two_files_with_same_normalized_name_go_to_de_verificat(self):
        first = self.dest / 'Comertul_Cu_Amanuntul.pdf'
        second = self.dest / 'Comertul cu amanuntul.pdf'
        pdf(first)
        pdf(second)
        documents = [sp.Document('10', 'Comertul cu amanuntul', 'https://www.scribd.com/document/10/Comertul')]
        result = sp.inventory(documents, self.dest, {})
        self.assertEqual(result[0].status, 'de verificat')
        self.assertEqual(sorted(result[0].candidates), sorted([first, second]))
        self.assertIn('același nume normalizat', result[0].reason)
        # Două documente Scribd cu același nume normalizat (inclusiv _) sunt, de asemenea, ambigue.
        duplicate_docs = [
            sp.Document('10', 'Comertul cu amanuntul', 'https://www.scribd.com/document/10/Comertul'),
            sp.Document('11', 'Comertul_Cu_Amanuntul', 'https://www.scribd.com/document/11/Comertul-2'),
        ]
        second.unlink()
        result = sp.inventory(duplicate_docs, self.dest, {})
        self.assertTrue(all(d.status == 'de verificat' for d in result))
        self.assertEqual(result[0].candidates, [first])
        self.assertEqual(result[1].candidates, [first])

    def test_different_volumes_classes_and_editions_do_not_match(self):
        vol2 = self.dest / 'Manual_Economie_-_Vol._2.pdf'
        vol_ii = self.dest / 'Istorie_Vol_II.pdf'
        clasa_xi = self.dest / 'Ghid_Clasa_a_XI-a.pdf'
        editia_2 = self.dest / 'Curs_Editia_2.pdf'
        vol_1_copy = self.dest / 'Manual_Economie_-_Vol._1.pdf'
        numbered_2 = self.dest / 'Culegere (2).pdf'
        for path in (vol2, vol_ii, clasa_xi, editia_2, vol_1_copy, numbered_2):
            pdf(path)
        documents = [
            sp.Document('1', 'Manual Economie - Vol. 1', 'https://www.scribd.com/document/1/Vol-1'),
            sp.Document('2', 'Manual Economie - Vol. 3', 'https://www.scribd.com/document/2/Vol-3'),
            sp.Document('3', 'Istorie Vol I', 'https://www.scribd.com/document/3/Istorie-I'),
            sp.Document('4', 'Ghid Clasa a X-a', 'https://www.scribd.com/document/4/Clasa-X'),
            sp.Document('5', 'Curs Editia 1', 'https://www.scribd.com/document/5/Editia-1'),
            sp.Document('6', 'Manual Economie', 'https://www.scribd.com/document/6/Fara-volum'),
            sp.Document('7', 'Manual Economie - Ed. 2', 'https://www.scribd.com/document/7/Ed-2'),
            sp.Document('8', 'Culegere (1)', 'https://www.scribd.com/document/8/Nr-1'),
        ]
        result = sp.inventory(documents, self.dest, {})
        self.assertEqual(result[0].status, 'existent')
        self.assertEqual(result[0].candidates, [vol_1_copy])
        for doc in result[1:]:
            with self.subTest(title=doc.title):
                self.assertEqual(doc.status, 'lipsește')
                self.assertEqual(doc.candidates, [])

    def test_similar_names_and_missing_letters_go_to_de_verificat(self):
        missing_diacritic = self.dest / 'Manual_Produselor_i_Serviciilor.pdf'
        missing_letter = self.dest / 'Sistemul_de_Lucru_al_Frmei.pdf'
        compressed = self.dest / 'ghid-practic-de-economie_compress.pdf'
        copy_suffix = self.dest / 'Notiuni_de_Baza_-_Manual (1).pdf'
        dup_sim_1 = self.dest / 'auxiliar-de-exercitii_compress.pdf'
        dup_sim_2 = self.dest / 'auxiliar-de-exercitii_compress .pdf'
        roman_arabic = self.dest / 'Manual_Clasa_a_11-a.pdf'
        distinct_type = self.dest / 'Utilizarea_Programelor_-_Auxiliar.pdf'
        for path in (missing_diacritic, missing_letter, compressed, copy_suffix,
                     dup_sim_1, dup_sim_2, roman_arabic, distinct_type):
            pdf(path)
        documents = [
            sp.Document('1', 'Manual produselor și serviciilor', 'https://www.scribd.com/document/1/Diacritic'),
            sp.Document('2', 'Sistemul de lucru al firmei', 'https://www.scribd.com/document/2/Litera'),
            sp.Document('3', 'Ghid practic de economie', 'https://www.scribd.com/document/3/Compress'),
            sp.Document('4', 'Notiuni de baza - Manual', 'https://www.scribd.com/document/4/Copy'),
            sp.Document('5', 'Auxiliar de exercitii', 'https://www.scribd.com/document/5/Multi'),
            sp.Document('6', 'Manual Clasa a XI-a', 'https://www.scribd.com/document/6/Clasa'),
            sp.Document('7', 'Utilizarea programelor - Manual', 'https://www.scribd.com/document/7/Manual'),
        ]
        result = sp.inventory(documents, self.dest, {})
        self.assertEqual(result[0].status, 'de verificat')
        self.assertEqual(result[0].candidates, [missing_diacritic])
        self.assertEqual(result[1].status, 'de verificat')
        self.assertEqual(result[1].candidates, [missing_letter])
        self.assertEqual(result[2].status, 'de verificat')
        self.assertEqual(result[2].candidates, [compressed])
        self.assertEqual(result[3].status, 'de verificat')
        self.assertEqual(result[3].candidates, [copy_suffix])
        self.assertEqual(result[4].status, 'de verificat')
        self.assertEqual(sorted(result[4].candidates), sorted([dup_sim_1, dup_sim_2]))
        self.assertEqual(result[5].status, 'de verificat')
        self.assertEqual(result[5].candidates, [roman_arabic])
        # Cuvânt de tip diferit (Manual vs Auxiliar) nu produce potrivire falsă.
        self.assertEqual(result[6].status, 'lipsește')
        self.assertEqual(result[6].candidates, [])

    def test_multiple_candidates_corruption_and_missing_binding(self):
        pdf(self.dest / 'Prima Carte.pdf')
        pdf(self.dest / 'nested' / 'prima carte.pdf')
        (self.dest / 'A doua.pdf').write_bytes(b'%PDF-1.7\ntruncated')
        result = sp.inventory(docs(), self.dest, {})
        self.assertTrue(all(d.status == 'de verificat' for d in result))
        self.assertEqual(len(result[0].candidates), 2)
        self.assertIn('nu se deschide', result[1].reason)
        result = sp.inventory(docs(), self.dest, {'1': str(self.dest / 'missing.pdf')})
        self.assertEqual(result[0].status, 'de verificat')
        self.assertIn('inexistent', result[0].reason)

    def test_duplicate_titles_need_explicit_distinct_files(self):
        documents = docs()
        documents[1].title = 'PRIMA  Carte'
        pdf(self.dest / 'Prima Carte.pdf')
        result = sp.inventory(documents, self.dest, {})
        self.assertTrue(all(d.status == 'de verificat' for d in result))
        renamed = self.dest / 'renamed.pdf'
        pdf(renamed)
        result = sp.inventory(documents, self.dest, {'1': str(renamed)})
        self.assertEqual(result[0].status, 'existent')
        self.assertEqual(result[1].status, 'de verificat')

    def test_explicit_binding_resolves_one_of_duplicate_titles(self):
        documents = docs()
        documents[1].title = documents[0].title
        path = self.dest / 'Prima Carte.pdf'
        pdf(path)
        result = sp.inventory(documents, self.dest, {'1': str(path)})
        self.assertEqual(result[0].status, 'existent')
        self.assertEqual(result[1].status, 'de verificat')
        result = sp.inventory(documents, self.dest, {'1': str(path), '2': str(path)})
        self.assertTrue(all(d.status == 'de verificat' for d in result))

    def test_dry_run_no_writes_even_with_explicit_binding(self):
        renamed = self.dest / 'renamed.pdf'
        pdf(renamed)
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.root.rglob('*') if p.is_file()}
        with patch.object(sp, 'fetch_profile', return_value=docs()), \
             patch.object(sp, 'save_state', side_effect=AssertionError('write')), \
             patch.object(sp, 'official_session', side_effect=AssertionError('browser')), \
             patch.object(Path, 'mkdir', side_effect=AssertionError('mkdir')), \
             patch.object(Path, 'open', autospec=True, side_effect=Path.open) as opened:
            self.assertEqual(self.run_profile('--dry-run', '--associate', f'1={renamed}'), 0)
            for call in opened.call_args_list:
                mode = call.kwargs.get('mode', call.args[1] if len(call.args) > 1 else 'r')
                self.assertFalse(any(flag in mode for flag in 'wax+'))
        self.assertFalse(self.state.exists())
        self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.root.rglob('*') if p.is_file()})

    def test_dry_run_does_not_create_missing_destination(self):
        self.dest = self.root / 'absent'
        with patch.object(sp, 'fetch_profile', side_effect=lambda a: docs()), \
             patch.object(Path, 'mkdir', side_effect=AssertionError('mkdir')), \
             patch.object(sp, 'write_reports', side_effect=AssertionError('raport')):
            self.assertEqual(self.run_profile('--dry-run'), 0)
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.state.exists())

    def fake_session(self, args):
        return contextlib.nullcontext(None)

    def test_limit_skips_existing_and_resume_validates_pdf(self):
        pdf(self.dest / 'Prima Carte.pdf')
        def transfer(context, doc, target, timeout):
            self.assertEqual(doc.id, '2')
            pdf(target)
        with patch.object(sp, 'fetch_profile', side_effect=lambda a: docs()), \
             patch.object(sp, 'official_session', self.fake_session), \
             patch.object(sp, 'official_transfer', side_effect=transfer) as call:
            self.assertEqual(self.run_profile('--session', 'session.json', '--limit', '1'), 0)
            call.assert_called_once()
            self.assertEqual(self.run_profile('--session', 'session.json', '--limit', '1'), 0)
            call.assert_called_once()
        state = json.loads(self.state.read_text())
        target = Path(state['bindings']['2'])
        self.assertTrue(sp.readable_pdf(target)[0])
        target.write_bytes(b'%PDF-broken')
        result = sp.inventory(docs(), self.dest, state['bindings'])
        self.assertEqual(result[1].status, 'de verificat')

    def test_individual_failure_continues_and_persists_each_result(self):
        def transfer(context, doc, target, timeout):
            if doc.id == '1':
                raise ValueError('abonament necesar')
            self.assertEqual(json.loads(self.state.read_text())['results']['1']['reason'], 'abonament necesar')
            pdf(target)
        with patch.object(sp, 'fetch_profile', return_value=docs()), \
             patch.object(sp, 'official_session', self.fake_session), \
             patch.object(sp, 'official_transfer', side_effect=transfer) as call:
            self.assertEqual(self.run_profile('--session', 'session.json'), 1)
            self.assertEqual(call.call_count, 2)
        self.assertEqual(json.loads(self.state.read_text())['results']['2']['status'], 'descărcat')

    def test_quota_and_disk_full_stop_batch_and_keep_unattempted(self):
        for error in [sp.ServiceLimit('daily limit'), OSError(errno.ENOSPC, 'full'), RuntimeError('ENOSPC: no space left')]:
            with patch.object(sp, 'fetch_profile', side_effect=lambda a: docs()), \
                 patch.object(sp, 'official_session', self.fake_session), \
                 patch.object(sp, 'official_transfer', side_effect=error) as call:
                self.assertEqual(self.run_profile('--session', 'session.json'), 1)
                call.assert_called_once()
            self.assertEqual(json.loads(self.state.read_text())['results']['2']['status'], 'lipsește')

    def test_publish_checks_structure_and_preserves_existing_file(self):
        original = self.dest / 'Prima Carte.pdf'
        original.write_bytes(b'original')
        temporary = self.root / 'transfer.pdf'
        pdf(temporary)
        result = sp.publish(temporary, self.dest, docs()[0])
        self.assertEqual(result.name, 'Prima Carte [1].pdf')
        self.assertEqual(original.read_bytes(), b'original')
        with self.assertRaises(ValueError):
            sp.publish(temporary, self.dest, docs()[0])
        temporary.write_bytes(b'%PDF-fake')
        with self.assertRaises(ValueError):
            sp.publish(temporary, self.dest, docs()[1])

    def test_reports_keep_absent_problems_until_verified_recovery(self):
        def fail(context, doc, target, timeout):
            raise ValueError('Descărcare indisponibilă')
        with patch.object(sp, 'fetch_profile', side_effect=lambda a: docs()), \
             patch.object(sp, 'official_session', self.fake_session), \
             patch.object(sp, 'official_transfer', side_effect=fail):
            self.run_profile('--session', 'session.json')
        links = self.dest / 'linkuri_cu_probleme.txt'
        self.assertEqual(links.read_text().splitlines(), [d.url for d in docs()])
        # Alt state, același folder: CSV-ul păstrează problema absentă din profil.
        with patch.object(sp, 'fetch_profile', side_effect=lambda a: [docs()[0]]), \
             patch.object(sp, 'official_session', self.fake_session), \
             patch.object(sp, 'official_transfer', side_effect=fail):
            self.run_profile('--state', str(self.root / 'alternate.json'), '--session', 'session.json')
        self.assertEqual(len(links.read_text().splitlines()), 2)
        pdf(self.dest / 'Prima Carte.pdf')
        with patch.object(sp, 'fetch_profile', side_effect=lambda a: [docs()[0]]):
            self.run_profile('--session', 'session.json')
        self.assertEqual(links.read_text().splitlines(), [docs()[1].url])
        with (self.dest / 'raport_probleme.csv').open(newline='', encoding='utf-8') as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(rows, [{'titlu': 'A doua', 'url': docs()[1].url, 'motiv': 'Descărcare indisponibilă'}])

    def test_interrupt_saves_current_problem_and_dry_run_preserves_reports(self):
        with patch.object(sp, 'fetch_profile', side_effect=lambda a: docs()), \
             patch.object(sp, 'official_session', self.fake_session), \
             patch.object(sp, 'official_transfer', side_effect=KeyboardInterrupt), \
             self.assertRaises(KeyboardInterrupt):
            self.run_profile('--session', 'session.json')
        links = self.dest / 'linkuri_cu_probleme.txt'
        self.assertEqual(links.read_text().splitlines(), [docs()[0].url])
        csv_path = self.dest / 'raport_probleme.csv'
        self.assertIn('Transfer întrerupt', csv_path.read_text())
        before = {p: p.read_bytes() for p in (links, csv_path, self.state)}
        # Chiar dacă PDF-ul este acum recuperat, dry-run nu modifică rapoartele.
        pdf(self.dest / 'Prima Carte.pdf')
        with patch.object(sp, 'fetch_profile', side_effect=lambda a: docs()), \
             patch.object(sp, 'checkpoint', side_effect=AssertionError('scriere')):
            self.run_profile('--dry-run')
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_reports_updated_before_next_attempt_and_csv_escapes_titles(self):
        documents = docs()
        documents[0].title = 'Carte, "citat"'
        def transfer(context, doc, target, timeout):
            if doc.id == '1':
                raise ValueError('PDF invalid, trunchiat')
            self.assertEqual((self.dest / 'linkuri_cu_probleme.txt').read_text().splitlines(), [documents[0].url])
            with (self.dest / 'raport_probleme.csv').open(encoding='utf-8', newline='') as stream:
                self.assertEqual(next(csv.DictReader(stream))['titlu'], documents[0].title)
            pdf(target)
        with patch.object(sp, 'fetch_profile', return_value=documents), \
             patch.object(sp, 'official_session', self.fake_session), \
             patch.object(sp, 'official_transfer', side_effect=transfer):
            self.run_profile('--session', 'session.json')

    def test_real_missing_session_reports_authentication(self):
        with patch.object(sp, 'fetch_profile', side_effect=lambda a: docs()):
            self.assertEqual(self.run_profile(), 1)
        self.assertIn('Autentificare necesară', (self.dest / 'raport_probleme.csv').read_text())
        self.assertEqual(len((self.dest / 'linkuri_cu_probleme.txt').read_text().splitlines()), 2)

    def test_official_direct_download_waits_for_completion(self):
        context = MagicMock()
        page = context.new_page.return_value
        page.url = docs()[0].url
        page.goto.return_value.status = 200
        page.locator.return_value.inner_text.return_value = 'Document public'
        page.locator.return_value.or_.return_value.filter.return_value.count.return_value = 1
        transfer = MagicMock()
        transfer.suggested_filename = 'original.pdf'
        transfer.failure.return_value = None
        callbacks = {}

        def register(name, callback):
            # Playwright atașează _pw_impl_instance_ pe handler; o metodă built-in ar eșua.
            setattr(callback, '_pw_impl_instance_', object())
            callbacks[name] = callback

        page.on.side_effect = register
        control = page.locator.return_value.or_.return_value.filter.return_value
        control.click.side_effect = lambda **kwargs: callbacks['download'](transfer)
        temporary = self.root / 'received.pdf'
        transfer.save_as.side_effect = lambda path: pdf(Path(path))
        sp.official_transfer(context, docs()[0], temporary, 5)
        self.assertTrue(sp.readable_pdf(temporary)[0])
        transfer.save_as.assert_called_once_with(str(temporary))
        transfer.failure.assert_called_once()
        page.close.assert_called_once()

    def test_official_service_limit_closes_page(self):
        context = MagicMock()
        page = context.new_page.return_value
        page.url = docs()[0].url
        page.goto.return_value.status = 429
        with self.assertRaises(sp.ServiceLimit):
            sp.official_transfer(context, docs()[0], self.root / 'received.pdf', 5)
        page.close.assert_called_once()

    def test_official_dialog_excludes_cookie_banner_and_reports_trial_modal(self):
        context = MagicMock()
        page = context.new_page.return_value
        page.url = docs()[0].url
        page.goto.return_value.status = 200
        body = MagicMock()
        body.inner_text.return_value = 'Document public'
        control_loc = MagicMock()
        control = control_loc.or_.return_value.filter.return_value
        control.count.return_value = 1
        dialog_loc = MagicMock()
        visible_dialog = dialog_loc.filter.return_value
        visible_dialog.count.return_value = 1
        visible_dialog.first.inner_text.return_value = 'Download this document for free\nStart 30-day free trial\nCancel anytime'

        def locate(selector):
            if selector == 'body':
                return body
            if 'role="dialog"' in selector:
                self.assertIn('osano-cm-dialog', selector)
                self.assertIn('cookie', selector.casefold())
                return dialog_loc
            return control_loc

        page.locator.side_effect = locate
        with self.assertRaisesRegex(ValueError, 'abonament activ'):
            sp.official_transfer(context, docs()[0], self.root / 'received.pdf', 5)
        page.close.assert_called_once()

    def test_official_dialog_pdf_radio_downloads_pdf(self):
        context = MagicMock()
        page = context.new_page.return_value
        page.url = docs()[0].url
        page.goto.return_value.status = 200
        body = MagicMock()
        body.inner_text.return_value = 'Document public'
        control_loc = MagicMock()
        control = control_loc.or_.return_value.filter.return_value
        control.count.return_value = 1
        dialog_loc = MagicMock()
        visible_dialog = dialog_loc.filter.return_value
        visible_dialog.count.return_value = 1
        visible_dialog.first.inner_text.return_value = 'Choose format: PDF'
        radio = MagicMock()
        radio.count.return_value = 1
        confirm = MagicMock()
        confirm.filter.return_value.count.return_value = 1
        visible_dialog.first.get_by_role.side_effect = lambda role, **kwargs: radio if role == 'radio' else confirm
        transfer = MagicMock()
        transfer.suggested_filename = 'carte.pdf'
        transfer.failure.return_value = None
        transfer.save_as.side_effect = lambda path: pdf(Path(path))
        page.expect_download.return_value.__enter__.return_value.value = transfer
        page.locator.side_effect = lambda selector: body if selector == 'body' else (dialog_loc if 'role="dialog"' in selector else control_loc)
        temporary = self.root / 'received.pdf'
        sp.official_transfer(context, docs()[0], temporary, 5)
        radio.check.assert_called_once()
        confirm.filter.return_value.click.assert_called_once()
        self.assertTrue(sp.readable_pdf(temporary)[0])
        page.close.assert_called_once()

    def test_state_other_destination_fails_closed(self):
        sp.save_state(self.state, sp.load_state(self.state, self.dest))
        with self.assertRaises(ValueError):
            sp.load_state(self.state, self.root / 'other')


if __name__ == '__main__':
    unittest.main()
