"""Offline data parser and SQLite store. Never contacts Reddit."""
import csv
import hashlib
import io
import re
import sqlite3
import zipfile
from datetime import date, datetime, timezone
from collections import Counter, defaultdict
from html.parser import HTMLParser
from urllib.parse import urlsplit, unquote, quote

MAX_UPLOAD = 50 * 1024 * 1024
MAX_MEMBER = 32 * 1024 * 1024
MAX_ROWS = 150000
NAME = re.compile(r"^[A-Za-z0-9_.:-]{1,100}$")
DECISIONS = ("review", "keep", "remove", "done")
NSFW = ("yes", "no", "unknown")
AVAILABILITY = ("unknown", "available", "private", "restricted", "banned", "unavailable")

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def identity(raw, kind=None):
    raw = raw.strip()
    if kind is None:
        kind = "user" if raw.lower().startswith(("u_", "u/", "/u/", "user/", "/user/")) else "subreddit"
        raw = re.sub(r"^(?:/?(?:r|u|user)/|u_)", "", raw, flags=re.I)
    if kind not in ("user", "subreddit") or raw in (".", "..") or not NAME.fullmatch(raw):
        raise ValueError("Invalid community or user name")
    return kind + ":" + raw.casefold(), kind, raw

def entry(raw, kind=None, nsfw="unknown", decision="review", category="", notes="", last_post_date=""):
    key, kind, name = identity(raw, kind)
    return dict(key=key, kind=kind, name=name, nsfw=nsfw if nsfw in NSFW else "unknown",
                decision=decision if decision in DECISIONS else "review", category=category[:200],
                notes=notes[:4000], last_post_date=valid_date(last_post_date))

def valid_date(value):
    if not value:
        return ""
    return date.fromisoformat(value).isoformat()

def csv_rows(data):
    if len(data) > MAX_MEMBER:
        raise ValueError("CSV exceeds size limit")
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    if not reader.fieldnames:
        raise ValueError("CSV header missing")
    rows = []
    for row in reader:
        if len(rows) >= MAX_ROWS:
            raise ValueError("Too many CSV rows")
        if None in row or any(v is None for v in row.values()):
            raise ValueError("Malformed CSV row")
        rows.append(row)
    return reader.fieldnames, rows

def parse_csv(data):
    fields, rows = csv_rows(data)
    if "subreddit" in fields:
        return [entry(r["subreddit"]) for r in rows]
    if "name" not in fields:
        raise ValueError("Expected subreddit or name column")
    return [entry(r["name"], r.get("type") or r.get("kind") or None,
                  r.get("nsfw_flagged", r.get("nsfw", "unknown")), r.get("decision", "review"),
                  r.get("category", ""), r.get("notes", ""), r.get("last_post_date", "")) for r in rows if r.get("subscribed", "1").lower() not in ("0", "no", "false")]

class SubscriptionHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.inside = False
        self.li = None
        self.entries = []
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if tag == "div":
            if self.inside:
                self.depth += 1
            elif "subscription-box" in classes:
                self.inside, self.depth = True, 1
        if not self.inside:
            return
        if tag == "li":
            self.li = {}
        if self.li is None:
            return
        if tag == "span" and a.get("data-sr_name"):
            self.li["name"] = a["data-sr_name"]
        if tag == "span" and "sr-type-icon-nsfw" in classes:
            self.li["nsfw"] = "yes"
        if tag == "span" and "sr-type-icon-private" in classes:
            self.li["sidebar_flag"] = "private"
        if tag == "span" and "sr-type-icon-restricted" in classes and not self.li.get("sidebar_flag"):
            self.li["sidebar_flag"] = "restricted"
        if tag == "a" and "title" in classes:
            u = urlsplit(a.get("href") or "")
            parts = u.path.strip("/").split("/")
            if (not u.netloc or u.hostname in ("old.reddit.com", "www.reddit.com", "reddit.com")) and len(parts) == 2 and parts[0] in ("r", "user", "u"):
                self.li["link"] = (unquote(parts[1]), "subreddit" if parts[0] == "r" else "user")
    def handle_endtag(self, tag):
        if not self.inside:
            return
        if tag == "li" and self.li is not None:
            if self.li.get("name") and self.li.get("link"):
                name, kind = self.li["link"]
                e = entry(name, kind, self.li.get("nsfw", "no"))
                if kind == "subreddit":
                    e["sidebar_flag"] = self.li.get("sidebar_flag", "")
                self.entries.append(e)
            self.li = None
        if tag == "div":
            self.depth -= 1
            if self.depth == 0:
                self.inside = False

def parse_html(data):
    p = SubscriptionHTML()
    p.feed(data.decode("utf-8-sig", errors="replace"))
    if not p.entries:
        raise ValueError("No Old Reddit subscription sidebar found")
    return p.entries

class ActivityHTML(HTMLParser):
    """Extract only the timestamp and community ID from saved Old Reddit New listings."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.new_page=False
        self.listing_depth=0
        self.posts={}
        self.post_ids=set()
        self.expected=set()
        self.multi=False
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        classes=set((a.get("class") or "").split())
        if tag=="body":
            self.new_page="new-page" in classes and "listing-page" in classes
            self.multi="multi-page" in classes
        if tag=="link" and a.get("rel")=="canonical":
            u=urlsplit(a.get("href") or "")
            bits=u.path.strip("/").split("/")
            if u.hostname in ("www.reddit.com","old.reddit.com","reddit.com") and len(bits)>=2 and bits[0]=="r":
                for name in bits[1].split("+"):
                    try:
                        self.expected.add(identity(unquote(name),"subreddit")[0])
                    except ValueError:
                        pass
                self.multi=self.multi or len(self.expected)>1
        if tag=="div":
            if self.listing_depth:
                self.listing_depth+=1
            elif a.get("id")=="siteTable" and "linklisting" in classes:
                self.listing_depth=1
        if tag!="div" or not self.listing_depth or not {"thing","link"}<=classes:
            return
        if a.get("data-promoted")!="false" or "promoted" in classes or "stickied" in classes:
            return
        postid=a.get("data-fullname","")
        stamp=a.get("data-timestamp","")
        if not re.fullmatch(r"t3_[a-z0-9]+",postid) or not re.fullmatch(r"[0-9]{13}",stamp):
            return
        if postid in self.post_ids:
            return
        try:
            key=identity(a.get("data-subreddit",""),"subreddit")[0]
            dt=datetime.fromtimestamp(int(stamp)/1000,timezone.utc)
            if dt.year<2005 or dt.timestamp()>datetime.now(timezone.utc).timestamp()+86400:
                return
        except (ValueError,OverflowError,OSError):
            return
        self.post_ids.add(postid)
        t=dt.isoformat(timespec="seconds")
        old=self.posts.get(key,("",0))
        self.posts[key]=(max(old[0],t),old[1]+1)
    def handle_endtag(self,tag):
        if tag=="div" and self.listing_depth:
            self.listing_depth-=1

def parse_activity(data):
    if len(data)>MAX_UPLOAD:
        raise ValueError("HTML exceeds upload limit")
    p=ActivityHTML()
    p.feed(data.decode("utf-8-sig",errors="replace"))
    if not p.new_page:
        return None
    if not p.expected:
        raise ValueError("Saved New listing has no supported community URL")
    # Some listings may contain suggested or unrelated posts. Only trust requested communities.
    return p.expected,{k:v for k,v in p.posts.items() if k in p.expected},p.multi

def import_activity(db,data):
    parsed=parse_activity(data)
    if parsed is None:
        raise ValueError("Expected an Old Reddit New listing")
    expected,posts,multi=parsed
    known={r[0] for r in db.execute("SELECT key FROM entries WHERE kind='subreddit'")}
    matched=expected & known
    visible=matched & posts.keys()
    if not matched:
        raise ValueError("No requested communities exist in the inventory")
    imported=now()
    digest=hashlib.sha256(data).hexdigest()
    with db:
        # Claim the page before updating; concurrent manual and watched imports are idempotent.
        claim=db.execute("INSERT OR IGNORE INTO activity_pages VALUES(?,?,?,?,?)",
                         (digest,imported,len(matched),len(visible),sum(posts[k][1] for k in visible)))
        if not claim.rowcount:
            return dict(records=0,added=0,missing=0,activity=True,requested=0,not_visible=0,posts=0,duplicate=True)
        for k in matched:
            seen=int(k in visible)
            db.execute("""INSERT INTO activity_attempts(entry_key,attempts,misses,last_visible,last_imported_at)
                VALUES(?,1,?,?,?) ON CONFLICT(entry_key) DO UPDATE SET
                attempts=activity_attempts.attempts+1,misses=activity_attempts.misses+excluded.misses,
                last_visible=excluded.last_visible,last_imported_at=excluded.last_imported_at""",
                (k,1-seen,seen,imported))
        for k in visible:
            stamp,count=posts[k]
            db.execute("""INSERT INTO activity_observations(entry_key,post_at,imported_at,source,visible_count)
                VALUES(?,?,?,?,?) ON CONFLICT(entry_key) DO UPDATE SET
                post_at=excluded.post_at, imported_at=excluded.imported_at, source=excluded.source,
                visible_count=excluded.visible_count
                WHERE excluded.post_at>=activity_observations.post_at""",
                (k,stamp,imported,"combined New listing" if multi else "single New listing",count))
        db.execute("INSERT INTO imports(time,source,records,added,missing) VALUES(?,?,?,?,?)",
                   (imported,"activity",len(visible),0,0))
    return dict(records=len(visible),added=0,missing=0,activity=True,
                requested=len(matched),not_visible=len(matched-visible),
                posts=sum(posts[k][1] for k in visible))

def permalink(value):
    u = urlsplit(value)
    if u.scheme in ("http", "https") and u.hostname in ("reddit.com", "www.reddit.com", "old.reddit.com", "redd.it") and not u.username and not u.password and u.port in (None, 80, 443):
        return value
    if value.startswith("/") and not value.startswith("//"):
        return "https://www.reddit.com" + value
    return ""

ENGAGEMENT_FILES = {"post_votes.csv":"post votes", "comment_votes.csv":"comment votes",
                     "post_headers.csv":"your posts", "comment_headers.csv":"your comments",
                     "saved_posts.csv":"saved posts", "saved_comments.csv":"saved comments",
                     "hidden_posts.csv":"hidden posts"}

def community_key(row):
    # Links encode community name; never resolve the URL or fetch title/content.
    url = permalink(row.get("permalink", ""))
    parts = urlsplit(url).path.strip("/").split("/")
    try:
        if len(parts) >= 2 and parts[0] in ("r","user","u"):
            name=unquote(parts[1])
            if parts[0]=="r" and name.lower().startswith("u_"):
                return identity(name)[0]
            return identity(name, "subreddit" if parts[0]=="r" else "user")[0]
        if row.get("subreddit"):
            return identity(row["subreddit"])[0]
    except ValueError:
        pass
    return None

def engagement_counts(rows, source):
    counts = Counter()
    dates = {}
    seen = set()
    for r in rows:
        key = community_key(r)
        ident = r.get("id","")
        if not key or not ident or (key,ident) in seen:
            continue
        if source.endswith("votes") and r.get("direction") not in ("up","down"):
            continue
        seen.add((key,ident))
        counts[key] += 1
        if source in ("your posts","your comments"):
            try:
                day = valid_date(r.get("date","")[:10])
                if day and day > dates.get(key,""):
                    dates[key] = day
            except ValueError:
                pass
    return [(key,count,dates.get(key,"")) for key,count in counts.items()]

def parse_zip(data):
    files = {"subscribed_subreddits.csv", "multireddits.csv", *ENGAGEMENT_FILES}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        members = {}
        for info in z.infolist():
            if info.is_dir():
                continue
            basename = info.filename.rsplit("/", 1)[-1]
            if basename not in files:
                continue
            if basename in members or info.file_size > MAX_MEMBER:
                raise ValueError("Duplicate or oversized export member")
            members[basename] = info
        if "subscribed_subreddits.csv" not in members:
            raise ValueError("Missing subscribed_subreddits.csv")
        def read(name):
            return csv_rows(z.read(members[name]))[1]
        entries = parse_csv(z.read(members["subscribed_subreddits.csv"]))
        feeds = None
        if "multireddits.csv" in members:
            feeds = []
            for r in read("multireddits.csv"):
                feed_id = r["id"].strip()
                if not feed_id:
                    raise ValueError("Missing Custom Feed ID")
                feeds.append((feed_id, r["display_name"][:200], r["privacy"][:50],
                              [entry(n) for n in r["subreddits"].split("+") if n.strip()]))
        items = {}
        for file, kind in (("saved_posts.csv","saved post"),("saved_comments.csv","saved comment"),("hidden_posts.csv","hidden post")):
            if file in members:
                items[kind] = [(r["id"], permalink(r["permalink"])) for r in read(file) if r["id"]]
        engagement = {source:engagement_counts(read(file),source)
                      for file,source in ENGAGEMENT_FILES.items() if file in members}
    return entries, feeds, items, engagement

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries(
 key TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, subscribed INTEGER NOT NULL DEFAULT 1,
 nsfw TEXT NOT NULL DEFAULT 'unknown', decision TEXT NOT NULL DEFAULT 'review', category TEXT NOT NULL DEFAULT '',
 notes TEXT NOT NULL DEFAULT '', last_post_date TEXT NOT NULL DEFAULT '', availability TEXT NOT NULL DEFAULT 'unknown',
 updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS feeds(id TEXT PRIMARY KEY, name TEXT NOT NULL, privacy TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS membership(feed_id TEXT NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
 entry_key TEXT NOT NULL REFERENCES entries(key), PRIMARY KEY(feed_id,entry_key));
CREATE TABLE IF NOT EXISTS items(kind TEXT NOT NULL, id TEXT NOT NULL, url TEXT NOT NULL,
 present INTEGER NOT NULL DEFAULT 1, decision TEXT NOT NULL DEFAULT 'review', category TEXT NOT NULL DEFAULT '',
 notes TEXT NOT NULL DEFAULT '', PRIMARY KEY(kind,id));
CREATE TABLE IF NOT EXISTS imports(id INTEGER PRIMARY KEY, time TEXT NOT NULL, source TEXT NOT NULL,
 records INTEGER NOT NULL, added INTEGER NOT NULL, missing INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS engagement(source TEXT NOT NULL, entry_key TEXT NOT NULL, count INTEGER NOT NULL,
 last_date TEXT NOT NULL, PRIMARY KEY(source,entry_key));
CREATE TABLE IF NOT EXISTS engagement_sources(source TEXT PRIMARY KEY, imported_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sidebar_evidence(entry_key TEXT PRIMARY KEY, flag TEXT NOT NULL, imported_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS activity_observations(entry_key TEXT PRIMARY KEY REFERENCES entries(key),
 post_at TEXT NOT NULL, imported_at TEXT NOT NULL, source TEXT NOT NULL, visible_count INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS activity_pages(digest TEXT PRIMARY KEY, imported_at TEXT NOT NULL,
 requested INTEGER NOT NULL, visible INTEGER NOT NULL, posts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS activity_attempts(entry_key TEXT PRIMARY KEY REFERENCES entries(key),
 attempts INTEGER NOT NULL, misses INTEGER NOT NULL, last_visible INTEGER NOT NULL, last_imported_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS inbox_results(digest TEXT PRIMARY KEY, filename TEXT NOT NULL, received_at TEXT NOT NULL,
 outcome TEXT NOT NULL, detail TEXT NOT NULL);
"""
def connect(path):
    db = sqlite3.connect(path, timeout=20)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    return db

def upsert(db, e, subscribed):
    db.execute("""INSERT INTO entries(key,kind,name,subscribed,nsfw,decision,category,notes,last_post_date,updated)
        VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET
        subscribed=MAX(entries.subscribed,excluded.subscribed),
        nsfw=CASE WHEN excluded.nsfw='unknown' THEN entries.nsfw ELSE excluded.nsfw END,
        updated=excluded.updated""",
        (e["key"],e["kind"],e["name"],subscribed,e["nsfw"],e["decision"],e["category"],e["notes"],e["last_post_date"],now()))

def import_data(db, data, source):
    if len(data)>MAX_UPLOAD:
        raise ValueError("Upload exceeds 50 MiB")
    if source=="activity":
        return import_activity(db,data)
    if source=="html" and parse_activity(data) is not None:
        return import_activity(db,data)
    if source=="zip":
        entries, feeds, items, engagement = parse_zip(data)
    elif source=="html":
        entries, feeds, items, engagement = parse_html(data), None, {}, {}
    elif source=="csv":
        entries, feeds, items, engagement = parse_csv(data), None, {}, {}
    else:
        raise ValueError("Unsupported file format")
    if not entries:
        raise ValueError("Empty subscription list; refusing to replace inventory")
    unique = {e["key"]:e for e in entries}
    old = {r[0] for r in db.execute("SELECT key FROM entries WHERE subscribed=1")}
    added, missing = len(unique.keys()-old), len(old-unique.keys()) if source=="zip" else 0
    with db:
        if source=="zip":
            db.execute("UPDATE entries SET subscribed=0")
        for e in unique.values():
            upsert(db,e,1)
            if "sidebar_flag" in e:
                db.execute("INSERT INTO sidebar_evidence VALUES(?,?,?) ON CONFLICT(entry_key) DO UPDATE SET flag=excluded.flag,imported_at=excluded.imported_at",
                           (e["key"],e["sidebar_flag"],now()))
        if feeds is not None:
            db.execute("DELETE FROM feeds")
            for fid, name, privacy, members in feeds:
                db.execute("INSERT INTO feeds VALUES(?,?,?)",(fid,name,privacy))
                for e in members:
                    upsert(db,e,0)
                    db.execute("INSERT OR IGNORE INTO membership VALUES(?,?)",(fid,e["key"]))
        for kind, values in items.items():
            db.execute("UPDATE items SET present=0 WHERE kind=?",(kind,))
            db.executemany("""INSERT INTO items(kind,id,url) VALUES(?,?,?) ON CONFLICT(kind,id)
                DO UPDATE SET present=1,url=excluded.url""", [(kind,id,url) for id,url in values])
        for group, records in engagement.items():
            db.execute("DELETE FROM engagement WHERE source=?", (group,))
            db.executemany("INSERT INTO engagement VALUES(?,?,?,?)",
                           [(group,k,n,d) for k,n,d in records])
            db.execute("INSERT INTO engagement_sources VALUES(?,?) ON CONFLICT(source) DO UPDATE SET imported_at=excluded.imported_at",(group,now()))
        db.execute("INSERT INTO imports(time,source,records,added,missing) VALUES(?,?,?,?,?)",
                   (now(),source,len(unique),added,missing))
    return dict(records=len(unique),added=added,missing=missing)

def update_entry(db, key, data):
    decision, nsfw, availability = (data.get("decision"),data.get("nsfw"),data.get("availability"))
    if decision not in DECISIONS or nsfw not in NSFW or availability not in AVAILABILITY:
        raise ValueError("Invalid review status")
    with db:
        cur=db.execute("""UPDATE entries SET decision=?,nsfw=?,availability=?,category=?,notes=?,last_post_date=?,updated=? WHERE key=?""",
          (decision,nsfw,availability,str(data.get("category",""))[:200],str(data.get("notes",""))[:4000],
           valid_date(data.get("last_post_date","")),now(),key))
        if not cur.rowcount: raise ValueError("Entry not found")

def update_item(db, kind, id, data):
    if data.get("decision") not in DECISIONS: raise ValueError("Invalid decision")
    with db:
        cur=db.execute("UPDATE items SET decision=?,category=?,notes=? WHERE kind=? AND id=?",
            (data["decision"],str(data.get("category",""))[:200],str(data.get("notes",""))[:4000],kind,id))
        if not cur.rowcount: raise ValueError("Item not found")

# Heuristic suggestions only: no category is assigned until the user approves.
CATEGORY_TERMS = {
    "Tabletop RPGs": ("dnd","dungeonsanddragons","pathfinder","foundryvtt","tabletop","ttrpg","osr","warhammer","battlemaps","dungeonmaster","rpgdesign"),
    "Video games": ("gaming","videogame","steamdeck","retrogaming","emulation","nintendo","playstation","xbox","pokemon","baldursgate","diablo","minecraft","indiegames"),
    "Technology & homelab": ("homelab","selfhosted","docker","linux","windows","sysadmin","powershell","raspberrypi","jellyfin","networking","cybersecurity","android","techsupport","programming","hardware"),
    "AI & development": ("chatgpt","openai","comfyui","stablediffusion","localllama","machinelearning","python","webdev","coding","artificialintelligence"),
    "TV, film & anime": ("television","movies","cinema","anime","manga","crunchyroll","tvshows","scifi","starwars","startrek","30rock"),
    "Shopping & deals": ("deals","freebies","coupons","bargains","buildapcsales","frugal","sales"),
    "Collecting & hobbies": ("lego","transformers","actionfigures","collecting","miniatures","modelmakers","3dprinting","boardgames","gunpla"),
    "Food & cooking": ("cooking","recipes","food","baking","mealprep","grilling"),
    "Local & regional": ("maryland","baltimore","howardcounty","columbiamd"),
    "News & politics": ("politics","worldnews","news","economics","government"),
    "Health & fitness": ("fitness","diabetes","health","exercise"),
    "Finance & careers": ("personalfinance","investing","stocks","careerguidance","jobs","resumes"),
    "Animals & nature": ("animals","wildlife","cats","dogs","birds","nature"),
}
FEED_HINTS = {"tv":"TV, film & anime","television":"TV, film & anime","gaming":"Video games","games":"Video games",
              "tech":"Technology & homelab","tabletop":"Tabletop RPGs","rpg":"Tabletop RPGs","deals":"Shopping & deals",
              "anime":"TV, film & anime","nsfw":"Adult / NSFW"}

def suggest_category(r):
    if r["nsfw"]=="yes":
        return "Adult / NSFW", "Imported NSFW flag"
    if r["kind"]=="user":
        return "Followed accounts", "Account type"
    normalized = re.sub(r"[^a-z0-9]","",r["name"].lower())
    candidates = [(len(term),category,term) for category,terms in CATEGORY_TERMS.items() for term in terms
                  if normalized==term or (len(term)>=5 and (normalized.startswith(term) or normalized.endswith(term)))]
    if candidates:
        _,category,term=max(candidates)
        return category, "Name matches "+term
    known = {FEED_HINTS[f.casefold().strip()] for f in r["feeds"] if f.casefold().strip() in FEED_HINTS}
    if len(known)==1:
        return next(iter(known)), "Custom Feed name"
    return "", ""

def bulk_update(db, data):
    keys=data.get("keys")
    if not isinstance(keys,list) or not keys or len(keys)>10000 or any(not isinstance(k,str) or len(k)>120 for k in keys):
        raise ValueError("Select valid entries")
    keys=list(dict.fromkeys(keys))
    decision=data.get("decision")
    category=data.get("category")
    suggestions=data.get("suggestions",False)
    if decision is not None and decision not in DECISIONS:
        raise ValueError("Invalid decision")
    if category is not None and (not isinstance(category,str) or len(category)>200):
        raise ValueError("Invalid category")
    if suggestions is not True and suggestions is not False:
        raise ValueError("Invalid suggestion flag")
    if suggestions and category is not None:
        raise ValueError("Choose a category or suggestions")
    if decision is None and category is None and not suggestions:
        raise ValueError("No update selected")
    updated=0
    with db:
        rows={r["key"]:r for r in entry_rows(db)}
        if any(k not in rows for k in keys):
            raise ValueError("Entry not found")
        for k in keys:
            r=rows[k]
            new_category=category
            if suggestions and not r["category"]:
                new_category=r["suggested_category"] or None
            if decision is None and new_category is None:
                continue
            db.execute("UPDATE entries SET decision=?,category=?,updated=? WHERE key=?",
                (decision if decision is not None else r["decision"],new_category if new_category is not None else r["category"],now(),k))
            updated+=1
    return updated

def entry_rows(db):
    rows=[dict(r) for r in db.execute("SELECT * FROM entries ORDER BY name COLLATE NOCASE")]
    feeds={}
    for r in db.execute("SELECT entry_key,feeds.name FROM membership JOIN feeds ON feeds.id=membership.feed_id ORDER BY feeds.name"):
        feeds.setdefault(r[0],[]).append(r[1])
    flags={r["entry_key"]:dict(r) for r in db.execute("SELECT * FROM sidebar_evidence")}
    evidence=defaultdict(dict)
    last={}
    for a in db.execute("SELECT * FROM engagement"):
        evidence[a["entry_key"]][a["source"]]=a["count"]
        if a["last_date"]>last.get(a["entry_key"],""):
            last[a["entry_key"]]=a["last_date"]
    observations={r["entry_key"]:dict(r) for r in db.execute("SELECT * FROM activity_observations")}
    attempts={r["entry_key"]:dict(r) for r in db.execute("SELECT * FROM activity_attempts")}
    for r in rows:
        r["observation"]=observations.get(r["key"])
        r["activity_attempt"]=attempts.get(r["key"])
        r["feeds"]=feeds.get(r["key"],[])
        r["sidebar_flag"]=flags.get(r["key"],{}).get("flag","")
        r["sidebar_imported_at"]=flags.get(r["key"],{}).get("imported_at","")
        r["engagement"]=evidence.get(r["key"],{})
        r["last_interaction"]=last.get(r["key"],"")
        # Hidden items are negative/ambiguous evidence, not positive engagement.
        r["recorded_interactions"]=sum(v for k,v in r["engagement"].items() if k!="hidden posts")
        r["suggested_category"],r["category_reason"]=suggest_category(r)
        r["url"]="https://www.reddit.com/"+("user/" if r["kind"]=="user" else "r/")+quote(r["name"])+"/"
    return rows

def export_csv(db):
    out=io.StringIO()
    fields=["name","type","url","subscribed","nsfw_flagged","decision","category","notes","last_post_date","availability","custom_feeds","suggested_category","recorded_interactions","last_interaction","sidebar_flag","latest_visible_post_utc","activity_source","activity_imported_at","activity_attempts","activity_misses"]
    w=csv.DictWriter(out,fieldnames=fields)
    w.writeheader()
    def safe(v):
        return "'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v
    for r in entry_rows(db):
        row=dict(name=r["name"],type=r["kind"],url=r["url"],subscribed=r["subscribed"],nsfw_flagged=r["nsfw"],
                 decision=r["decision"],category=r["category"],notes=r["notes"],last_post_date=r["last_post_date"],
                 availability=r["availability"],custom_feeds="; ".join(r["feeds"]),suggested_category=r["suggested_category"],recorded_interactions=r["recorded_interactions"],last_interaction=r["last_interaction"],sidebar_flag=r["sidebar_flag"],
                 latest_visible_post_utc=(r["observation"] or {}).get("post_at",""),
                 activity_source=(r["observation"] or {}).get("source",""),
                 activity_imported_at=(r["observation"] or {}).get("imported_at",""),
                 activity_attempts=(r["activity_attempt"] or {}).get("attempts",0),
                 activity_misses=(r["activity_attempt"] or {}).get("misses",0))
        w.writerow({k:safe(v) for k,v in row.items()})
    return out.getvalue().encode("utf-8-sig")
