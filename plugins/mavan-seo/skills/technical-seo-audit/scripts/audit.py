#!/usr/bin/env python3
"""Technical SEO audit (Mavan): Sitebulb hint exports + URL export (+ Search Console not-indexed URLs)
-> one workbook with a Checklist, one tab per issue and the SEO's findings tabs.

    python audit.py prep  --site https://example.com --urls URLS.csv --hints FILE [FILE ...] --out work
    python audit.py build --work work [--gsc "Reason=FILE" ...] --out "Client Technical SEO Audit.xlsx"

prep reads the exports, guesses which Sitebulb hint each hint file is, and writes work/hints.json for
Claude to check (and the person to confirm when a file's hint is unknown). build does every match,
count and recommendation and runs the QA checks. Nothing is fetched: the exports are the site.
"""
import argparse
import csv
import io
import json
import math
import os
import re
import sys
import zipfile
from collections import Counter, defaultdict
from urllib.parse import urlsplit

import pandas as pd
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

HERE = os.path.dirname(os.path.abspath(__file__))
HINTS_CSV = os.path.join(HERE, '..', 'references', 'hints.csv')

GROUPS = ['Redirects', 'Broken URLs', 'Internal Linking', 'Thin Content', 'Canonicals',
          'Titles H1s Meta', 'Duplicate Content', 'External Links', 'Other Sitebulb Hints']
PRIORITIES = ['High', 'Medium', 'Low']
THIN_WORDS = 300          # same threshold as client-diagnosis (C4) and service-gap-audit
MAX_HOPS = 10
LINK_FROM_SUGGESTIONS = 3

# Generic CMS listing, pagination, feed, media and search URLs (client-diagnosis archive patterns plus media).
LOW_VALUE = re.compile(
    r'/(tags?|category|categories|authors?|archives?|feed|attachment|search)(/|$)'
    r'|/page/\d+/?$|[?&](page|paged|p|s|replytocom|attachment_id)=|/\d{4}/(\d{2}/)?$'
    r'|/wp-content/uploads/|\.(jpe?g|png|gif|webp|svg|pdf|mp4|mov|zip|docx?|xlsx?)$', re.I)

STOP = set('the and for with from your our you are was were this that what why how who when where which '
           'into onto about than then them they their its it is be by on in of to at as an a or us we '
           'www com net org html htm php asp aspx index page pages home'.split())


# ---------------------------------------------------------------- reading


def read_table(path):
    """CSV (any common encoding/delimiter), xlsx, or a Search Console zip (Table.csv inside)."""
    low = path.lower()
    if low.endswith('.zip'):
        with zipfile.ZipFile(path) as z:
            name = next((n for n in z.namelist() if n.lower().endswith('table.csv')),
                        next((n for n in z.namelist() if n.lower().endswith('.csv')), None))
            if not name:
                raise SystemExit(f'STOP: {path} has no CSV inside')
            return pd.read_csv(io.BytesIO(z.read(name)), dtype=str, keep_default_na=False, encoding='utf-8-sig')
    if low.endswith(('.xlsx', '.xls')):
        return pd.read_excel(path, dtype=str, keep_default_na=False)
    for enc in ('utf-8-sig', 'utf-16', 'latin-1'):
        try:
            df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding=enc)
            if len(df.columns) == 1:  # tab- or semicolon-separated export
                for sep in ('\t', ';'):
                    if sep in df.columns[0]:
                        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding=enc, sep=sep)
                        break
            return df
        except (UnicodeDecodeError, UnicodeError, pd.errors.ParserError):
            continue
    raise SystemExit(f'STOP: could not read {path}')


def find_col(df, *names):
    lower = {c.strip().lower(): c for c in df.columns}
    for n in names:
        if n.lower() in lower:
            return lower[n.lower()]
    return None


def site_host(site):
    h = urlsplit(site if '://' in site else 'https://' + site).netloc.lower()
    return h[4:] if h.startswith('www.') else h


def norm(u):
    """Matching key: lowercase, no scheme, no www, no fragment, trailing slash on paths."""
    u = str(u or '').strip()
    if not u:
        return ''
    if '://' not in u:
        u = 'https://' + u.lstrip('/')
    p = urlsplit(u)
    host = p.netloc.lower()
    host = host[4:] if host.startswith('www.') else host
    path = p.path or '/'
    if not re.search(r'\.[a-z0-9]{2,5}$', path, re.I) and not path.endswith('/'):
        path += '/'
    return host + path.lower() + (('?' + p.query) if p.query else '')


def path_of(u):
    return urlsplit(u if '://' in str(u) else 'https://' + str(u)).path or '/'


def tokens(text):
    out = set()
    for t in re.split(r'[^a-z0-9]+', str(text or '').lower()):
        if len(t) < 2 or t in STOP or t.isdigit():
            continue
        out.add(t[:-1] if len(t) > 4 and t.endswith('s') else t)
    return out


def load_hint_map():
    with open(HINTS_CSV, newline='', encoding='utf-8') as f:
        return {r['hint']: (r['group'], r['priority']) for r in csv.DictReader(f)}


def keyword_group(title):
    """Fallback for hints not in hints.csv: the group from words in the title. Priority stays blank."""
    t = title.lower()
    if 'canonical' in t:
        return 'Canonicals'
    if 'external' in t:
        return 'External Links'
    if 'redirect' in t:
        return 'Redirects'
    if 'broken' in t or '4xx' in t or '5xx' in t or 'not found' in t:
        return 'Broken URLs'
    if 'similar content' in t or 'duplicate content' in t or 'technical duplicate' in t:
        return 'Duplicate Content'
    if any(k in t for k in ('title', '<h1>', ' h1', 'meta description')):
        return 'Titles H1s Meta'
    if any(k in t for k in ('orphan', 'anchor', 'link', 'linking')):
        return 'Internal Linking'
    if any(k in t for k in ('thin', 'low content', 'word count')):
        return 'Thin Content'
    return 'Other Sitebulb Hints'


def guess_hint(filename, known):
    stem = re.sub(r'\.(csv|xlsx|xls)$', '', os.path.basename(filename), flags=re.I)
    ft = set(re.split(r'[^a-z0-9]+', stem.lower())) - {''}
    best, score = None, 0.0
    for title in known:
        tt = set(re.split(r'[^a-z0-9]+', title.lower())) - {''}
        if not tt:
            continue
        s = len(ft & tt) / len(tt | ft)
        if s > score:
            best, score = title, s
    return (best, round(score, 2)) if score >= 0.6 else (None, round(score, 2))


# ---------------------------------------------------------------- URL export


def load_pages(path, site):
    df = read_table(path)
    c = {
        'url': find_col(df, 'URL', 'Address'),
        'status': find_col(df, 'HTTP Status Code', 'Status Code', 'Status'),
        'indexable': find_col(df, 'Indexable Status', 'Indexable', 'Indexability'),
        'title': find_col(df, 'Title', 'Title 1', 'Page Title'),
        'h1': find_col(df, 'H1', 'H1-1', 'H1 1'),
        'desc': find_col(df, 'Meta Description', 'Meta Description 1'),
        'words': find_col(df, 'No. Content Words', 'Content Word Count', 'Word Count'),
        'canonical': find_col(df, 'Canonical URL', 'Canonical', 'Canonical Link Element 1'),
        'redirect': find_col(df, 'Redirect URL', 'Redirects To', 'Redirect Destination', 'Redirect URL 1'),
    }
    missing = [k for k in ('url', 'status', 'title', 'h1', 'desc') if not c[k]]
    host = site_host(site)
    pages = {}
    for _, r in df.iterrows():
        raw = str(r[c['url']]).strip() if c['url'] else ''
        if not raw or site_host(raw) != host:
            continue
        st = pd.to_numeric(r[c['status']], errors='coerce') if c['status'] else float('nan')
        idx_raw = str(r[c['indexable']]).strip().lower() if c['indexable'] else ''
        indexable = (idx_raw in ('indexable', 'true', 'yes', '1')) if c['indexable'] else None
        pages[norm(raw)] = {
            'url': raw, 'status': int(st) if st == st else None, 'indexable': indexable,
            'title': str(r[c['title']]).strip() if c['title'] else '',
            'h1': str(r[c['h1']]).strip() if c['h1'] else '',
            'desc': str(r[c['desc']]).strip() if c['desc'] else '',
            'words': pd.to_numeric(r[c['words']], errors='coerce') if c['words'] else float('nan'),
            'canonical': str(r[c['canonical']]).strip() if c['canonical'] else '',
            'redirect': str(r[c['redirect']]).strip() if c['redirect'] else '',
        }
    return pages, c, missing


def is_live(p):
    return p is not None and p['status'] == 200 and p['indexable'] is not False


# ---------------------------------------------------------------- hint files


def link_columns(df):
    """(page-with-link column, linked URL column, anchor column) for link-level exports, else Nones."""
    # Sitebulb hint exports name the page with the link "Parent URL"; link exports call it Linking or Source URL.
    src = find_col(df, 'Parent URL', 'Linking URL', 'Source URL', 'Source', 'From URL', 'Referring URL', 'Found On')
    dst = find_col(df, 'Target URL', 'Destination URL', 'Destination', 'To URL', 'Link URL', 'Href')
    anc = find_col(df, 'Anchor Text', 'Anchor', 'Link Text', 'Alt Text')
    return src, dst, anc


def url_column(df):
    return find_col(df, 'URL', 'Address', 'Page URL', 'Url')


def read_hint_rows(entry):
    df = read_table(entry['file'])
    src, dst, anc = link_columns(df)
    ucol = url_column(df)
    if not (ucol or (src and dst)):
        raise SystemExit(f"STOP: {entry['file']} has no URL column (URL / Address) and no Linking URL + Target URL")
    used = {x for x in (src, dst, anc, ucol) if x}
    extra = [x for x in df.columns if x not in used]
    rows = []
    for _, r in df.iterrows():
        if not any(str(r[x]).strip() for x in (ucol, src, dst) if x):
            continue
        rows.append({
            'url': str(r[ucol]).strip() if ucol else '',
            'linking': str(r[src]).strip() if src else '',
            'target': str(r[dst]).strip() if dst else '',
            'anchor': str(r[anc]).strip() if anc else '',
            'details': '; '.join(f'{x}: {r[x]}' for x in extra if str(r[x]).strip())[:500],
        })
    return rows


# ---------------------------------------------------------------- matching


class Matcher:
    """Scores live, indexable, non-listing pages against a set of words. Rarer words count for more
    (so the brand name in every title does not decide anything); a shared word in the path counts most,
    then the H1, the title and the description."""

    WEIGHTS = (('path', 3.0), ('h1', 2.0), ('title', 1.0), ('desc', 0.5))

    def __init__(self, pages):
        self.cands = []
        for k, p in pages.items():
            if is_live(p) and not LOW_VALUE.search(p['url']):
                f = {'path': tokens(path_of(p['url'])), 'h1': tokens(p['h1']),
                     'title': tokens(p['title']), 'desc': tokens(p['desc'])}
                self.cands.append((k, p, f))
        df = Counter()
        for _, _, f in self.cands:
            df.update(set().union(*f.values()))
        n = max(len(self.cands), 1)
        # Words on more than half the pages (the brand name, a folder every page sits in) say nothing.
        self.idf = {t: math.log(1 + n / c) for t, c in df.items() if n < 4 or c <= n / 2}

    def rank(self, words, exclude=(), limit=1):
        out = []
        for k, p, f in self.cands:
            if k in exclude:
                continue
            s, shared = 0.0, set()
            for field, w in self.WEIGHTS:
                hit = words & f[field]
                if hit:
                    s += w * sum(self.idf.get(t, 0) for t in hit)
                    shared |= hit
            if s > 0:
                out.append((s, -len(path_of(p['url']).strip('/').split('/')), p['url'], sorted(shared)))
        out.sort(reverse=True)
        return [(u, shared) for _, _, u, shared in out[:limit]]


def page_words(p, url):
    w = tokens(path_of(url))
    if p:
        w |= tokens(p['h1']) | tokens(p['title'])
    return w


def follow(pages, url):
    """Final destination of a redirecting URL inside the crawl, and the hops taken."""
    seen, k, hops = set(), norm(url), 0
    while k in pages and pages[k]['redirect'] and hops < MAX_HOPS and k not in seen:
        seen.add(k)
        k, hops = norm(pages[k]['redirect']), hops + 1
    return k, hops


def recommend_target(pages, matcher, url, anchor=''):
    """Closest live 1:1 page for a URL that redirects or is broken. Returns (url, how)."""
    k = norm(url)
    p = pages.get(k)
    if p and p['redirect']:
        final, hops = follow(pages, url)
        if is_live(pages.get(final)) and final != k:
            return pages[final]['url'], f'Final destination of the redirect ({hops} hop{"s" if hops != 1 else ""})'
    words = tokens(path_of(url)) | tokens(anchor)
    best = matcher.rank(words, exclude={k}, limit=1)
    if best:
        u, shared = best[0]
        return u, 'Closest match on path, H1, title and description (shared words: ' + ', '.join(shared[:6]) + ')'
    return '', 'No close match: SEO to choose'


# ---------------------------------------------------------------- build


def classify_gsc(url, pages):
    if LOW_VALUE.search(url) or re.search(r'[?&](utm_|gclid|fbclid)', url, re.I):
        return 'Not a priority', 'Pagination, archive, feed, media, search or tracking URL'
    p = pages.get(norm(url))
    if p is None:
        return 'Real concern', 'Not in the crawl: check whether this page should exist and be linked'
    if p['status'] and 300 <= p['status'] < 400:
        return 'Not a priority', f"Redirects in the crawl ({p['status']})"
    if p['status'] and p['status'] >= 400:
        return 'Real concern', f"Returns {p['status']} in the crawl: see the Broken URLs tab"
    if p['indexable'] is False:
        return 'Real concern', 'Not indexable in the crawl (noindex or canonicalised): check it should be'
    return 'Real concern', 'Live and indexable in the crawl, but Google has not indexed it'


def build(args):
    W = args.work
    with open(os.path.join(W, 'hints.json'), encoding='utf-8') as f:
        state = json.load(f)
    site = state['site']
    pages, _, _ = load_pages(state['urls'], site)
    matcher = Matcher(pages)
    problems = []
    for e in state['hints']:
        if not e.get('hint') or e.get('group') not in GROUPS or e.get('priority') not in PRIORITIES:
            problems.append(f"{os.path.basename(e['file'])}: hint, group ({'/'.join(GROUPS)}) and priority (High/Medium/Low) are all required")
    if problems:
        print('STOP: hints.json is not finished:\n  ' + '\n  '.join(problems))
        sys.exit(2)

    tabs = defaultdict(list)          # group -> rows
    per_hint = {}                     # hint -> dict(group, priority, urls set, rows_in, rows_out)
    recommended = []                  # (tab, for_url, recommended_url, kind)

    def add(group, row, hint, url_for_count, rec=None, kind='target'):
        tabs[group].append(row)
        per_hint[hint]['urls'].add(norm(url_for_count))
        per_hint[hint]['rows_out'] += 1
        if rec:
            recommended.append((group, url_for_count, rec, kind))

    for e in state['hints']:
        rows = read_hint_rows(e)
        hint, group = e['hint'], e['group']
        per_hint.setdefault(hint, {'group': group, 'priority': e['priority'], 'urls': set(),
                                   'rows_in': 0, 'rows_out': 0, 'file': os.path.basename(e['file'])})
        per_hint[hint]['rows_in'] += len(rows)
        for r in rows:
            page = r['linking'] or r['url']           # the page someone edits
            linked = r['target'] or (r['url'] if r['linking'] else '')
            subject = linked or r['url']              # the URL the hint is about
            if group == 'Redirects':
                rec, how = recommend_target(pages, matcher, subject, r['anchor'])
                sp = pages.get(norm(subject))
                now = sp['redirect'] if sp else ''
                step = ('Update the link on the page to the recommended URL' if r['linking'] else
                        'Point every link and redirect at the recommended URL')
                add(group, [hint, r['linking'], subject, now, rec, how, step, r['details'], ''], hint,
                    subject, rec)
            elif group == 'Broken URLs':
                p = pages.get(norm(subject))
                rec, how = recommend_target(pages, matcher, subject, r['anchor'])
                status = (p['status'] if p and p['status'] else '')
                step = ('Server error: Dev to check the page. If it is gone, 301 it to the recommended URL'
                        if status and int(status) >= 500 else
                        '301 redirect to the recommended URL and update links to it')
                add(group, [hint, r['linking'], subject, status, rec, how, step, r['details'], ''], hint,
                    subject, rec)
            elif group == 'Internal Linking':
                incoming = any(w in hint.lower() for w in
                               ('orphan', 'isolated', 'only one', 'no incoming', 'only receives'))
                if incoming:
                    p = pages.get(norm(subject))
                    sugg = matcher.rank(page_words(p, subject), exclude={norm(subject), norm(r['linking'])},
                                        limit=LINK_FROM_SUGGESTIONS)
                    if not sugg:
                        add(group, [hint, '', subject, 'No page shares words with this page: SEO to choose',
                                    'Add a link to this page from a related page', r['details'], ''], hint, subject)
                    for u, shared in sugg:
                        add(group, [hint, u, subject, 'Shared words: ' + ', '.join(shared[:6]),
                                    'Add a link to the linked page from this page', r['details'], ''],
                            hint, subject, u, kind='link-from')
                else:
                    step = ('Rewrite the anchor text so it describes the linked page' if 'anchor' in hint.lower()
                            else 'Fix the link Sitebulb flags on this page')
                    add(group, [hint, page, linked, f"Current anchor: {r['anchor']}" if r['anchor'] else '',
                                step, r['details'], ''], hint, page)
            elif group == 'Canonicals':
                rec, how, current, cstat = canonical_fix(pages, matcher, subject)
                add(group, [hint, subject, current, cstat, rec, how, r['details'], ''], hint, subject, rec,
                    kind='canonical')
            elif group == 'Titles H1s Meta':
                p = pages.get(norm(subject)) or {'title': '', 'h1': '', 'desc': ''}
                add(group, [hint, subject, p['title'], p['h1'], p['desc'], shares_text(pages, subject, hint),
                            r['details'], '', '', ''], hint, subject)
            elif group == 'Duplicate Content':
                p = pages.get(norm(subject)) or {'title': ''}
                add(group, [hint, subject, p['title'], r['details'], ''], hint, subject)
            elif group == 'External Links':
                ext = r['target'] or r['url']
                add(group, [hint, r['linking'], ext, r['anchor'], r['details'], ''], hint, ext)
            elif group == 'Thin Content':
                p = pages.get(norm(subject))
                words = '' if not p or p['words'] != p['words'] else int(p['words'])
                add(group, [hint, subject, words, p['title'] if p else '', '', r['details'], ''], hint, subject)
            else:
                add(group, [hint, subject, r['linking'], r['details'], ''], hint, subject)

    # Thin content from the URL export (live, indexable, not a listing page, under THIN_WORDS words).
    thin_hint = f'Under {THIN_WORDS} content words (URL export)'
    thin = [p for p in pages.values() if is_live(p) and not LOW_VALUE.search(p['url'])
            and p['words'] == p['words'] and p['words'] < THIN_WORDS and path_of(p['url']) != '/']
    already = {norm(r[1]) for r in tabs['Thin Content']}
    thin = [p for p in thin if norm(p['url']) not in already]
    if thin:
        per_hint[thin_hint] = {'group': 'Thin Content', 'priority': 'Medium', 'urls': set(), 'rows_in': len(thin),
                               'rows_out': 0, 'file': 'URL export'}
        for p in sorted(thin, key=lambda p: p['url']):
            add('Thin Content', [thin_hint, p['url'], int(p['words']), p['title'], '', '', ''], thin_hint, p['url'])
    # Template flag: thin pages that share a folder.
    folder = lambda u: path_of(u).rstrip('/').rsplit('/', 1)[0] + '/'
    counts = Counter(folder(r[1]) for r in tabs['Thin Content'])
    for r in tabs['Thin Content']:
        n = counts[folder(r[1])]
        if n >= 2 and folder(r[1]) != '/':
            r[4] = (f'Possible template issue: {n} thin pages under {folder(r[1])}. Check these during the '
                    'template-level and broken embed checks')

    gsc_rows = []
    for spec in args.gsc or []:
        if '=' not in spec:
            print(f'STOP: --gsc needs "Reason=FILE", got {spec}')
            sys.exit(2)
        reason, path = spec.split('=', 1)
        df = read_table(path)
        ucol = url_column(df)
        if not ucol:
            print(f'STOP: {path} has no URL column')
            sys.exit(2)
        for u in df[ucol]:
            u = str(u).strip()
            if u:
                concern, why = classify_gsc(u, pages)
                gsc_rows.append([u, reason.strip(), concern, why, ''])
    gsc_rows.sort(key=lambda r: (r[2] != 'Real concern', r[1], r[0]))

    qa = run_qa(per_hint, recommended, pages, tabs)
    write_workbook(args.out, per_hint, tabs, gsc_rows, site)
    with open(os.path.join(W, 'qa.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(qa) + '\n')
    print('\n'.join(qa))
    for g in GROUPS:
        if tabs[g]:
            print(f'{g}: {len(tabs[g])} rows')
    if gsc_rows:
        c = Counter(r[2] for r in gsc_rows)
        print(f"Indexing (Search Console): {len(gsc_rows)} URLs, {c['Real concern']} real concern")
    print(f'Wrote {args.out}')
    if any(line.startswith('FAIL') for line in qa):
        sys.exit(1)


def canonical_fix(pages, matcher, url):
    k = norm(url)
    p = pages.get(k)
    if not p:
        return '', 'Page not in the URL export: SEO to check', '', ''
    cur = p['canonical']
    if not cur:
        if p['status'] == 200:
            return p['url'], 'No canonical: use the page itself', '', ''
        return '', 'No canonical and the page is not live: SEO to check', '', ''
    ck = norm(cur)
    cp = pages.get(ck)
    cstat = ('Not in the crawl' if cp is None else
             f"{cp['status']}" + (' (not indexable)' if cp['indexable'] is False else ''))
    if ck == k:
        return p['url'], 'Already self-referencing', cur, cstat
    if cp and cp['redirect']:
        final, hops = follow(pages, cur)
        if is_live(pages.get(final)):
            return pages[final]['url'], 'The canonical redirects: use its final destination', cur, cstat
    if is_live(cp):
        return cp['url'], 'Canonical is a live indexable page: check it is the right page', cur, cstat
    twin = [q for kk, q in pages.items() if kk != k and is_live(q) and (
        (p['title'] and q['title'] == p['title']) or (p['h1'] and q['h1'] == p['h1']))]
    if twin:
        return twin[0]['url'], 'Another live page has the same title or H1', cur, cstat
    if p['status'] == 200:
        return p['url'], 'The canonical is broken or not indexable and no other page duplicates this one: use the page itself', cur, cstat
    return '', 'The canonical is broken and this page is not live: SEO to check', cur, cstat


def shares_text(pages, url, hint):
    p = pages.get(norm(url))
    if not p:
        return ''
    h = hint.lower()
    field = 'h1' if 'h1' in h else 'desc' if 'meta description' in h and 'title' not in h else 'title'
    val = p[field]
    if not val or 'duplicate' not in h:
        return ''
    others = [q['url'] for kk, q in pages.items() if kk != norm(url) and q[field] == val and q['status'] == 200]
    return ', '.join(others[:5]) + (f' (+{len(others) - 5} more)' if len(others) > 5 else '')


# ---------------------------------------------------------------- QA


def run_qa(per_hint, recommended, pages, tabs):
    out = []

    def check(ok, text):
        out.append(('PASS ' if ok else 'FAIL ') + text)

    lost = [h for h, v in per_hint.items() if v['rows_in'] > v['rows_out'] and 'URL export' not in v['file']]
    check(not lost, 'every row of every hint export is on a tab' + (f' (missing rows: {", ".join(lost)})' if lost else ''))
    def ok(r, kind):
        p = pages.get(norm(r))
        # A page's own URL as its canonical only needs to be live: Sitebulb counts canonicalised pages as not indexable.
        return (p is not None and p['status'] == 200) if kind == 'canonical' else is_live(p)
    bad = [(t, f, r) for t, f, r, kind in recommended if r and not ok(r, kind)]
    check(not bad, 'every recommended URL is a live (200) page in the URL export, indexable unless it is a page\'s own canonical'
          + (f' ({len(bad)} not, e.g. {bad[0][2]})' if bad else ''))
    selfrec = [(t, f) for t, f, r, kind in recommended if r and kind != 'canonical' and norm(r) == norm(f)]
    check(not selfrec, 'no redirect target or page to link from is the URL itself'
          + (f' ({len(selfrec)}, e.g. {selfrec[0][1]})' if selfrec else ''))
    problem_urls = {norm(r[2]) for r in tabs['Redirects']} | {norm(r[2]) for r in tabs['Broken URLs']}
    contra = [r for t, f, r, kind in recommended if r and norm(r) in problem_urls]
    check(not contra, 'no recommended URL is itself listed as redirecting or broken'
          + (f' ({len(contra)}, e.g. {contra[0]})' if contra else ''))
    return out


# ---------------------------------------------------------------- workbook

FONT = 'Arial'
HDR = PatternFill('solid', start_color='1F3864')
YELLOW = PatternFill('solid', start_color='FFF2CC')
BANNER = PatternFill('solid', start_color='FFF9C4')
PRIO_FILL = {'High': 'F4CCCC', 'Medium': 'FCE5CD', 'Low': 'CFE2F3'}

TAB_SPECS = {
    'Redirects': ('HOW TO USE: confirm or change each recommended URL, then send the confirmed fixes to Dev.',
                  [('Sitebulb hint', 'The Sitebulb hint this row came from.', 34),
                   ('Page with the link', 'The page whose link needs updating (when the export gives it).', 40),
                   ('Redirecting URL', 'The URL that redirects.', 45),
                   ('Redirects to now', 'Where the URL redirects in the crawl.', 40),
                   ('Recommended URL', "Claude's recommendation: the final live destination, or the closest live page.", 45),
                   ('How it was chosen', 'Why Claude recommended this URL.', 40),
                   ('Recommended next step', 'What to do with this row.', 40),
                   ('Sitebulb details', 'Other columns from the Sitebulb export.', 30),
                   ('SEO confirmed URL', 'Type the URL to use, or leave the recommendation by typing "Yes".', 40)], {8}),
    'Broken URLs': ('HOW TO USE: confirm or change each recommended redirect target, then send the confirmed redirects to Dev.',
                    [('Sitebulb hint', 'The Sitebulb hint this row came from.', 34),
                     ('Page with the link', 'The page linking to the broken URL (when the export gives it).', 40),
                     ('Broken URL', 'The URL that returns 4XX or 5XX.', 45),
                     ('Status', 'Status code in the crawl.', 10),
                     ('Recommended URL', "Claude's recommended redirect target: the closest live page.", 45),
                     ('How it was chosen', 'Why Claude recommended this URL.', 40),
                     ('Recommended next step', 'What to do with this row.', 40),
                     ('Sitebulb details', 'Other columns from the Sitebulb export.', 30),
                     ('SEO confirmed URL', 'Type the redirect target to use, or "Yes" to keep the recommendation.', 40)], {8}),
    'Internal Linking': ('HOW TO USE: for each row, confirm the page to link from and fill in the anchor text and where on the page the link goes.',
                         [('Sitebulb hint', 'The Sitebulb hint this row came from.', 34),
                          ('Page to edit', "The page where the link goes or is fixed. For pages that need links, Claude's recommended page to link from.", 45),
                          ('Linked page', 'The page the link points to (for pages that need links, the page that needs them).', 45),
                          ('Why', 'Shared words or the current anchor text.', 35),
                          ('Recommended next step', 'What to do with this row.', 40),
                          ('Sitebulb details', 'Other columns from the Sitebulb export.', 30),
                          ('SEO: anchor text + placement', 'The anchor text to use and where on the page the link goes.', 45)], {6}),
    'Thin Content': ('HOW TO USE: decide what each thin page needs. Pages flagged as a possible template issue are checked during the template-level and broken embed checks.',
                     [('Source', 'The Sitebulb hint, or the URL export (under 300 content words).', 30),
                      ('URL', 'The thin page.', 50),
                      ('Content words', 'Content words in the crawl.', 12),
                      ('Title', 'Page title in the crawl.', 40),
                      ('Template flag', 'Set when 2 or more thin pages share a folder.', 50),
                      ('Sitebulb details', 'Other columns from the Sitebulb export.', 30),
                      ('SEO next step', 'What this page needs (add content, merge, noindex, fix the template...).', 40)], {6}),
    'Canonicals': ('HOW TO USE: confirm or change each recommended canonical, then send the confirmed changes to Dev.',
                   [('Sitebulb hint', 'The Sitebulb hint this row came from.', 34),
                    ('URL', 'The page with the canonical issue.', 45),
                    ('Current canonical', 'The canonical URL in the crawl.', 45),
                    ('Current canonical status', 'The status of the current canonical in the crawl.', 18),
                    ('Recommended canonical', "Claude's recommended canonical from the URL export.", 45),
                    ('How it was chosen', 'Why Claude recommended this canonical.', 45),
                    ('Sitebulb details', 'Other columns from the Sitebulb export.', 30),
                    ('SEO confirmed canonical', 'Type the canonical to use, or "Yes" to keep the recommendation.', 40)], {7}),
    'Titles H1s Meta': ('HOW TO USE: fill in the missing tags and replace the duplicates in the yellow columns.',
                        [('Sitebulb hint', 'The Sitebulb hint this row came from.', 34),
                         ('URL', 'The page.', 45),
                         ('Current title', 'Title in the crawl.', 40),
                         ('Current H1', 'H1 in the crawl.', 35),
                         ('Current meta description', 'Meta description in the crawl.', 45),
                         ('Same text as', 'Other live pages with the same text (duplicate hints only).', 40),
                         ('Sitebulb details', 'Other columns from the Sitebulb export.', 30),
                         ('SEO: new title', 'The new title, if it needs one.', 40),
                         ('SEO: new H1', 'The new H1, if it needs one.', 35),
                         ('SEO: new meta description', 'The new meta description, if it needs one.', 45)], {7, 8, 9}),
    'Duplicate Content': ('HOW TO USE: decide the next step for each page.',
                          [('Sitebulb hint', 'The Sitebulb hint this row came from.', 34),
                           ('URL', 'The page.', 50),
                           ('Title', 'Title in the crawl.', 40),
                           ('Sitebulb details', 'Other columns from the Sitebulb export (for example the duplicate URL).', 45),
                           ('SEO next step', 'What to do (merge, redirect, canonicalise, rewrite, keep...).', 40)], {4}),
    'External Links': ('HOW TO USE: replace or remove each broken or redirecting external link.',
                       [('Sitebulb hint', 'The Sitebulb hint this row came from.', 34),
                        ('Page with the link', 'The page with the external link (when the export gives it).', 45),
                        ('External URL', 'The external URL.', 50),
                        ('Anchor text', 'The link text (when the export gives it).', 30),
                        ('Sitebulb details', 'Other columns from the Sitebulb export.', 30),
                        ('SEO action', 'Replace (with the new URL) or remove.', 40)], {5}),
    'Other Sitebulb Hints': ('HOW TO USE: fix each issue Sitebulb flags (see the hint in Sitebulb for details).',
                             [('Sitebulb hint', 'The Sitebulb hint this row came from.', 40),
                              ('URL', 'The URL Sitebulb flags.', 50),
                              ('Page with the link', 'The page with the link (link hints only).', 40),
                              ('Sitebulb details', 'Other columns from the Sitebulb export.', 40),
                              ('SEO next step', 'What to do.', 40)], {4}),
}

MANUAL = [
    ('Security issues and manual actions', 'Search Console > Security & Manual Actions'),
    ('Indexing issues', 'Search Console > Indexing > Pages (see the Indexing (Search Console) tab)'),
    ('Core Web Vitals', 'Search Console > Experience > Core Web Vitals, and PageSpeed Insights. Add findings to the Core Web Vitals tab'),
    ('Accessibility', 'PageSpeed Insights. Add findings to the Accessibility tab'),
    ('Sitemap submission', 'Search Console > Indexing > Sitemaps'),
    ('robots.txt', 'domain/robots.txt'),
    ('Forms', 'Submit every form with a TEST entry: confirmation, thank-you page noindex, GA4 key event'),
    ('llms.txt', 'domain/llms.txt, and https://www.rankability.com/tools/llms-txt-generator/'),
    ('Broken or unplayable embeds', 'The live site'),
    ('Template-level technical issues', 'The live site'),
]


def style_header(ws, row, headers):
    for i, (name, note, width) in enumerate(headers, 1):
        c = ws.cell(row, i, name)
        c.font, c.fill = Font(name=FONT, bold=True, color='FFFFFF', size=10), HDR
        c.alignment = Alignment(wrap_text=True, vertical='top')
        c.comment = Comment(note, 'Mavan')
        ws.column_dimensions[c.column_letter].width = width


def banner(ws, text, ncols):
    ws.cell(1, 1, text).font = Font(name=FONT, bold=True, size=10)
    ws.cell(1, 1).fill = BANNER
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(ncols, 1))


def body_row(ws, r, values, yellow=()):
    for i, v in enumerate(values, 1):
        c = ws.cell(r, i, v)
        c.font = Font(name=FONT, size=10)
        c.alignment = Alignment(wrap_text=True, vertical='top')
        if i - 1 in yellow:
            c.fill = YELLOW


def dropdown(ws, col_letter, first, last, options):
    dv = DataValidation(type='list', formula1='"' + ','.join(options) + '"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f'{col_letter}{first}:{col_letter}{max(last, first)}')


def write_workbook(out, per_hint, tabs, gsc_rows, site):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Checklist'
    headers = [('Issue', 'The Sitebulb hint or manual check.', 50),
               ('Source', 'Sitebulb, or Manual (the SEO checks it).', 10),
               ('Tab', 'The tab with the URLs and recommended next steps.', 22),
               ('Pages affected', 'Distinct URLs on the tab for this issue.', 10),
               ('Priority (Claude)', 'High: indexability and crawlability. Medium: ranking. Low: structural issues that do not affect rankings.', 12),
               ('Priority (SEO confirms)', 'Confirm or change the priority.', 14),
               ('Issue found?', 'Sitebulb rows are Yes. Manual rows: the SEO decides.', 10),
               ('Update status', 'Where the fix is.', 14),
               ('Where to check', 'Where the SEO checks a manual issue.', 50),
               ('Notes', 'Anything the SEO wants to record.', 40)]
    banner(ws, f'HOW TO USE: {site}. Confirm each priority, fill in the manual checks, and update the status as fixes go live.', len(headers))
    style_header(ws, 2, headers)
    r = 3
    order = {g: i for i, g in enumerate(GROUPS)}
    prank = {p: i for i, p in enumerate(PRIORITIES)}
    for hint, v in sorted(per_hint.items(), key=lambda kv: (prank[kv[1]['priority']], order[kv[1]['group']], kv[0])):
        body_row(ws, r, [hint, 'Sitebulb', v['group'], len(v['urls']), v['priority'], '', 'Yes', 'Not started', '', ''],
                 yellow=(5, 7, 9))
        ws.cell(r, 5).fill = PatternFill('solid', start_color=PRIO_FILL[v['priority']])
        r += 1
    for name, where in MANUAL:
        tab = 'Indexing (Search Console)' if name == 'Indexing issues' and gsc_rows else (
            'Core Web Vitals' if name == 'Core Web Vitals' else 'Accessibility' if name == 'Accessibility' else '')
        pages = sum(1 for g in gsc_rows if g[2] == 'Real concern') if name == 'Indexing issues' and gsc_rows else ''
        body_row(ws, r, [name, 'Manual', tab, pages, '', '', '', 'Not started', where, ''], yellow=(5, 6, 7, 9))
        r += 1
    dropdown(ws, 'F', 3, r - 1, PRIORITIES)
    dropdown(ws, 'G', 3, r - 1, ['Yes', 'No'])
    dropdown(ws, 'H', 3, r - 1, ['Not started', 'In progress', 'Done', "Won't fix"])
    ws.freeze_panes = 'B3'

    for g in GROUPS:
        if not tabs[g]:
            continue
        text, headers, yellow = TAB_SPECS[g]
        t = wb.create_sheet(g[:31])
        banner(t, text, len(headers))
        style_header(t, 2, headers)
        for i, row in enumerate(tabs[g], 3):
            body_row(t, i, row, yellow)
        t.freeze_panes = 'A3'
        t.auto_filter.ref = f'A2:{t.cell(2, len(headers)).column_letter}{max(len(tabs[g]) + 2, 3)}'

    if gsc_rows:
        headers = [('URL', 'A URL Search Console lists as not indexed.', 55),
                   ('Search Console reason', 'The "Why pages aren\'t indexed" reason.', 35),
                   ('Concern', 'Real concern: a page that should be indexed. Not a priority: pagination, archives, media, search, tracking URLs and redirects.', 14),
                   ('Why', 'What the crawl says about this URL.', 55),
                   ('SEO next step', 'What to do about it.', 40)]
        t = wb.create_sheet('Indexing (Search Console)')
        banner(t, 'HOW TO USE: start with the Real concern rows and decide what each needs.', len(headers))
        style_header(t, 2, headers)
        for i, row in enumerate(gsc_rows, 3):
            body_row(t, i, row, {4})
        t.freeze_panes = 'A3'
        t.auto_filter.ref = f'A2:E{len(gsc_rows) + 2}'

    for name, text, headers in [
        ('Core Web Vitals', 'HOW TO USE: add what Search Console and PageSpeed Insights show, one row per page or template.',
         [('Page or template', 'The page tested, or the URL group in Search Console.', 45),
          ('Source', 'Search Console or PageSpeed Insights.', 18), ('Device', 'Mobile or desktop.', 10),
          ('LCP', 'Largest Contentful Paint.', 10), ('INP', 'Interaction to Next Paint.', 10),
          ('CLS', 'Cumulative Layout Shift.', 10), ('Assessment', 'Passed, Failed or Needs improvement.', 14),
          ('Notes / fix', 'What is causing it and what to do.', 50)]),
        ('Accessibility', 'HOW TO USE: add the PageSpeed Insights accessibility findings, one row per page and issue.',
         [('Page', 'The page tested.', 45), ('Accessibility score', 'The PageSpeed Insights score.', 14),
          ('Issue', 'The issue PageSpeed Insights lists.', 50), ('Notes / fix', 'What to do.', 50)])]:
        t = wb.create_sheet(name)
        banner(t, text, len(headers))
        style_header(t, 2, headers)
        for i in range(3, 13):
            body_row(t, i, [''] * len(headers), set(range(len(headers))))
        t.freeze_panes = 'A3'
    wb.save(out)


# ---------------------------------------------------------------- prep


def prep(args):
    os.makedirs(args.out, exist_ok=True)
    pages, cols, missing = load_pages(args.urls, args.site)
    known = load_hint_map()
    status = 'READY'
    lines = []
    if missing:
        status = 'STOP'
        lines.append('STOP URL export is missing columns: ' + ', '.join(missing)
                     + ' (Sitebulb: URL Explorer > Internal > HTML, all status codes)')
    if not pages:
        status = 'STOP'
        lines.append(f'STOP URL export has no URLs on {site_host(args.site)}')
    for k, label in (('canonical', 'Canonical URL (canonical recommendations)'),
                     ('redirect', 'Redirect URL (final redirect destinations)'),
                     ('words', 'No. Content Words (thin content from the URL export)'),
                     ('indexable', 'Indexable Status (only indexable pages are recommended)')):
        if not cols[k]:
            lines.append(f'WARN URL export has no {label} column; that part is skipped or less precise')
            status = 'WARN' if status == 'READY' else status
    st = Counter(p['status'] for p in pages.values())
    if pages and set(st) <= {200}:
        lines.append('WARN URL export has only 200 URLs: export every status code so redirects and broken URLs can be matched')
        status = 'WARN' if status == 'READY' else status
    entries = []
    for f in args.hints:
        df = read_table(f)
        src, dst, _ = link_columns(df)
        ucol = url_column(df)
        title, score = guess_hint(f, known)
        group, prio = known.get(title, (keyword_group(title) if title else '', '')) if title else ('', '')
        if not (ucol or (src and dst)):
            status = 'STOP'
            lines.append(f'STOP {os.path.basename(f)} has no URL column (URL / Address) and no Linking URL + Target URL')
        entries.append({'file': os.path.abspath(f), 'rows': len(df), 'columns': list(df.columns),
                        'hint': title or '', 'match_score': score, 'group': group, 'priority': prio,
                        'link_level': bool(src and (dst or ucol))})
    state = {'site': args.site, 'urls': os.path.abspath(args.urls), 'hints': entries}
    with open(os.path.join(args.out, 'hints.json'), 'w', encoding='utf-8') as fh:
        json.dump(state, fh, indent=2)
    print(f'{status}')
    print(f"URL export: {len(pages)} URLs on {site_host(args.site)}; status codes: "
          + ', '.join(f'{k}: {v}' for k, v in sorted(st.items(), key=lambda x: str(x[0]))))
    for line in lines:
        print(line)
    print('\nHint files (check each; fill any blank hint, group or priority in work/hints.json):')
    for e in entries:
        flag = '' if e['hint'] and e['priority'] else '  <-- needs hint/priority'
        print(f"  {os.path.basename(e['file'])}: {e['rows']} rows -> {e['hint'] or 'UNKNOWN'} | {e['group'] or '?'} | "
              f"{e['priority'] or '?'}{' | link-level' if e['link_level'] else ''}{flag}")
    if status == 'STOP':
        sys.exit(2)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('prep')
    p.add_argument('--site', required=True)
    p.add_argument('--urls', required=True)
    p.add_argument('--hints', nargs='+', required=True)
    p.add_argument('--out', default='work')
    b = sub.add_parser('build')
    b.add_argument('--work', default='work')
    b.add_argument('--gsc', action='append', help='"Search Console reason=FILE" (repeat per reason)')
    b.add_argument('--out', required=True)
    a = ap.parse_args()
    prep(a) if a.cmd == 'prep' else build(a)


if __name__ == '__main__':
    main()
