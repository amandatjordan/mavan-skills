---
name: competitor-gbp
description: Recommend Google Business Profile categories from what competitors use (Pleper local search exports), list the services and products to add from the client's services (a new-site content roadmap, a list of services and products, or any CSV / xlsx of the site's pages such as a crawl export or IA sheet), and give the full checklist to finish the profile. Delivers an SEO review sheet (.xlsx) to confirm and implement, then, once the SEO has edited it, a client-facing Word document built from it. Use for GBP setup, turning an edited GBP review sheet into the client document, "what categories should the client's Google Business Profile have", GBP services and products, or a GBP checklist, for new sites and existing clients alike. Also use when the client offers more than one specialty (for example plastic surgery and cosmetic dentistry).
---

# Competitor GBP (Mavan)

Two outputs, in two rounds:
1. **Review sheet (.xlsx), for the SEO.** Everything to confirm and implement: categories with the competitor evidence, services and products with titles and descriptions ready to paste, rows skipped from the source, and the profile checklist. Every recommendation is a draft; the SEO confirms it by editing the sheet's **Use?** column and the yellow cells.
2. **Client document (.docx), for the client.** Built only from the sheet after the SEO has edited it: the categories we will use and why, the services and products we will add (names only), and what we need from the client. No competitor numbers, no SEO notes.

Work only from uploaded files (or a list pasted in chat, or the SEO's edited review sheet): the client's services source and Pleper Search Export files. **Never visit Google or the live site, and use no Composio tool, DataForSEO or other connector.** Use no tool, dependency, fallback or extra step beyond those named here without asking the person and explaining why. If a step is unreliable, expensive or needs workarounds, stop and say so. The script does every count and ranking; never estimate a number by reading. What each rule means is in [references/rules.md](references/rules.md).

`$SKILL` is this skill's folder (the base directory shown when the skill loads). The script needs Python 3 with pandas, openpyxl and python-docx. Work in a folder named after the client with a `work/` subfolder, and keep a task list with one item per step.

## Step 1: Ask for the inputs (preflight request)

If the person sends a GBP review sheet they have already edited, skip to Step 8.

Ask for all of this in **one** message.

| Input | Required? | Notes |
| --- | --- | --- |
| Services source, **one** of these | Required | **Content roadmap workbook** (the .xlsx from `new-site-content-roadmap`; the Roadmap tab and, when present, the "Cut for the 50-page cap" tab are read). **A list of services and products**: a CSV / xlsx with Name and Type columns, or pasted in chat. **Any CSV / xlsx listing the site's pages**: a crawl export (Screaming Frog Internal > HTML, or Sitebulb's HTML URLs), an IA sheet, a sitemap list. For a crawl, ask for HTML pages only, since every row gets tagged |
| Pleper **Search Export** files (JSON, or CSV with the same headers) | Required | One per priority local search, each labelled with the **specialty** it belongs to (for example "Plastic surgery" or "Cosmetic dentistry"). Three per specialty is the target. A client with two specialties needs exports for each. Offer priority searches built from the client's services plus the location, for the SEO to confirm |
| Client name | Required | Names the document |
| Client's exact GBP business name | Optional | As written in the exports. If it is in them, each recommended category shows as "Has it" or "Missing". Leave out when the client has no profile |

**A list pasted in chat:** save it as `work/services.csv` with two columns, `Name` and `Type`, one row per item, exactly as the person wrote it. Put Service, Sub-Service or Product in `Type` only where the person said which it is; leave it blank otherwise, and Step 3 tags it. Use that file as the source.

## Step 2: Preflight

```
python $SKILL/scripts/competitor_gbp.py preflight --source SOURCE --client "CLIENT" [--business "Exact Name"] \
  --gbp "Specialty|search words=EXPORT.json" [--gbp ...] --out work
```

`SOURCE` is the roadmap, the list or the page table. The script works out which it is: an .xlsx with a Roadmap tab is a roadmap, anything else is read as a list or page table (first sheet of an .xlsx). It reads only these columns, matched without case, and ignores the rest: a name (Name, Service, Product, Page), a type (Type, Page Type), a parent (Parent, Parent page), a URL (Address, URL), a title (Title 1, Title) and an H1 (H1-1, H1). It needs at least a name, URL, title or H1 column.

Read `work/preflight.md`. On NOT READY, send **one** message listing each FAIL and exactly what is needed, then stop. Mention each WARN in the final reply. Done when it says READY.

## Step 3: Tag the services and products

```
python $SKILL/scripts/competitor_gbp.py items --source SOURCE --out work
```

It writes `work/items.tsv`, one row per source row. For a roadmap every row is already filled (its Service, Sub-Service and Brand / Device rows; Brand / Device becomes Product), so check nothing and go to Step 4.

For a list or page table, fill `name` and `type` on every row the file did not fill:
- **type** is one of `Service`, `Sub-Service`, `Product` or `skip`. A Service is a treatment or service type the client offers; a Sub-Service is a specific area or use of a Service (put the Service's name in `parent`); a Product is a named brand, device or product the client offers as its own item. Everything else is `skip`: home, about, contact, team and provider pages, blog posts and the blog index, concern or condition pages, location pages, specials, booking, legal pages.
- Tag a row by what the page or item is, using its URL, title and H1. `taxonomy_hint` is the closest match in the bundled Service Taxonomy (med spa, plastic surgery and dental services). It is only a hint: it may be blank, wrong, or name a brand for what is really the client's main page for a treatment (a `/botox/` page about neurotoxin injections is a Service). A row with no hint is tagged on its own merits; never skip a row because the taxonomy lacks it.
- **name** is a short, clean service or product name, the way it would read in a GBP services list: no brand of the practice, no location, no "| Clinic Name" ("Botox", not "Botox in Miami | Glow Aesthetics"). Take it from the H1, title or URL; never invent a service the row does not show.
- When two rows are the same service (for example `/botox/` and `/botox-miami/`), tag the main one and `skip` the other. The next step stops and lists any name used twice.
- Leave a value the file gave as it is, unless it is clearly wrong; then fix it and say so in the final reply.

Done when every row has a type and every non-skip row has a name.

## Step 4: Count categories and match services

```
python $SKILL/scripts/competitor_gbp.py categories --items work/items.tsv (same --gbp and --business options) --out work
```

It prints the top 3 categories for each export and writes `work/service_match.tsv`, one row per Service and Sub-Service, with a blank `category` column. Fill `category` for each service with the **exact name** of one of the printed candidate categories that fits the service, or leave it blank when none fits. Never invent a category and never match a service to a category that does not describe it. A service with no fit is shown in the document as unmatched; that is a finding, not a mistake. Done when every row is either an exact candidate or deliberately blank.

It also writes `work/descriptions.tsv`: one row per service and product, with `title` prefilled from the name and `description` blank. Write both for every row:
- **Services:** description 275 characters at most.
- **Products:** name (the `title`) 45 characters at most, description 750 characters at most. Shorten the name only when it is over 45.
- Use only the name, its parent and its type, and plain statements about the service. Never invent details about the business (years, awards, prices, locations, equipment), and never promise or imply results, in line with the roadmap skill's blog rule. Write each description so it reads well on its own, since the SEO will edit it.
- Do not count characters by eye. The build stops and lists every row over its limit; rewrite those rows shorter, never cut a sentence off.

## Step 5: Build the review sheet

```
python $SKILL/scripts/competitor_gbp.py build --source SOURCE --items work/items.tsv (same --gbp and --business options) --client "CLIENT" \
  --match work/service_match.tsv --descriptions work/descriptions.tsv \
  --sheet "CLIENT GBP Review Month YYYY.xlsx"
```

Done when every check prints PASS. If it stops on a character limit, fix those rows in `descriptions.tsv` and run it again.

The sheet's tabs:
- **Categories:** one row per category in any search's top 3, with Use? prefilled (Primary for the suggested primary, Yes for recommended, No for a category with no matching service), a client-facing Why line, the counts, matching services and On client's profile. Below it, the top 3 per search.
- **Services** and **Products:** Use? (Yes), title, description with live character counts that turn red over the limit, type, parent, matched category and source.
- **Skipped rows:** every source row tagged skip (lists and page tables only; a roadmap has none).
- **Checklist:** the 11 profile items, what to do, the request shown to the client (blank when it is not a client ask), Status and Notes.

Yellow cells are the ones the SEO edits; the client document uses only those and the names.

## Step 6: Check

Open the sheet and look at it. Confirm:
- Every specialty has exactly one Primary row (or the reply says why none was suggested).
- Pick 3 category rows and compare the counts with the printed per-export lists.
- Every row tagged Service, Sub-Service or Product in `items.tsv` appears once (for a roadmap: every Service, Sub-Service and Brand / Device row), and for a list or page table every skip row is on Skipped rows.
- Every competitor category that has no matching service is a No row.
- The Checklist tab has all 11 items.
- Every service and product has a title and description, and no character count is red.

Say you did these checks.

## Step 7: Reply

Send the review sheet only, then say in plain language: the suggested primary and recommended categories per specialty, the services with no matching category, the competitor categories left out because no service matches, and any preflight WARN. When you tagged rows in Step 3, say how many rows became services, products and skip, and name any skipped row that might be a service. Tell the SEO what to do next: set Use? on each category, service and product (one Primary per specialty), edit the yellow cells (Why lines, titles, descriptions, client requests), mark checklist items already Done, then send the sheet back for the client document. Remind them that booking and menu / services links depend on the categories chosen.

## Step 8: Client document (after the SEO sends the edited sheet back)

```
python $SKILL/scripts/competitor_gbp.py client-doc --sheet "EDITED SHEET.xlsx" --client "CLIENT" --out "CLIENT Google Business Profile Plan Month YYYY.docx"
```

It reads only the sheet: categories marked Primary or Yes with their Why line (and "new" when the client's profile does not have it), service and product names marked Yes, and the Checklist's client requests for items not marked Done. It stops and lists every problem (a Use? value that is not allowed, a used category with no Why, a specialty without exactly one Primary); send the SEO **one** message with the list and stop.

Render the document and look at it: the title names the client, and it has no counts, competitor names or SEO notes. Send it with one line saying what it covers.
