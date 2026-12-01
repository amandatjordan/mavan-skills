# Competitor GBP: rules

Constants are at the top of `scripts/competitor_gbp.py`.

## Categories
- **Per export:** competitors are every business in the export except the client's own (matched by the exact business name). A competitor counts for a category when it appears in any of its five category slots (Primary Category, Category 2-5). Categories are ranked by how many competitors use them; ties go to the category more competitors use as their primary, then alphabetical. The top 3 are kept. A tie at third place is shown ("tied with the next category").
- **Per specialty:** the top 3s of every export with the same specialty label are combined. Competitors are compared only within their own specialty.
- **Recommended:** a category in the top 3 of at least one export **and** matched to at least one of the client's services. Shown with how many exports it was in the top 3 of, competitor use, primary use and its matching services.
- **Not recommended:** a top 3 category with no matching service. Listed so the SEO can add it if the client really offers the service.
- **Suggested primary:** the recommended category most competitors use as their primary (total across the specialty's exports); ties go to the one in more exports' top 3, then higher competitor use. None is suggested when no recommended category is anyone's primary.
- **Client's profile:** when the business name is found in an export, each recommended category shows Has it or Missing, from the five categories in the export.
- **The SEO confirms every category** by setting Use? on the review sheet. The client document uses only what the SEO kept.

## Services source
One of three, worked out by the script:
- **Content roadmap** (an .xlsx with a Roadmap tab): rows of type Service or Sub-Service from the Roadmap tab and the "Cut for the 50-page cap" tab (GBP has no 50-page cap) are services; Brand / Device rows are products. Concerns, blogs, Home, About Us and extra pages are not listed. The roadmap already leaves out anything the client does not offer.
- **A list of services and products**, or **any table of site pages** (crawl export, IA sheet, sitemap list): only the name, type, parent, URL, title and H1 columns are read (names in `REF_COLS` at the top of the script, matched without case). Exact duplicate rows and rows with none of name, URL, title or H1 are dropped. A Type value of Service, Sub-Service or Product (or Brand / Device) is kept; any other type and any missing name is left for Claude to fill in `items.tsv`.
- Claude tags every unfilled row Service, Sub-Service, Product or skip and gives it a short clean name. The bundled Service Taxonomy adds a `taxonomy_hint` per row (most specific level that matches the name, H1, title or URL path). The hint never decides the type, and a row need not match the taxonomy.
- A name used twice for services, or twice for products, stops the script until one row is tagged skip.

## Services and products
- Each service is matched to at most one category by Claude from the printed candidates, confirmed by the SEO. A service with no match is flagged.

## Review sheet (for the SEO)
Tabs: Categories, Services, Products, Skipped rows (lists and page tables only), Checklist. Use? is prefilled (Primary / Yes / No on Categories, Yes on Services and Products) and limited to those values. Services: title (the service name) and description, 275 characters at most. Products: name 45 characters at most, description 750 characters at most. Character counts are live formulas and turn red over the limit, so the SEO's edits stay checked. The build refuses blank titles or descriptions and any row over a limit, and never truncates. Descriptions use only the name, parent and type and make no result claims. Each used category gets a Why line for the client: the primary is "the main category most local competitors use", a recommended one is "commonly used by local competitors", each followed by the services it fits. The SEO can rewrite it.

## Client document
Built by `client-doc` from the edited review sheet, never from the working files. Contents: categories marked Primary or Yes with their Why line, "primary" and (when On client's profile is Missing) "new"; service and product names marked Yes, no descriptions; the Checklist's client requests (column "Ask the client") for items whose Status is not Done. It stops when a Use? value is not allowed, a used category has no Why, or a specialty does not have exactly one Primary. No counts, competitor details or limits go in it.

## Checklist
Accurate NAP; Photos (facility, team, exterior, interior, results if approved); Services; Products; Hours of operation; Website link; Booking link; Menu / services link; Accessibility; Social accounts; Business description. Booking and menu / services links depend on the categories chosen, so the Checklist tells the SEO to confirm them in the GBP dashboard. Items that are client requests carry the wording shown to the client. The skill does not decide which categories allow them.

## Warnings (never block)
An export with fewer than 3 businesses; a specialty with fewer than 3 exports; a business name not found in any export.

## Limits
The export lists at most 5 categories per business. Competitors from another specialty can appear in an export. Everything is a snapshot of the uploaded files.
