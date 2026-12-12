"""Technical SEO audit: prep guesses hints, build matches URLs, writes the workbook and passes QA.

Run from the repo root:  python3 -m unittest discover -s tests/technical-seo-audit -v
"""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import openpyxl

SKILL = Path(__file__).resolve().parents[2] / 'plugins/mavan-seo/skills/technical-seo-audit'
SCRIPT = SKILL / 'scripts/audit.py'
SITE = 'https://example-spa.com'

URLS = [  # URL, status, indexable, title, h1, description, words, canonical, redirect
    (f'{SITE}/', '200', 'Indexable', 'Example Spa | Med Spa in Denver', 'Med Spa in Denver', 'Med spa', '900', f'{SITE}/', ''),
    (f'{SITE}/services/botox/', '200', 'Indexable', 'Botox in Denver | Example Spa', 'Botox Injections', 'Botox injections', '800', f'{SITE}/services/botox/', ''),
    (f'{SITE}/services/lip-filler/', '200', 'Indexable', 'Lip Filler | Example Spa', 'Lip Filler', 'Lip filler', '700', f'{SITE}/services/lip-filler/', ''),
    (f'{SITE}/services/hydrafacial/', '200', 'Indexable', 'Hydrafacial | Example Spa', 'Hydrafacial Facial', 'Facial', '120', f'{SITE}/services/hydrafacial/', ''),
    (f'{SITE}/services/peel/', '200', 'Indexable', 'Chemical Peel | Example Spa', 'Chemical Peel Facial', 'Peel', '150', f'{SITE}/services/peel/', ''),
    (f'{SITE}/blog/botox-aftercare/', '200', 'Indexable', 'Botox Aftercare Tips | Example Spa', 'Botox Aftercare', 'Aftercare', '1200', f'{SITE}/blog/botox-aftercare/', ''),
    (f'{SITE}/botox', '301', 'Not Indexable', '', '', '', '', '', f'{SITE}/old-botox/'),
    (f'{SITE}/old-botox/', '301', 'Not Indexable', '', '', '', '', '', f'{SITE}/services/botox/'),
    (f'{SITE}/lip-fillers-old/', '404', 'Not Indexable', '', '', '', '', '', ''),
    (f'{SITE}/copy-lip-filler/', '200', 'Not Indexable', 'Lip Filler | Example Spa', 'Lip Filler', '', '650', f'{SITE}/missing-page/', ''),
    (f'{SITE}/tag/botox/', '200', 'Indexable', 'Botox Archives', 'Botox', '', '40', f'{SITE}/tag/botox/', ''),
]


def write_csv(path, header, rows):
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


class TechnicalAuditTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        d = Path(cls.tmp)
        write_csv(d / 'urls.csv', ['URL', 'HTTP Status Code', 'Indexable Status', 'Title', 'H1', 'Meta Description',
                                   'No. Content Words', 'Canonical URL', 'Redirect URL'], URLS)
        write_csv(d / 'Internal redirected URLs.csv', ['URL'], [[f'{SITE}/botox']])
        write_csv(d / 'Broken internal URLs.csv', ['URL', 'Parent URL'],
                  [[f'{SITE}/lip-fillers-old/', f'{SITE}/blog/botox-aftercare/']])
        write_csv(d / 'URL is orphaned and was not found by the crawler.csv', ['URL'], [[f'{SITE}/services/peel/']])
        write_csv(d / 'Canonical points to a different internal URL.csv', ['URL'], [[f'{SITE}/copy-lip-filler/']])
        write_csv(d / 'URLs with duplicate page titles.csv', ['URL'], [[f'{SITE}/services/lip-filler/']])
        write_csv(d / 'outgoing anchors.csv', ['Linking URL', 'Target URL', 'Anchor Text'],
                  [[f'{SITE}/blog/botox-aftercare/', f'{SITE}/services/botox/', 'click here']])
        write_csv(d / 'gsc_crawled.csv', ['URL', 'Last crawled'],
                  [[f'{SITE}/services/lip-filler/', '2026-11-01'], [f'{SITE}/blog/page/2/', '2026-11-01']])
        cls.work = d / 'work'
        cls.prep = subprocess.run([sys.executable, str(SCRIPT), 'prep', '--site', SITE, '--urls', str(d / 'urls.csv'),
                                   '--hints', *[str(p) for p in sorted(d.glob('*.csv')) if p.name not in ('urls.csv', 'gsc_crawled.csv')],
                                   '--out', str(cls.work)], capture_output=True, text=True)
        state = json.loads((cls.work / 'hints.json').read_text())
        cls.guessed = {Path(e['file']).name: dict(e) for e in state['hints']}
        for e in state['hints']:  # what Claude does for an unknown file after asking the person
            if Path(e['file']).name == 'outgoing anchors.csv':
                e.update(hint='Has one or more outgoing followed links with non descriptive anchor text',
                         group='Internal Linking', priority='Medium')
        (cls.work / 'hints.json').write_text(json.dumps(state))
        cls.out = d / 'audit.xlsx'
        cls.build = subprocess.run([sys.executable, str(SCRIPT), 'build', '--work', str(cls.work),
                                    '--gsc', f'Crawled - currently not indexed={d / "gsc_crawled.csv"}',
                                    '--out', str(cls.out)], capture_output=True, text=True)
        cls.wb = openpyxl.load_workbook(cls.out) if cls.out.exists() else None

    def rows(self, tab):
        ws = self.wb[tab]
        return [[c.value for c in r] for r in ws.iter_rows(min_row=3) if any(c.value for c in r)]

    def test_prep_guesses_known_hints_and_flags_unknown(self):
        self.assertEqual(self.prep.returncode, 0, self.prep.stdout + self.prep.stderr)
        self.assertEqual(self.guessed['Broken internal URLs.csv']['group'], 'Broken URLs')
        self.assertEqual(self.guessed['Broken internal URLs.csv']['priority'], 'High')
        self.assertEqual(self.guessed['outgoing anchors.csv']['hint'], '')
        self.assertTrue(self.guessed['outgoing anchors.csv']['link_level'])

    def test_build_passes_qa(self):
        self.assertEqual(self.build.returncode, 0, self.build.stdout + self.build.stderr)
        self.assertNotIn('FAIL', self.build.stdout)

    def test_redirect_goes_to_final_live_destination(self):
        row = self.rows('Redirects')[0]
        self.assertEqual(row[4], f'{SITE}/services/botox/')
        self.assertIn('2 hops', row[5])

    def test_broken_url_gets_closest_match(self):
        row = self.rows('Broken URLs')[0]
        self.assertEqual(row[4], f'{SITE}/services/lip-filler/')
        self.assertEqual(row[1], f'{SITE}/blog/botox-aftercare/')  # Sitebulb's Parent URL = page with the link

    def test_orphan_gets_pages_to_link_from_never_itself_or_archives(self):
        recs = [r[1] for r in self.rows('Internal Linking') if r[0].startswith('URL is orphaned')]
        self.assertIn(f'{SITE}/services/hydrafacial/', recs)  # shares "facial"; brand words are ignored
        self.assertNotIn(f'{SITE}/services/peel/', recs)
        self.assertNotIn(f'{SITE}/tag/botox/', recs)
        self.assertNotIn(f'{SITE}/services/botox/', recs)  # shares only the brand and folder words

    def test_outgoing_anchor_row_names_the_page_to_edit(self):
        row = [r for r in self.rows('Internal Linking') if 'anchor' in r[0]][0]
        self.assertEqual(row[1], f'{SITE}/blog/botox-aftercare/')
        self.assertEqual(row[2], f'{SITE}/services/botox/')

    def test_canonical_to_missing_page_uses_live_twin(self):
        row = self.rows('Canonicals')[0]
        self.assertEqual(row[4], f'{SITE}/services/lip-filler/')

    def test_thin_content_from_url_export_with_template_flag(self):
        thin = {r[1]: r for r in self.rows('Thin Content')}
        self.assertIn(f'{SITE}/services/hydrafacial/', thin)
        self.assertNotIn(f'{SITE}/tag/botox/', thin)  # listing pages are not thin content
        self.assertIn('template', thin[f'{SITE}/services/peel/'][4])

    def test_checklist_has_priorities_and_blank_manual_rows(self):
        rows = self.rows('Checklist')
        by_issue = {r[0]: r for r in rows}
        self.assertEqual(by_issue['Broken internal URLs'][4], 'High')
        self.assertEqual(by_issue['Broken internal URLs'][3], 1)
        manual = [r for r in rows if r[1] == 'Manual']
        self.assertEqual(len(manual), 10)
        self.assertTrue(all(r[4] in (None, '') and r[6] in (None, '') for r in manual))

    def test_gsc_sorting(self):
        g = {r[0]: r[2] for r in self.rows('Indexing (Search Console)')}
        self.assertEqual(g[f'{SITE}/services/lip-filler/'], 'Real concern')
        self.assertEqual(g[f'{SITE}/blog/page/2/'], 'Not a priority')

    def test_findings_tabs_exist(self):
        for t in ('Core Web Vitals', 'Accessibility'):
            self.assertIn(t, self.wb.sheetnames)

    def test_build_stops_on_unfinished_hint_map(self):
        state = json.loads((self.work / 'hints.json').read_text())
        state['hints'][0]['priority'] = ''
        w2 = Path(self.tmp) / 'work2'
        w2.mkdir()
        (w2 / 'hints.json').write_text(json.dumps(state))
        r = subprocess.run([sys.executable, str(SCRIPT), 'build', '--work', str(w2), '--out',
                            str(Path(self.tmp) / 'x.xlsx')], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn('STOP', r.stdout)


if __name__ == '__main__':
    unittest.main()
