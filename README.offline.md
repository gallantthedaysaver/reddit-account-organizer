# Reddit Account Organizer v0.4.0 — Offline mode

Organize a Reddit account from user-supplied files, without API access, OAuth, scraping,
background browser requests, or account changes. Existing API prototype remains separate
and unchanged. No account data is bundled.

## Run on Windows with Docker Desktop

From the repository root, after checking out the offline-v0.4 branch:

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
