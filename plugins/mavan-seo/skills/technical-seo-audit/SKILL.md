---
name: technical-seo-audit
description: Run Mavan's technical SEO audit from Sitebulb hint exports, the Sitebulb URL export and (optionally) Search Console's not-indexed URL exports. Claude makes the first attempt at every Sitebulb issue (closest 1:1 redirect targets, pages to link from, canonicals, thin content with template flags, which not-indexed pages are a real concern) and builds a workbook - a Checklist with pages affected, priority (High for indexability and crawlability, Medium for ranking, Low for structural) and update status, one tab per issue for the SEO to confirm, and the manual checks (security and manual actions, indexing, Core Web Vitals, accessibility, sitemap, robots.txt, forms, llms.txt, embeds, template issues) left blank for the SEO. Use for technical SEO audits, tech audits, recurring site health checks, "go through the Sitebulb hints", redirect, broken link, canonical, orphan page or duplicate tag cleanup.
---

# Technical SEO Audit (Mavan SOP)

Sitebulb finds the issues; this skill makes the first attempt at resolving each one, and the SEO confirms Claude's work and does the manual checks. The matching Notion page is "SOP: Technical SEO Audit". The same process runs for the first audit and every follow-up audit. Schema is not part of it (it has its own audit).

Work only from the exports the person attaches. **Never visit or fetch the live site** (the crawl is the site), and use no Composio, connector or other tool, dependency or step beyond those named here without asking the person and explaining why. Every count, match and recommendation is made by `scripts/audit.py`, from the rules in [references/rules.md](references/rules.md); never estimate a number or type a URL into the workbook yourself.

`$SKILL` below is this skill's folder (the base directory shown when the skill loads). The script needs Python 3 with pandas and openpyxl. Work in a folder named after the client with a `work/` subfolder, and keep a task list with one item per step.

## What the person gives you

Ask for anything missing in **one** message:

- [ ] **Website address**
- [ ] **Sitebulb hint exports**: one file per hint the SEO chose to include. The SEO decides which hints are relevant for this site; don't ask them to add or remove any.
- [ ] **Sitebulb URL export**, every status code (URL Explorer > Internal > HTML): URL, HTTP Status Code, Indexable Status, Title, H1, Meta Description, No. Content Words, Canonical URL, Redirect URL. It is how Claude finds the closest matching pages.
- [ ] *Optional:* **Search Console not-indexed URLs**: one export per reason under Indexing > Pages > "Why pages aren't indexed".

## Step 1: Prep

```
python $SKILL/scripts/audit.py prep --site https://DOMAIN --urls URLS.csv --hints HINT1.csv HINT2.csv ... --out work
```

It prints READY, WARN or STOP. STOP means a file is the wrong export or is missing columns: tell the person exactly which export to redo and stop. Explain each WARN in plain words in the final reply.

It also lists every hint file with the Sitebulb hint it guessed from the file name, its group (the tab it goes to) and its priority, and writes them to `work/hints.json`. Then:

- **A file marked UNKNOWN**: ask the person which Sitebulb hint it is (AskUserQuestion, with the likeliest hint titles from `references/hints.csv` as options, judged from the file name and its columns). Write the hint title into `hints.json`.
- **A hint with no group or priority** (not in `references/hints.csv`): set the group from the list in rules.md and the priority with the rule: **High** for indexability and crawlability issues, **Medium** for ranking issues, **Low** for structural issues that don't affect rankings. Don't ask; the SEO confirms every priority on the Checklist. Say in the final reply which priorities you set this way.
- Check the guessed ones too: a guess from a file name can be wrong.

Done when every entry in `hints.json` has a hint, a group and a priority.

## Step 2: Search Console (only if attached)

Match each not-indexed export to its reason, from the file name, or ask the person in one question if you can't tell. Each becomes a `--gsc "Reason=FILE"` argument in Step 3.

## Step 3: Build

```
python $SKILL/scripts/audit.py build --work work [--gsc "Crawled - currently not indexed=FILE" ...] --out "CLIENT Technical SEO Audit.xlsx"
```

It prints the QA checks (also in `work/qa.txt`), the rows per tab and "Wrote". A FAIL exits non-zero: find the cause in the inputs or `hints.json`, fix it and run again. Never edit the workbook by hand to make a check pass.

## Step 4: Look over the recommendations

Open 5 rows on each tab that has recommendations (Redirects, Broken URLs, Internal Linking, Canonicals) and judge whether the recommended URL makes sense for the URL it is for. The match is on words, so a wrong one is possible. Don't change the workbook: list the rows you doubt in the reply, so the SEO looks at them first.

## Step 5: Deliver

Send the .xlsx. In the reply, briefly:
- The issues found, High first, with the pages each affects (from the Checklist).
- What the SEO confirms: redirect targets, pages to link from (plus anchor text and placement), canonicals, the new titles, H1s and meta descriptions, next steps for thin and duplicate content, and every priority on the Checklist.
- The manual checks waiting on the Checklist, and the Core Web Vitals and Accessibility tabs for their findings.
- The thin pages flagged as a possible template issue, if any.
- The recommendations you doubted in Step 4, the priorities you set yourself in Step 1, and each WARN.
