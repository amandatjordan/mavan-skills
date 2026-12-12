# Rules

`scripts/audit.py` applies everything below. Constants (`THIN_WORDS`, `LINK_FROM_SUGGESTIONS`, `MAX_HOPS`, `LOW_VALUE`) are at the top of the script; change them there and here in the same pull request, after checking with Amanda.

## Hints, groups and priority

Each Sitebulb hint the SEO exports goes to one group, and the group decides its tab and what Claude does with it. `references/hints.csv` lists the known Sitebulb hints with their group and priority. A hint that is not in it gets a group from words in its title (canonical, external, redirect, broken, duplicate content, title / H1 / meta description, link or anchor, thin) and **no priority**: Claude sets it with the rule below and the SEO confirms it on the Checklist.

Priority rule (Amanda, 2026-12-12):
- **High**: indexability and crawlability issues, always. Redirects, broken URLs, orphaned or isolated URLs, canonicals, noindex, robots and sitemap hints, malformed links.
- **Medium**: ranking issues. Titles, H1s and meta descriptions missing or duplicated, thin and duplicate content, pages with one internal link, non-descriptive anchors.
- **Low**: structural issues that don't affect rankings. Tag lengths, external links, broken bookmarks, URL formatting.

## Page with the link

In a hint export, **Parent URL** (Sitebulb's name), Linking URL and Source URL all mean the page the link is on. When the export has one of them, it fills the "Page with the link" (or "Page to edit") column, and the URL column is the page the link points to.

## What Claude does per group

| Group (tab) | Recommendation |
| --- | --- |
| Redirects | The final destination of the redirect (followed through the URL export's Redirect URL column, up to `MAX_HOPS`) when it is a live page; otherwise the closest match (below) |
| Broken URLs | The closest match. 5XX rows say "Dev to check the page; if it is gone, 301 it to the recommended URL" |
| Internal Linking | Pages that need links (orphaned, isolated, one internal link, no incoming links, only nofollow): up to `LINK_FROM_SUGGESTIONS` pages to link from, by the closest match on the page's own words. Every other link hint: the page with the link and the linked page. The SEO fills in anchor text and placement |
| Thin Content | Live, indexable pages under `THIN_WORDS` (300) content words in the URL export (listing pages excluded), plus any thin content hint rows. When 2 or more thin pages share a folder, every one is flagged "Possible template issue" for the template-level and broken embed checks |
| Canonicals | No canonical: the page itself. The canonical redirects: its final live destination. The canonical is live and indexable: kept, to check. The canonical is broken, missing or not indexable: another live page with the same title or H1, otherwise the page itself |
| Titles H1s Meta | Nothing recommended. Current title, H1 and meta description, and (duplicate hints) the other live pages with the same text. The SEO writes the new tags |
| Duplicate Content | Nothing recommended. The SEO decides the next step |
| External Links | Nothing recommended. The SEO replaces or removes each link |
| Other Sitebulb Hints | Nothing recommended. Listed with Sitebulb's columns |

## Closest match

Candidates are live (200), indexable pages in the URL export that are not listing, pagination, feed, media or search URLs (`LOW_VALUE`), and never the URL itself. Words come from the URL's path (and the link's anchor text, when the export has it) for a redirecting or broken URL, and from the page's path, H1 and title for a page that needs links. A shared word scores 3 in the candidate's path, 2 in its H1, 1 in its title and 0.5 in its description, times how rare the word is on the site; words on more than half the pages (the brand name, a folder every page sits in) score nothing. Ties go to the shorter path. No shared word: the cell says "No close match: SEO to choose". A guess is never presented as a match.

## Search Console not-indexed URLs

Each export is passed with its reason (`--gsc "Crawled - currently not indexed=FILE"`).
- **Not a priority**: pagination, archive, feed, media, search and tracking-parameter URLs (`LOW_VALUE`), and URLs that redirect in the crawl.
- **Real concern**: everything else, with what the crawl says: not in the crawl, 4XX / 5XX (see Broken URLs), not indexable, or live and indexable but not indexed.

## QA (printed by `build`, saved to `work/qa.txt`; any FAIL exits non-zero)

- Every row of every hint export is on a tab.
- Every recommended URL is a live (200) page in the URL export, and indexable unless it is a page's own canonical.
- No redirect target or page to link from is the URL itself.
- No recommended URL is itself listed as redirecting or broken.
