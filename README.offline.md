# Reddit Account Organizer v0.6.0 — Offline mode

Organize a Reddit account from user-supplied files, without API access, OAuth, scraping,
background browser requests, or account changes. Existing API prototype remains separate
and unchanged. No account data is bundled.

## Run on Windows with Docker Desktop

From the repository root, after checking out the offline-v0.6 branch:

```powershell
docker compose -f compose.offline.yml up -d --build
```

Open http://localhost:8788. Choose **Import data** and select your Reddit data export ZIP.
The app also accepts an Old Reddit subscriptions page saved as HTML or a subscription CSV.

To stop: `docker compose -f compose.offline.yml down`.
The separate port 8788 leaves the older prototype on 8787 untouched.

Without Docker, Python 3.12 or later is sufficient:
`python -m offline.server` from this repository root.

## Usage and import semantics

- ZIP subscriptions are a snapshot. Repeated imports do not duplicate records, and previously
  subscribed entries absent in a later ZIP are marked not in the latest list, never deleted.
- HTML and CSV imports are additive (not reliable full snapshots). Import the saved HTML first,
  then ZIP, for available NSFW flags. Unknown flags remain unknown. CSV accepts `subreddit`
  or `name,type` columns; local decisions are preserved when records already exist.
- Custom Feeds are imported with membership, including members not subscribed individually.
  Their membership reflects the latest imported ZIP containing multireddits.csv.
- Saved and hidden items are imported as IDs and links. They do not include titles or text, and
  this app does not fetch those. Search, categorize and review them locally.
- Review decisions, categories, notes, last known post dates and availability are local annotations.
  Activity is unknown until manually recorded; no inference is made from an absent subscription.
- “Remove” is a plan; “Done” is a manual marker. Follow links and perform account changes yourself.
- Export inventory downloads CSV of all known entries, including former subscriptions and feed-only
  entries; CSV import is additive for subscribed entries only. It is not a full database restore.
- The import history records added and absent subscription counts, not full historical snapshots.
- ZIP importer reads only the subscription, Custom Feed, saved and hidden files. Private messages,
  IP logs, and other archive contents are ignored. Version 0.4 additionally imports aggregate interaction evidence from votes and post/comment headers; no raw voting records or IPs are stored. Never commit private exports.

## Privacy & backup

The Docker service binds to 127.0.0.1 on your host; do not expose it via reverse proxies or public
ports. It is a single-user local tool, not an authenticated multi-user service. Database lives in
`offline-data/organizer.sqlite3` (Python direct mode uses `data/organizer.sqlite3`).
Stop the service before copying that directory for an exact backup; keep private backups secure.
The database is not encrypted at rest. Opening links in the UI makes normal browser visits to Reddit.

## Tests

```console
python -m unittest discover -s tests -v
```

Only Python standard library is required. No real account exports are included in tests.

## v0.4.0 cleanup and evidence

Existing v0.3 databases are upgraded on startup, without replacing entries or reviews. Stop
the service and back up offline-data before updating, then rebuild the same Compose service.
Reimport the original saved HTML first, followed by the official ZIP. ZIP is the authoritative
subscription snapshot; HTML is additive, so use the ZIP last.

- **Bulk review:** select visible page entries or all filtered entries, choose a decision or
  category, confirm, and apply locally. The selection clears when changing filters.
- **Category suggestions:** simple deterministic hints based on names, known Custom Feed names,
  account type and NSFW flags. Suggestions can be accepted singly or applied to selected blank
  categories only. They are neither verified classifications nor AI-generated labels.
- **Archive evidence:** counts distinct record IDs within each available source, including active
  votes, your own posts/comments, saves and hidden posts. No vote bodies, IPs, or messages are
  retained. The counts are not unique posts across sources, and negative votes count as interactions.
  Hidden records are separate, not evidence of liking a community.
- **No recorded interaction** becomes available only when all six non-hidden archive source files
  are present; a zero is not proof you never visited or that a community is dead.
- **Last own post/comment** uses dates from post/comment headers; it is not the community's
  latest post. The community date remains unknown until manually verified.
- **Sidebar evidence** is a historical private/restricted icon from the saved page, not current
  status. It does not overwrite your manual availability annotation.
- **Availability and old last-post queues** highlight candidates for manual checks. Review opens
  a normal browser link to the account or community's New page. No background network calls,
  automatic scraping, or account changes. Exact-name deduplication is unchanged; suggestions
  help group related interests, not prove duplicate communities.

The exported inventory CSV includes suggestions, interaction counts, last own activity, and
sidebar flags as additional columns. It is not a full backup of evidence or reviews.


## v0.5.0 activity checks

The Activity checks view creates ordinary Old Reddit New-listing links for groups of subscribed
communities. Choose a batch size (default three), click a link, and manually save the page as
HTML Only. Select one or more saved HTML files via **Import saved New pages**. You can also
use the main Import data button for a single saved New listing.

- The parser accepts Old Reddit listing pages marked New with a canonical community URL.
  It ignores promoted and sticky posts and unrelated communities, and uses the maximum
  visible creation timestamp for each requested community that actually appears.
- The latest visible timestamp, import time, listing type, and number of visible posts
  are stored independently from a manually verified last-community-post date. The timestamp
  is a lower bound on known activity, not proof of the newest post across all of Reddit.
- Missing communities stay unknown; empty/private/inaccessible feeds are not automatically
  marked inactive. Importing an older saved page cannot replace a newer observation.
- No posts, titles, author names, cookies, or raw HTML are stored. No automated network calls
  are made and no subscriptions are changed. User profiles are not in activity batches.
- CSV exports contain UTC observation timestamps. The UI displays dates in the browser's time zone.
- The existing SQLite database upgrades in place. No ZIP or subscription HTML reimport is required
  if you already populated v0.4 evidence.


## v0.6.0 local inbox and follow-up queue

Create an activity-inbox folder next to compose.offline.yml (Docker Compose can also create it
when starting). Save Old Reddit New pages directly into that folder as HTML Only using your
browser. The service reads the folder every four seconds; it requires a stable file size and
modification time across two scans before importing. The dashboard refreshes the activity view
when processed files appear. Existing manual upload continues to work.

- The inbox is mounted read-only. The app never moves or deletes files, reads other directories,
  or makes Reddit network requests. Remove or archive the saved files yourself when finished.
- The app hashes file bytes to prevent repeat imports and duplicate attempt counts, even when
  the same file is renamed. File names and outcomes appear in recent inbox activity; raw HTML
  remains in your folder, not the database. Keep the folder private and outside published files.
- The watcher skips unsupported HTML; import it manually if you want to retry, such as after
  importing your subscription inventory. Files larger than the upload limit are not processed.
- Initial batches support 1, 3, 5, 10, 20 and 25 communities. The default queue is unattempted
  communities. Follow-up queue contains communities requested but not represented on the
  saved page; batches contain at most three, and communities missed twice are tried individually.
  A missing community is not proof of inactivity or unavailability.
- Old v0.5 observations are retained. v0.5 did not store which communities were missing, so
  reimport prior saved New pages once to reconstruct attempts (no need to reimport Reddit ZIP).
- Direct Python users can watch a dedicated existing directory via
  python -m offline.server --inbox activity-inbox
