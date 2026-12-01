#!/usr/bin/env python3
"""Competitor GBP: category recommendations from competitor local-search exports, services and products from the
client's services source (a new-site content roadmap, a list of services and products, or any table of site pages),
and the GBP completion checklist, as an SEO review sheet; then a client document built from the reviewed sheet.

Commands
  preflight   check the inputs and say what is missing
  items       write items.tsv: one row per source row, with name and type prefilled where the source gives them
  categories  count categories per export, write categories.json, service_match.tsv and descriptions.tsv for Claude to fill in
  build       read the confirmed files and write the SEO review sheet (.xlsx)
  client-doc  after the SEO has edited the review sheet, write the client document (.docx) from it

Every count and ranking is done here. Nothing is fetched from the web.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

import pandas as pd

TOP_N = 3                    # categories kept from each export
MIN_COMPETITORS = 3          # fewer competitors in an export gets a warning (never blocks)
MIN_EXPORTS = 3              # fewer exports for a specialty gets a warning (never blocks)
CAT_COLS = ['Primary Category', 'Category 2', 'Category 3', 'Category 4', 'Category 5']
SERVICE_DESC_MAX = 275       # GBP service description
PRODUCT_NAME_MAX = 45        # GBP product name
PRODUCT_DESC_MAX = 750       # GBP product description
SERVICE_LEVELS = ('Service', 'Sub-Service')
PRODUCT_LEVELS = ('Product',)
SKIP = 'skip'
ITEM_TYPES = SERVICE_LEVELS + PRODUCT_LEVELS + (SKIP,)
CUT_TAB = 'Cut for the 50-page cap'
TAXONOMY = Path(__file__).resolve().parent.parent / 'references' / 'service-taxonomy.xlsx'
# Columns read from a list or page table (matched without case). Anything else in the file is ignored.
REF_COLS = {
    'name': ['name', 'service', 'product', 'page', 'page name', 'service name', 'product name'],
    'type': ['type', 'page type', 'item type'],
    'parent': ['parent', 'parent page', 'parent page / links to'],
    'url': ['address', 'url', 'page url', 'final url', 'recommended url path', 'url path'],
    'title': ['title 1', 'title', 'page title', 'title tag'],
    'h1': ['h1-1', 'h1', 'h1 1'],
}
TYPE_WORDS = {'service': 'Service', 'services': 'Service', 'sub-service': 'Sub-Service', 'sub service': 'Sub-Service',
              'subservice': 'Sub-Service', 'product': 'Product', 'products': 'Product', 'brand / device': 'Product',
              'brand/device': 'Product', 'brand': 'Product', 'device': 'Product'}

# (item, what the SEO does, what we ask the client for: blank when it is not a client ask)
CHECKLIST = [
    ('Accurate NAP', 'Business name, address and phone number are exactly the same as on the website and everywhere else.',
     'Confirm your exact business name, address and phone number as they should appear everywhere.'),
    ('Photos', 'Facility, team, exterior, interior, and results if approved.',
     'Send photos of the facility (inside and outside) and the team, and results photos you have approved for use.'),
    ('Services', 'Add the rows marked Yes on the Services tab.', ''),
    ('Products', 'Add the rows marked Yes on the Products tab.', ''),
    ('Hours of operation', '', 'Confirm your opening hours, including holiday hours.'),
    ('Website link', '', ''),
    ('Booking link', 'Only when available. This depends on the categories chosen: confirm in the GBP dashboard.',
     'Send your online booking link, if you have one.'),
    ('Menu / services link', 'Only when available. This depends on the categories chosen: confirm in the GBP dashboard.', ''),
    ('Accessibility', '', 'Tell us which accessibility features you have (for example a wheelchair-accessible entrance, parking or restroom).'),
    ('Social accounts', '', 'Send links to your social media accounts.'),
    ('Business description', '', ''),
]


def s(v):
    return '' if v is None or (isinstance(v, float) and v != v) else str(v).strip()


def norm(v):
    return re.sub(r'\s+', ' ', s(v).lower())


# ------------------------------------------------------------------ exports
def parse_spec(spec):
    """'Specialty|search words=path'. Returns (specialty, search, path) or raises ValueError."""
    if '|' not in spec:
        raise ValueError(f'"{spec}": use "Specialty|search words=file" (the specialty label is required)')
    spec_label, rest = spec.split('|', 1)
    if '=' in rest and not os.path.exists(rest):
        search, path = [x.strip() for x in rest.split('=', 1)]
    else:
        search, path = '', rest.strip()
    spec_label = spec_label.strip()
    if not spec_label:
        raise ValueError(f'"{spec}": the specialty label is empty')
    return spec_label, search or Path(path).stem, path


def read_export(path):
    if path.lower().endswith('.json'):
        with open(path, encoding='utf-8') as fh:
            raw = json.load(fh)
        df = pd.DataFrame((raw.get('data') if isinstance(raw, dict) else raw) or [])
    else:
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df.columns = [str(c).strip() for c in df.columns]
    return df


def load_exports(specs, business):
    """Returns (exports, problems). Each export: specialty, search, path, businesses [{name, categories[]}], client_found."""
    exports, problems = [], []
    for spec in specs:
        try:
            spec_label, search, path = parse_spec(spec)
        except ValueError as e:
            problems.append(str(e))
            continue
        if not os.path.exists(path):
            problems.append(f'{path}: file not found')
            continue
        try:
            df = read_export(path)
        except Exception as e:
            problems.append(f'{path}: could not be read ({e})')
            continue
        miss = [c for c in ('Business Name', 'Primary Category') if c not in df.columns]
        if miss:
            problems.append(f'{path}: columns not found: {", ".join(miss)}')
            continue
        cols = [c for c in CAT_COLS if c in df.columns]
        seen, biz = set(), []
        for _, r in df.iterrows():
            name = s(r.get('Business Name'))
            if not name or norm(name) in seen:
                continue
            seen.add(norm(name))
            cats = []
            for c in cols:
                v = s(r.get(c))
                if v and v not in cats:
                    cats.append(v)
            biz.append({'name': name, 'categories': cats})
        exports.append({'specialty': spec_label, 'search': search, 'path': path, 'businesses': biz,
                        'client_found': bool(business) and norm(business) in seen})
    return exports, problems


# ------------------------------------------------------------------ services source
def read_roadmap(xl, path):
    """Content roadmap workbook. Returns (rows, problems). Service / Sub-Service / Brand / Device rows only."""
    problems, rows = [], []
    tabs = [('Roadmap', 0, 'Roadmap')]
    if CUT_TAB in xl.sheet_names:
        tabs.append((CUT_TAB, 1, 'Cut for the 50-page cap'))     # the cut tab has an instruction row above its headers
    for tab, header, source in tabs:
        df = xl.parse(tab, header=header, dtype=str).fillna('')
        df.columns = [str(c).strip() for c in df.columns]
        miss = [c for c in ('Page', 'Page type') if c not in df.columns]
        if miss:
            problems.append(f'{tab} tab: columns not found: {", ".join(miss)}')
            continue
        for _, r in df.iterrows():
            lvl = s(r['Page type'])
            lvl = 'Product' if lvl == 'Brand / Device' else lvl
            if lvl in SERVICE_LEVELS + PRODUCT_LEVELS and s(r['Page']):
                rows.append({'name': s(r['Page']), 'type': lvl, 'source': source,
                             'parent': s(r.get('Parent page / links to', ''))})
    return rows, problems


def read_table(df, path):
    """A list of services and products, or any table of site pages. Returns (rows, problems).
    Name and type are prefilled only when the file has them; Claude fills the rest in items.tsv."""
    df.columns = [str(c).strip() for c in df.columns]
    low = {c.lower(): c for c in df.columns}
    col = {k: next((low[n] for n in names if n in low), None) for k, names in REF_COLS.items()}
    if not any(col[k] for k in ('name', 'url', 'title', 'h1')):
        return [], [f'{path}: no column naming the services or pages. Expected one of: '
                    + ', '.join(REF_COLS['name'] + REF_COLS['url'] + REF_COLS['title'] + REF_COLS['h1'])]
    rows, seen = [], set()
    for _, r in df.iterrows():
        ref = {k: s(r[c]) if c else '' for k, c in col.items()}
        if not any(ref[k] for k in ('name', 'url', 'title', 'h1')):
            continue
        key = tuple(norm(ref[k]) for k in ('name', 'url', 'title', 'h1'))
        if key in seen:
            continue
        seen.add(key)
        rows.append({'name': ref['name'], 'type': TYPE_WORDS.get(norm(ref['type']), ''), 'parent': ref['parent'],
                     'source': ref['url'] or Path(path).name, 'url': ref['url'], 'title': ref['title'], 'h1': ref['h1'],
                     'source_type': ref['type']})
    return rows, []


def read_source(path):
    """Returns (rows, kind, problems). kind is 'roadmap' or 'table'."""
    if not os.path.exists(path):
        return [], '', [f'{path}: file not found']
    try:
        if path.lower().endswith(('.xlsx', '.xlsm', '.xls')):
            xl = pd.ExcelFile(path)
            if 'Roadmap' in xl.sheet_names:
                rows, p = read_roadmap(xl, path)
                return rows, 'roadmap', p
            rows, p = read_table(xl.parse(xl.sheet_names[0], dtype=str).fillna(''), path)
            return rows, 'table', p
        sep = '\t' if path.lower().endswith('.tsv') else ','
        rows, p = read_table(pd.read_csv(path, sep=sep, dtype=str, keep_default_na=False, encoding='utf-8-sig'), path)
        return rows, 'table', p
    except Exception as e:
        return [], '', [f'{path}: could not be read ({e})']


def taxonomy_hints():
    """[(level, label, regex)] from the bundled Service Taxonomy, most specific level first. A hint only, never required."""
    if not TAXONOMY.exists():
        return []
    try:
        t = pd.read_excel(TAXONOMY, sheet_name='Taxonomy', dtype=str).fillna('')
    except Exception:
        return []
    order = {'Brand / Device': 0, 'Sub-Service': 1, 'Service': 2, 'Concern': 3}
    out = []
    for _, r in t.iterrows():
        lvl = r['Level']
        if lvl not in order:
            continue
        name = r[lvl] if lvl in r else ''
        label = f'{lvl}: {name}' + (f' ({r["Service"]})' if lvl in ('Sub-Service', 'Brand / Device') and r['Service'] else '')
        pats = [p for p in [r['Match Terms (regex)'], re.escape(name.lower()) if name else ''] if p]
        for p in pats:
            try:
                out.append((order[lvl], label, re.compile(p, re.I)))
            except re.error:
                pass
    return sorted(out, key=lambda x: x[0])


def hint_for(row, hints):
    text = ' '.join([row.get('name', ''), row.get('h1', ''), row.get('title', ''),
                     re.sub(r'[-_/]+', ' ', re.sub(r'^https?://[^/]+', '', row.get('url', '')))])
    for _, label, rx in hints:
        if rx.search(text):
            return label
    return ''


def read_items(path):
    """Reads items.tsv after Claude has filled it. Returns rows or stops with every problem listed."""
    df = pd.read_csv(path, sep='\t', dtype=str, keep_default_na=False)
    errs, rows, seen, skipped = [], [], {}, []
    for i, r in df.iterrows():
        t, name = s(r['type']), s(r['name'])
        where = name or s(r.get('url', '')) or s(r.get('h1', '')) or f'row {i + 2}'
        if t not in ITEM_TYPES:
            errs.append(f'{where}: type "{t}" must be one of {", ".join(ITEM_TYPES)}')
            continue
        if t == SKIP:
            skipped.append({k: s(r.get(k, '')) for k in ('url', 'title', 'h1', 'name', 'taxonomy_hint')})
            continue
        if not name:
            errs.append(f'{where}: tagged {t} but the name is blank')
            continue
        grp = 'Product' if t in PRODUCT_LEVELS else 'Service'
        if (grp, norm(name)) in seen:
            errs.append(f'"{name}" is listed twice as a {grp.lower()} ({seen[(grp, norm(name))]} and {where}): tag one of them skip')
            continue
        seen[(grp, norm(name))] = s(r.get('url', '')) or where
        rows.append({'page': name, 'level': t, 'parent': s(r['parent']), 'source': s(r['source'])})
    if errs:
        sys.exit('Stop, fix these rows in items.tsv:\n- ' + '\n- '.join(errs))
    return rows, skipped


# ------------------------------------------------------------------ category counting
def count_categories(exports, business):
    """Per export: competitors (everyone except the client), categories ranked by competitors using them, top N."""
    out = []
    for ex in exports:
        comps = [b for b in ex['businesses'] if not (business and norm(b['name']) == norm(business))]
        use, prim = {}, {}
        for b in comps:
            for i, c in enumerate(b['categories']):
                use[c] = use.get(c, 0) + 1
                if i == 0:
                    prim[c] = prim.get(c, 0) + 1
        ranked = sorted(use, key=lambda c: (-use[c], -prim.get(c, 0), c.lower()))
        top = []
        for i, c in enumerate(ranked[:TOP_N]):
            nxt = ranked[i + 1] if i + 1 < len(ranked) else None
            tied = nxt is not None and i == TOP_N - 1 and (use[nxt], prim.get(nxt, 0)) == (use[c], prim.get(c, 0))
            top.append({'category': c, 'competitors': use[c], 'primary': prim.get(c, 0), 'tied_with_next': tied})
        out.append({'specialty': ex['specialty'], 'search': ex['search'], 'n_competitors': len(comps), 'top': top,
                    'client_categories': next((b['categories'] for b in ex['businesses']
                                               if business and norm(b['name']) == norm(business)), None)})
    return out


def recommend(counts, matched_cats):
    """Per specialty: categories in some export's top N that a service is matched to, with a suggested primary."""
    specs = {}
    for c in counts:
        specs.setdefault(c['specialty'], []).append(c)
    result = {}
    for spec, cs in specs.items():
        info = {}
        for c in cs:
            for t in c['top']:
                d = info.setdefault(t['category'], {'exports': 0, 'primary': 0, 'competitors': 0})
                d['exports'] += 1
                d['primary'] += t['primary']
                d['competitors'] += t['competitors']
        rec = [k for k in info if norm(k) in matched_cats]
        unmatched = [k for k in info if norm(k) not in matched_cats]
        order = lambda k: (-info[k]['primary'], -info[k]['exports'], -info[k]['competitors'], k.lower())
        rec.sort(key=order)
        unmatched.sort(key=order)
        result[spec] = {'n_exports': len(cs), 'info': info, 'recommended': rec, 'no_service': unmatched,
                        'primary': rec[0] if rec and info[rec[0]]['primary'] > 0 else None}
    return result


# ------------------------------------------------------------------ commands
def cmd_preflight(a):
    fails, warns = [], []
    rows, kind = [], ''
    if not a.source:
        fails.append('the services source is missing: a content roadmap workbook, a list of services and products, '
                     'or a CSV / xlsx listing the site\'s pages')
    else:
        rows, kind, p = read_source(a.source)
        fails += p
        if not p and not rows:
            fails.append(f'{a.source}: no rows to read')
        elif not p and kind == 'roadmap' and not any(r['type'] in SERVICE_LEVELS for r in rows):
            fails.append('the roadmap has no Service or Sub-Service rows')
    if not a.gbp:
        fails.append('no Pleper Search Export files: send one per priority search, each labelled with its specialty')
        exports = []
    else:
        exports, p = load_exports(a.gbp, a.business)
        fails += p
    by = {}
    for ex in exports:
        by.setdefault(ex['specialty'], []).append(ex)
        if len(ex['businesses']) < MIN_COMPETITORS:
            warns.append(f'"{ex["search"]}" ({ex["specialty"]}) has only {len(ex["businesses"])} businesses: its top {TOP_N} will be thin')
    for spec, exs in by.items():
        if len(exs) < MIN_EXPORTS:
            warns.append(f'{spec}: {len(exs)} export(s), fewer than {MIN_EXPORTS}. The top {TOP_N} comes from fewer searches')
    if not a.client:
        fails.append('the client name is missing')
    if a.business and exports and not any(ex['client_found'] for ex in exports):
        warns.append(f'"{a.business}" is not in any export: every recommended category will show as new. Check the spelling against the export')
    if not a.business:
        warns.append('no GBP business name given: categories will not be compared with what the client already has')
    lines = ['# Preflight', '', 'NOT READY' if fails else 'READY', '']
    lines += [f'- FAIL: {f}' for f in fails] + [f'- WARN: {w}' for w in warns]
    if exports:
        lines += ['', '## Exports'] + [f'- {e["specialty"]} | {e["search"]}: {len(e["businesses"])} businesses' for e in exports]
    if rows:
        if kind == 'roadmap':
            lines += ['', f'Source: content roadmap. {sum(r["type"] in SERVICE_LEVELS for r in rows)} services / sub-services, '
                          f'{sum(r["type"] in PRODUCT_LEVELS for r in rows)} brands / devices']
        else:
            lines += ['', f'Source: list or page table, {len(rows)} rows. Name given on {sum(bool(r["name"]) for r in rows)}, '
                          f'type given on {sum(bool(r["type"]) for r in rows)}. Claude tags the rest in items.tsv']
    Path(a.out).mkdir(parents=True, exist_ok=True)
    Path(a.out, 'preflight.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n'.join(lines))
    sys.exit(1 if fails else 0)


def _load_exports(a):
    exports, p = load_exports(a.gbp, a.business)
    if p:
        sys.exit('Stop: ' + '; '.join(p))
    return exports


def cmd_items(a):
    rows, kind, p = read_source(a.source)
    if p:
        sys.exit('Stop: ' + '; '.join(p))
    hints = taxonomy_hints() if kind == 'table' else []
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cols = ['name', 'type', 'parent', 'source', 'taxonomy_hint', 'url', 'title', 'h1', 'source_type']
    recs = [{**{c: r.get(c, '') for c in cols}, 'taxonomy_hint': hint_for(r, hints) if hints else ''} for r in rows]
    pd.DataFrame(recs, columns=cols).to_csv(out / 'items.tsv', sep='\t', index=False)
    todo = sum(1 for r in recs if not r['name'] or not r['type'])
    print(f'Wrote {out / "items.tsv"}: {len(recs)} rows ({kind}). Rows still needing a name or type: {todo}.')
    if kind == 'table':
        print(f'Taxonomy hints found for {sum(bool(r["taxonomy_hint"]) for r in recs)} rows (a hint only).')


def cmd_categories(a):
    rows, _ = read_items(a.items)
    exports = _load_exports(a)
    counts = count_categories(exports, a.business)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'categories.json').write_text(json.dumps(counts, indent=2), encoding='utf-8')
    services = [r for r in rows if r['level'] in SERVICE_LEVELS]
    if not services:
        sys.exit('Stop: no row in items.tsv is tagged Service or Sub-Service')
    pd.DataFrame([{'page': r['page'], 'level': r['level'], 'parent': r['parent'], 'source': r['source'], 'category': ''}
                  for r in services]).to_csv(out / 'service_match.tsv', sep='\t', index=False)
    products = [r for r in rows if r['level'] in PRODUCT_LEVELS]
    pd.DataFrame([{'type': 'Service' if r['level'] in SERVICE_LEVELS else 'Product', 'name': r['page'], 'parent': r['parent'],
                   'source': r['source'], 'title': r['page'], 'description': ''} for r in services + products]
                 ).to_csv(out / 'descriptions.tsv', sep='\t', index=False)
    print('Top categories per export (competitors using the category / using it as primary):')
    for c in counts:
        print(f'\n{c["specialty"]} | {c["search"]} ({c["n_competitors"]} competitors)')
        for t in c['top']:
            print(f'  {t["category"]}: {t["competitors"]} / {t["primary"]}' + ('  (tied with the next category)' if t['tied_with_next'] else ''))
    cands = sorted({t['category'] for c in counts for t in c['top']}, key=str.lower)
    print('\nCandidate categories for service_match.tsv:', '; '.join(cands))
    print(f'Wrote {out / "categories.json"} and {out / "service_match.tsv"} ({len(services)} services to match) and {out / "descriptions.tsv"} ({len(services)} services, {len(products)} products to write).')


def read_match(path, counts):
    df = pd.read_csv(path, sep='\t', dtype=str, keep_default_na=False)
    cands = {norm(t['category']): t['category'] for c in counts for t in c['top']}
    bad = [(r['page'], r['category']) for _, r in df.iterrows() if r['category'].strip() and norm(r['category']) not in cands]
    if bad:
        sys.exit('Stop: category not in any top 3 (use the exact name or leave blank): ' + '; '.join(f'{p} -> {c}' for p, c in bad))
    df['category'] = df['category'].map(lambda v: cands.get(norm(v), ''))
    return df


def read_descriptions(path, rows):
    """Reads descriptions.tsv and enforces the GBP limits. Stops with every problem listed; never truncates."""
    df = pd.read_csv(path, sep='\t', dtype=str, keep_default_na=False)
    want = {(('Service' if r['level'] in SERVICE_LEVELS else 'Product'), r['page']) for r in rows if r['level'] in SERVICE_LEVELS + PRODUCT_LEVELS}
    have = set(zip(df['type'], df['name']))
    errs = []
    if want != have:
        errs.append('descriptions.tsv does not list the same services and products as items.tsv. Run categories again')
    for _, r in df.iterrows():
        title, desc, kind = r['title'].strip(), r['description'].strip(), r['type']
        if not title or not desc:
            errs.append(f'{kind} "{r["name"]}": title or description is blank')
        if kind == 'Service' and len(desc) > SERVICE_DESC_MAX:
            errs.append(f'Service "{r["name"]}": description is {len(desc)} characters (limit {SERVICE_DESC_MAX})')
        if kind == 'Product':
            if len(title) > PRODUCT_NAME_MAX:
                errs.append(f'Product "{r["name"]}": name is {len(title)} characters (limit {PRODUCT_NAME_MAX})')
            if len(desc) > PRODUCT_DESC_MAX:
                errs.append(f'Product "{r["name"]}": description is {len(desc)} characters (limit {PRODUCT_DESC_MAX})')
    if errs:
        sys.exit('Stop, rewrite these (do not just cut them off):\n- ' + '\n- '.join(errs))
    df['title'], df['description'] = df['title'].str.strip(), df['description'].str.strip()
    return df


SHEET_TABS = ('Categories', 'Services', 'Products', 'Skipped rows', 'Checklist')
PER_SEARCH = 'Top 3 per search'
USE_VALUES = ('Primary', 'Yes', 'No')


def why_line(kind, services):
    svc = ', '.join(services[:3]) + (' and more' if len(services) > 3 else '')
    if kind == 'Primary':
        return f'The main category most local competitors use, and it fits {svc}.'
    if kind == 'Recommended':
        return f'Commonly used by local competitors, and it fits {svc}.'
    return ''


def build_review_sheet(d, desc, path):
    """The SEO's review sheet: everything to confirm and implement. The client document is built from it later."""
    from openpyxl import Workbook
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook()
    head = PatternFill('solid', fgColor='1F3864')
    edit = PatternFill('solid', fgColor='FFF2CC')
    red = PatternFill('solid', bgColor='F4CCCC', fgColor='F4CCCC')

    def header(ws, row, cols, widths=None):
        for j, h in enumerate(cols, 1):
            c = ws.cell(row, j, h)
            c.font, c.fill, c.alignment = Font(bold=True, color='FFFFFF'), head, Alignment(wrap_text=True, vertical='center')
        if widths:
            for j, w in enumerate(widths, 1):
                ws.column_dimensions[get_column_letter(j)].width = w

    def body(ws, row, values, editable=()):
        for j, v in enumerate(values, 1):
            c = ws.cell(row, j, v)
            c.alignment = Alignment(wrap_text=True, vertical='top')
            if j in editable:
                c.fill = edit

    def use_list(ws, rng, values):
        dv = DataValidation(type='list', formula1='"' + ','.join(values) + '"', allow_blank=False)
        ws.add_data_validation(dv)
        dv.add(rng)

    # Categories
    ws = wb.active
    ws.title = 'Categories'
    cols = ['Use?', 'Specialty', 'Category', 'Recommendation', 'Why (shown to the client)', 'In top 3 of searches',
            'Competitor uses', 'As primary', 'Matching services', "On client's profile"]
    header(ws, 1, cols, [10, 18, 26, 22, 48, 11, 11, 10, 36, 12])
    r = 2
    has = {norm(x) for x in d['client_has']}
    for spec, rec in d['rec'].items():
        for k in rec['recommended'] + rec['no_service']:
            i = rec['info'][k]
            svcs = d['cat_services'].get(norm(k), [])
            kind = 'Primary' if k == rec['primary'] else ('Recommended' if k in rec['recommended'] else 'Not recommended: no matching service')
            use = 'Primary' if kind == 'Primary' else ('Yes' if kind == 'Recommended' else 'No')
            prof = ('Has it' if norm(k) in has else 'Missing') if d['client_known'] else ''
            body(ws, r, [use, spec, k, kind, why_line(kind, svcs), f'{i["exports"]} of {rec["n_exports"]}', i['competitors'],
                         i['primary'], '; '.join(svcs), prof], editable=(1, 5))
            r += 1
    use_list(ws, f'A2:A{max(r - 1, 2)}', USE_VALUES)
    r += 1
    ws.cell(r, 1, PER_SEARCH).font = Font(bold=True)
    r += 1
    header(ws, r, ['', 'Specialty', 'Search', 'Category', 'Competitor uses', 'As primary', 'Competitors in search', 'Tied with next'])
    for c in d['counts']:
        for t in c['top']:
            r += 1
            body(ws, r, ['', c['specialty'], c['search'], t['category'], t['competitors'], t['primary'], c['n_competitors'],
                         'Yes' if t['tied_with_next'] else ''])
    ws.freeze_panes = 'A2'

    # Services and Products
    def item_tab(title, kind, cols, widths, limits):
        w = wb.create_sheet(title)
        header(w, 1, cols, widths)
        sub = desc[desc['type'] == kind]
        for i, (_, x) in enumerate(sub.iterrows(), 2):
            if kind == 'Service':
                body(w, i, ['Yes', x['title'], x['description'], f'=LEN(C{i})', x['level'], x['parent'],
                            d['cat_of'].get(x['name']) or 'None', x['source']], editable=(1, 2, 3))
            else:
                body(w, i, ['Yes', x['title'], x['description'], f'=LEN(B{i})', f'=LEN(C{i})', x['parent'], x['source']],
                     editable=(1, 2, 3))
        n = len(sub) + 1
        if n > 1:
            use_list(w, f'A2:A{n}', ('Yes', 'No'))
            for col, lim in limits:
                w.conditional_formatting.add(f'{col}2:{col}{n}', FormulaRule(formula=[f'${col}2>{lim}'], fill=red))
        w.freeze_panes = 'B2'

    item_tab('Services', 'Service', ['Use?', 'Service', f'Description (max {SERVICE_DESC_MAX} characters)', 'Description characters',
                                     'Type', 'Parent', 'Matched category', 'Source'], [8, 28, 70, 12, 12, 20, 22, 30],
             [('D', SERVICE_DESC_MAX)])
    item_tab('Products', 'Product', ['Use?', f'Product name (max {PRODUCT_NAME_MAX} characters)', f'Description (max {PRODUCT_DESC_MAX} characters)',
                                     'Name characters', 'Description characters', 'Parent', 'Source'], [8, 30, 70, 11, 12, 20, 30],
             [('D', PRODUCT_NAME_MAX), ('E', PRODUCT_DESC_MAX)])

    # Skipped rows (lists and page tables only)
    if d['kind'] != 'roadmap':
        w = wb.create_sheet('Skipped rows')
        header(w, 1, ['URL', 'Title', 'H1', 'Name', 'Taxonomy hint'], [45, 40, 32, 20, 32])
        for i, x in enumerate(d['skipped'], 2):
            body(w, i, [x['url'], x['title'], x['h1'], x['name'], x['taxonomy_hint']])
        w.freeze_panes = 'A2'

    # Checklist
    w = wb.create_sheet('Checklist')
    header(w, 1, ['Item', 'What to do', 'Ask the client (shown to the client; blank = not asked)', 'Status', 'Notes'], [22, 50, 55, 14, 30])
    for i, (item, hint, ask) in enumerate(CHECKLIST, 2):
        body(w, i, [item, hint, ask, '', ''], editable=(3, 4, 5))
    use_list(w, f'D2:D{len(CHECKLIST) + 1}', ('To do', 'In progress', 'Done'))
    w.freeze_panes = 'A2'
    wb.save(path)


def cmd_build(a):
    rows, skipped = read_items(a.items)
    exports = _load_exports(a)
    kind = 'roadmap' if a.source and read_source(a.source)[1] == 'roadmap' else 'table'
    counts = count_categories(exports, a.business)
    match = read_match(a.match, counts)
    services = [r for r in rows if r['level'] in SERVICE_LEVELS]
    if set(match['page']) != {r['page'] for r in services}:
        sys.exit('Stop: service_match.tsv does not list the same services as items.tsv. Run categories again.')
    cat_of = dict(zip(match['page'], match['category']))
    matched = {norm(v) for v in cat_of.values() if v}
    rec = recommend(counts, matched)
    cat_services = {}
    for pg, c in cat_of.items():
        if c:
            cat_services.setdefault(norm(c), []).append(pg)
    client_has = {norm(c) for ex in counts for c in (ex['client_categories'] or [])}
    client_known = any(ex['client_categories'] is not None for ex in counts)
    level = {r['page']: r['level'] for r in rows}
    desc = read_descriptions(a.descriptions, rows)
    desc['level'] = desc['name'].map(level).fillna('')
    data = {'kind': kind, 'client_known': client_known, 'counts': counts, 'rec': rec, 'cat_services': cat_services,
            'client_has': sorted(client_has), 'cat_of': cat_of, 'skipped': skipped}
    checks = [
        ('every export has at most %d categories listed' % TOP_N, all(len(c['top']) <= TOP_N for c in counts)),
        ('every recommended category has a matched service', all(norm(k) in matched for r in rec.values() for k in r['recommended'])),
        ('no category is both recommended and flagged', all(not set(r['recommended']) & set(r['no_service']) for r in rec.values())),
        ('every service is in the sheet once', len({r['page'] for r in services}) == len(services)),
    ]
    build_review_sheet(data, desc, a.sheet)
    print(f'Wrote {a.sheet}')
    for spec, r in rec.items():
        print(f'{spec}: primary {r["primary"] or "none suggested"}; recommended {len(r["recommended"])}; no matching service {len(r["no_service"])}')
    print(f'Services without a category: {sum(1 for v in cat_of.values() if not v)} of {len(cat_of)}')
    if kind != 'roadmap':
        print(f'Skipped rows: {len(skipped)}')
    bad = False
    for n, ok in checks:
        print(('PASS ' if ok else 'FAIL ') + n)
        bad |= not ok
    sys.exit(1 if bad else 0)


# ------------------------------------------------------------------ client document
def read_review_sheet(path):
    """Reads the SEO's edited review sheet. Returns (data, problems)."""
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=False)
    probs = []
    for t in ('Categories', 'Services', 'Products', 'Checklist'):
        if t not in wb.sheetnames:
            probs.append(f'no "{t}" tab: this is not a competitor GBP review sheet')
    if probs:
        return None, probs

    def rows_of(ws, stop=None):
        heads = [s(c.value) for c in ws[1]]
        out = []
        for row in ws.iter_rows(min_row=2, values_only=True):
            if stop and s(row[0]) == stop:
                break
            rec = {h: s(v) for h, v in zip(heads, row) if h}
            if any(rec.values()):
                out.append(rec)
        return out

    def col(rec, start):
        return next((v for k, v in rec.items() if k.startswith(start)), '')

    cats = [c for c in rows_of(wb['Categories'], stop=PER_SEARCH) if c.get('Category')]
    for c in cats:
        if c.get('Use?') not in USE_VALUES:
            probs.append(f'Categories: "{c["Category"]}" has Use? "{c.get("Use?")}" (use Primary, Yes or No)')
        elif c['Use?'] != 'No' and not c.get('Why (shown to the client)'):
            probs.append(f'Categories: "{c["Category"]}" is used but its Why is blank')
    specs = []
    for c in cats:
        if c['Specialty'] not in specs:
            specs.append(c['Specialty'])
    for sp in specs:
        n = sum(1 for c in cats if c['Specialty'] == sp and c.get('Use?') == 'Primary')
        if n != 1:
            probs.append(f'Categories: {sp} has {n} rows marked Primary (mark exactly one)')
    items = {}
    for t, name_start in (('Services', 'Service'), ('Products', 'Product name')):
        lst = []
        for x in rows_of(wb[t]):
            u = x.get('Use?', '')
            if u not in ('Yes', 'No'):
                probs.append(f'{t}: "{col(x, name_start)}" has Use? "{u}" (use Yes or No)')
            elif u == 'Yes' and col(x, name_start):
                lst.append(col(x, name_start))
        items[t] = lst
    asks = [(x['Item'], col(x, 'Ask the client')) for x in rows_of(wb['Checklist'])
            if col(x, 'Ask the client') and x.get('Status') != 'Done']
    return {'cats': cats, 'specs': specs, 'services': items['Services'], 'products': items['Products'], 'asks': asks}, probs


def cmd_client_doc(a):
    d, probs = read_review_sheet(a.sheet)
    if probs:
        sys.exit('Stop, fix these in the review sheet:\n- ' + '\n- '.join(probs))
    from docx import Document
    from docx.shared import Pt, RGBColor
    doc = Document()
    st = doc.styles['Normal']
    st.font.name, st.font.size = 'Arial', Pt(11)
    for name, size in (('Title', 22), ('Heading 1', 16), ('Heading 2', 13)):
        h = doc.styles[name]
        h.font.name, h.font.size, h.font.color.rgb = 'Arial', Pt(size), RGBColor(0x1F, 0x38, 0x64)
    doc.add_heading(f'Google Business Profile plan: {a.client}', 0)
    doc.add_paragraph('This is what we will set up on your Google Business Profile, and what we need from you to finish it.')

    doc.add_heading('1. Your categories', 1)
    doc.add_paragraph('Categories tell Google what your business is and which searches to show it for. '
                      'The primary category matters most.')
    multi = len(d['specs']) > 1
    for sp in d['specs']:
        if multi:
            doc.add_heading(sp, 2)
        used = [c for c in d['cats'] if c['Specialty'] == sp and c['Use?'] in ('Primary', 'Yes')]
        for c in sorted(used, key=lambda c: c['Use?'] != 'Primary'):
            p = doc.add_paragraph(style='List Bullet')
            p.add_run(c['Category']).bold = True
            tags = (['primary'] if c['Use?'] == 'Primary' else []) + (['new'] if c.get("On client's profile") == 'Missing' else [])
            if tags:
                p.add_run(f' ({", ".join(tags)})')
            p.add_run(f': {c["Why (shown to the client)"]}')

    doc.add_heading('2. Services and products we will add', 1)
    if d['services']:
        doc.add_heading('Services', 2)
        for x in d['services']:
            doc.add_paragraph(x, style='List Bullet')
    if d['products']:
        doc.add_heading('Products', 2)
        for x in d['products']:
            doc.add_paragraph(x, style='List Bullet')
    if not d['services'] and not d['products']:
        doc.add_paragraph('None at this stage.')

    doc.add_heading('3. What we need from you', 1)
    if d['asks']:
        for _, ask in d['asks']:
            doc.add_paragraph(ask, style='List Bullet')
    else:
        doc.add_paragraph('Nothing at the moment. We have everything we need.')
    doc.save(a.out)
    print(f'Wrote {a.out}: {sum(1 for c in d["cats"] if c["Use?"] != "No")} categories, {len(d["services"])} services, '
          f'{len(d["products"])} products, {len(d["asks"])} requests')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('client-doc')
    p.add_argument('--sheet', required=True, help='the review sheet after the SEO has edited it')
    p.add_argument('--client', required=True)
    p.add_argument('--out', required=True, help='the client document (.docx)')
    for name in ('preflight', 'items', 'categories', 'build'):
        p = sub.add_parser(name)
        p.add_argument('--source', '--roadmap', dest='source', default='',
                       help='content roadmap .xlsx, a list of services and products, or a CSV / xlsx of site pages')
        p.add_argument('--gbp', action='append', default=[], help='"Specialty|search words=export.json" (repeat the option)')
        p.add_argument('--business', default='', help='the client\'s exact GBP business name as written in the exports (optional)')
        if name == 'preflight':
            p.add_argument('--client', default='')
            p.add_argument('--out', default='work')
        elif name == 'items':
            p.add_argument('--out', default='work')
        elif name == 'categories':
            p.add_argument('--items', required=True)
            p.add_argument('--out', default='work')
        else:
            p.add_argument('--client', required=True)
            p.add_argument('--items', required=True)
            p.add_argument('--match', required=True)
            p.add_argument('--descriptions', required=True)
            p.add_argument('--sheet', required=True, help='the SEO review sheet (.xlsx)')
    a = ap.parse_args()
    {'preflight': cmd_preflight, 'items': cmd_items, 'categories': cmd_categories, 'build': cmd_build,
     'client-doc': cmd_client_doc}[a.cmd](a)


if __name__ == '__main__':
    main()
