"""Competitor GBP: services source (roadmap, list, page table), top 3 categories per export, specialty grouping, service matching,
character limits, the SEO review sheet and the client document built from it.

Run from the repo root:  python3 -m unittest discover -s tests/competitor-gbp -v
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd
from docx import Document
from openpyxl import load_workbook

SCRIPT = Path(__file__).resolve().parents[2] / 'plugins/mavan-seo/skills/competitor-gbp/scripts/competitor_gbp.py'


def run(*args):
    return subprocess.run([sys.executable, '-I', str(SCRIPT), *args], capture_output=True, text=True)


def export(path, rows):
    out = []
    for i, (name, cats) in enumerate(rows, 1):
        r = {'Position': i, 'Business Name': name, 'Rating': '4.5', 'Reviews': '10', 'Primary Category': cats[0]}
        for j in range(4):
            r[f'Category {j + 2}'] = cats[j + 1] if j + 1 < len(cats) else ''
        out.append(r)
    Path(path).write_text(json.dumps({'data': out}))


class Base(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        d = Path(self.t.name)
        self.d = d
        rm = pd.DataFrame([['Home', 'Home', ''], ['Dermal Filler', 'Service', ''], ['Lip Filler', 'Sub-Service', 'Dermal Filler'],
                           ['Dental Implants', 'Service', ''], ['Botox', 'Brand / Device', 'Neurotoxin'], ['Acne', 'Concern', ''],
                           ['Blog 1', 'Blog', '']], columns=['Page', 'Page type', 'Parent page / links to'])
        cut = pd.DataFrame([['Kybella', 'Brand / Device', ''], ['Teeth Whitening', 'Service', '']], columns=rm.columns)
        with pd.ExcelWriter(d / 'roadmap.xlsx') as xw:
            rm.to_excel(xw, sheet_name='Roadmap', index=False)
            cut.to_excel(xw, sheet_name='Cut for the 50-page cap', index=False, startrow=1)
        ms = ['Medical spa', 'Skin care clinic', 'Day spa', 'Plastic surgeon']
        export(d / 'a.json', [(f'A{i}', ['Medical spa', 'Skin care clinic'] if i < 4 else ['Day spa', 'Medical spa']) for i in range(5)]
               + [('Glow', ['Medical spa'])])
        export(d / 'b.json', [(f'B{i}', ['Medical spa', 'Plastic surgeon'] if i < 3 else ['Skin care clinic']) for i in range(5)])
        export(d / 'c.json', [(f'C{i}', ['Dental implants provider', 'Dentist']) for i in range(4)])
        self.src = ['--source', str(d / 'roadmap.xlsx')]
        self.args = ['--gbp', f'Med spa|search a={d / "a.json"}', '--gbp', f'Med spa|search b={d / "b.json"}',
                     '--gbp', f'Dental|search c={d / "c.json"}', '--business', 'Glow']

    def tearDown(self):
        self.t.cleanup()

    def items(self, src=None):
        r = run('items', '--source', str(src) if src else self.src[1], '--out', str(self.d / 'work'))
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return pd.read_csv(self.d / 'work/items.tsv', sep='\t', dtype=str, keep_default_na=False)

    def categories(self, items=True):
        if items:
            self.items()
        r = run('categories', '--items', str(self.d / 'work/items.tsv'), *self.args, '--out', str(self.d / 'work'))
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return json.loads((self.d / 'work/categories.json').read_text())

    def fill(self, cats, desc=None):
        w = self.d / 'work'
        m = pd.read_csv(w / 'service_match.tsv', sep='\t', dtype=str, keep_default_na=False)
        m['category'] = m['page'].map(cats).fillna('')
        m.to_csv(w / 'service_match.tsv', sep='\t', index=False)
        ds = pd.read_csv(w / 'descriptions.tsv', sep='\t', dtype=str, keep_default_na=False)
        ds['description'] = ds['name'] + ' by our licensed team.'
        for k, v in (desc or {}).items():
            ds.loc[ds['name'] == k, 'description'] = v
        ds.to_csv(w / 'descriptions.tsv', sep='\t', index=False)

    def build(self):
        return run('build', *self.src, '--items', str(self.d / 'work/items.tsv'), *self.args, '--client', 'Test',
                   '--match', str(self.d / 'work/service_match.tsv'), '--descriptions', str(self.d / 'work/descriptions.tsv'),
                   '--sheet', str(self.d / 't.xlsx'))

    def client_doc(self, sheet=None):
        return run('client-doc', '--sheet', str(sheet or self.d / 't.xlsx'), '--client', 'Test', '--out', str(self.d / 'c.docx'))


class TestGbpSetup(Base):
    def test_preflight_ready_and_missing(self):
        r = run('preflight', *self.src, *self.args, '--client', 'Test', '--out', str(self.d / 'w'))
        self.assertEqual(r.returncode, 0, r.stdout)
        r = run('preflight', '--roadmap', str(self.d / 'roadmap.xlsx'), '--client', 'Test', '--out', str(self.d / 'w'))   # old flag still works
        self.assertEqual(r.returncode, 1)
        self.assertIn('no Pleper Search Export', r.stdout)

    def test_top3_per_export_excludes_client_and_groups_by_specialty(self):
        c = self.categories()
        self.assertEqual(len(c), 3)
        a = next(x for x in c if x['search'] == 'search a')
        self.assertEqual(a['n_competitors'], 5)                      # Glow is the client, not a competitor
        self.assertEqual([t['category'] for t in a['top']], ['Medical spa', 'Skin care clinic', 'Day spa'])
        self.assertTrue(all(len(x['top']) <= 3 for x in c))

    def test_build_makes_review_sheet_only(self):
        self.categories()
        self.fill({'Dermal Filler': 'Medical spa', 'Lip Filler': 'Medical spa', 'Dental Implants': 'Dental implants provider'})
        r = self.build()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertNotIn('FAIL', r.stdout)
        wb = load_workbook(self.d / 't.xlsx')
        self.assertEqual(['Categories', 'Services', 'Products', 'Checklist'], wb.sheetnames)   # no Skipped rows tab for a roadmap
        self.assertEqual(wb['Services'].max_row - 1, 4)             # includes the service from the cut tab
        self.assertEqual(wb['Products'].max_row - 1, 2)             # Botox and the cut-tab Kybella
        self.assertEqual(wb['Checklist'].max_row - 1, 11)
        self.assertFalse((self.d / 't.docx').exists())
        cats = [r for r in wb['Categories'].iter_rows(min_row=2, values_only=True) if r[2]]
        prim = [r for r in cats if r[0] == 'Primary' and r[1] == 'Med spa']
        self.assertEqual(len(prim), 1)
        self.assertEqual(prim[0][2], 'Medical spa')
        self.assertIn(('No', 'Med spa', 'Day spa'), [r[:3] for r in cats])   # top 3 with no matching service

    def test_client_doc_follows_seo_edits(self):
        self.categories()
        self.fill({'Dermal Filler': 'Medical spa', 'Lip Filler': 'Skin care clinic', 'Dental Implants': 'Dental implants provider'})
        self.assertEqual(self.build().returncode, 0)
        wb = load_workbook(self.d / 't.xlsx')
        ws = wb['Categories']
        for row in ws.iter_rows(min_row=2):
            if row[2].value == 'Skin care clinic':
                row[0].value = 'No'
        wb['Services']['A2'] = 'No'
        wb['Checklist']['D2'] = 'Done'                                # NAP already done: not asked of the client
        wb.save(self.d / 'edited.xlsx')
        r = self.client_doc(self.d / 'edited.xlsx')
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        text = '\n'.join(p.text for p in Document(self.d / 'c.docx').paragraphs)
        self.assertIn('Medical spa', text)
        self.assertNotIn('Skin care clinic', text)
        services = text.split('Services\n', 1)[1].split('Products', 1)[0]
        self.assertNotIn(wb['Services']['B2'].value, services)
        self.assertNotIn('address and phone', text)
        self.assertIn('Send links to your social media accounts.', text)
        self.assertNotIn('Accurate NAP', text)                       # SEO labels stay out of the client document
        self.assertNotIn('competitor uses', text.lower())

    def test_client_doc_needs_one_primary(self):
        self.categories()
        self.fill({'Dermal Filler': 'Medical spa', 'Lip Filler': 'Skin care clinic'})
        self.assertEqual(self.build().returncode, 0)
        wb = load_workbook(self.d / 't.xlsx')
        for row in wb['Categories'].iter_rows(min_row=2):
            if row[2].value == 'Skin care clinic':
                row[0].value = 'Primary'
        wb.save(self.d / 'bad.xlsx')
        r = self.client_doc(self.d / 'bad.xlsx')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('2 rows marked Primary', r.stderr + r.stdout)

    def test_page_table_source_is_tagged_and_skips_listed(self):
        pd.DataFrame({'Address': ['https://x.com/', 'https://x.com/botox/', 'https://x.com/botox-miami/', 'https://x.com/morpheus8/',
                                  'https://x.com/blog/'],
                      'Title 1': ['Home | X', 'Botox Miami | X', 'Botox | X', 'Morpheus8 | X', 'Blog | X'],
                      'H1-1': ['X Med Spa', 'Botox', 'Botox Miami', 'Morpheus8', 'Blog'],
                      'Word Count': [1, 2, 3, 4, 5]}).to_csv(self.d / 'crawl.csv', index=False)
        self.src = ['--source', str(self.d / 'crawl.csv')]
        it = self.items(self.d / 'crawl.csv')
        self.assertEqual(len(it), 5)
        self.assertTrue((it['type'] == '').all())                    # nothing labelled: Claude tags every row
        self.assertIn('Botox', it.loc[1, 'taxonomy_hint'])
        self.assertIn('Morpheus8', it.loc[3, 'taxonomy_hint'])
        it['type'] = ['skip', 'Service', 'Service', 'Product', 'skip']
        it['name'] = ['', 'Botox', 'Botox', 'Morpheus8', '']
        it.to_csv(self.d / 'work/items.tsv', sep='\t', index=False)
        r = run('categories', '--items', str(self.d / 'work/items.tsv'), *self.args, '--out', str(self.d / 'work'))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('listed twice', r.stderr + r.stdout)          # duplicate service names stop the run
        it.loc[2, 'type'] = 'skip'
        it.to_csv(self.d / 'work/items.tsv', sep='\t', index=False)
        self.categories(items=False)
        self.fill({'Botox': 'Medical spa'})
        r = self.build()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        wb = load_workbook(self.d / 't.xlsx')
        self.assertIn('Skipped rows', wb.sheetnames)
        self.assertEqual(wb['Skipped rows'].max_row - 1, 3)
        self.assertEqual(wb['Services'].max_row - 1, 1)
        self.assertEqual(wb['Products'].max_row - 1, 1)

    def test_list_source_prefills_name_and_type(self):
        pd.DataFrame({'Name': ['Botox', 'Lip Flip', 'Sculptra', 'Mystery'], 'Type': ['Service', 'sub-service', 'Product', '']}
                     ).to_csv(self.d / 'list.csv', index=False)
        it = self.items(self.d / 'list.csv')
        self.assertEqual(list(it['name']), ['Botox', 'Lip Flip', 'Sculptra', 'Mystery'])
        self.assertEqual(list(it['type']), ['Service', 'Sub-Service', 'Product', ''])
        r = run('categories', '--items', str(self.d / 'work/items.tsv'), *self.args, '--out', str(self.d / 'work'))
        self.assertNotEqual(r.returncode, 0)                         # the untyped row must be tagged first
        self.assertIn('Mystery', r.stderr + r.stdout)

    def test_no_products_builds(self):
        pd.DataFrame({'Name': ['Botox'], 'Type': ['Service']}).to_csv(self.d / 'list.csv', index=False)
        self.src = ['--source', str(self.d / 'list.csv')]
        self.items(self.d / 'list.csv')
        self.categories(items=False)
        self.fill({'Botox': 'Medical spa'})
        r = self.build()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(load_workbook(self.d / 't.xlsx')['Products'].max_row, 1)

    def test_source_without_usable_columns_fails_preflight(self):
        pd.DataFrame({'Foo': ['a'], 'Bar': ['b']}).to_csv(self.d / 'bad.csv', index=False)
        r = run('preflight', '--source', str(self.d / 'bad.csv'), *self.args, '--client', 'Test', '--out', str(self.d / 'w'))
        self.assertEqual(r.returncode, 1)
        self.assertIn('no column naming the services or pages', r.stdout)

    def test_unknown_category_stops(self):
        self.categories()
        self.fill({'Dermal Filler': 'Not a category'})
        r = self.build()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('not in any top 3', r.stderr + r.stdout)

    def test_character_limits_stop_the_build(self):
        self.categories()
        self.fill({'Dermal Filler': 'Medical spa'}, {'Dermal Filler': 'x' * 276, 'Botox': 'y' * 751})
        r = self.build()
        self.assertNotEqual(r.returncode, 0)
        out = r.stderr + r.stdout
        self.assertIn('276 characters', out)
        self.assertIn('751 characters', out)
        ds = pd.read_csv(self.d / 'work/descriptions.tsv', sep='\t', dtype=str, keep_default_na=False)
        ds.loc[ds['name'] == 'Kybella', 'title'] = 'K' * 46
        ds.loc[ds['name'] == 'Dermal Filler', 'description'] = 'x' * 275
        ds.loc[ds['name'] == 'Botox', 'description'] = 'y' * 750
        ds.to_csv(self.d / 'work/descriptions.tsv', sep='\t', index=False)
        r = self.build()
        self.assertIn('46 characters', r.stderr + r.stdout)

    def test_blank_description_stops(self):
        self.categories()
        self.fill({})
        ds = pd.read_csv(self.d / 'work/descriptions.tsv', sep='\t', dtype=str, keep_default_na=False)
        ds.loc[0, 'description'] = ''
        ds.to_csv(self.d / 'work/descriptions.tsv', sep='\t', index=False)
        self.assertNotEqual(self.build().returncode, 0)


if __name__ == '__main__':
    unittest.main()
