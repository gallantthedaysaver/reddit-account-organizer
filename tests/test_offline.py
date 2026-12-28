import io
import tempfile
from pathlib import Path
from contextlib import closing
from offline.inbox import Inbox
import unittest
import zipfile
from offline import core

def archive(subscriptions="Example\nu_TestUser\n", feed="Example+Other", saved=True):
    b=io.BytesIO()
    with zipfile.ZipFile(b,"w") as z:
        z.writestr("subscribed_subreddits.csv","subreddit\n"+subscriptions)
        z.writestr("multireddits.csv","id,display_name,privacy,subreddits\n1,Test feed,private,"+feed+"\n")
        if saved: z.writestr("saved_posts.csv","id,permalink\n1,https://www.reddit.com/r/Example/comments/123/\n")
        z.writestr("messages.csv","private,ignored\nnot,imported\n")
    return b.getvalue()

class OfflineTest(unittest.TestCase):
    def setUp(self): self.db=core.connect(":memory:")
    def tearDown(self): self.db.close()
    def test_import_and_repeat(self):
        a=core.import_data(self.db,archive(),"zip")
        self.assertEqual(a,{"records":2,"added":2,"missing":0})
        self.assertEqual(core.import_data(self.db,archive(),"zip")["added"],0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM entries WHERE subscribed=1").fetchone()[0],2)
        self.assertEqual(self.db.execute("SELECT subscribed FROM entries WHERE name='Other'").fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM items").fetchone()[0],1)
    def test_annotations_preserved(self):
        core.import_data(self.db,archive(),"zip")
        core.update_entry(self.db,"subreddit:example",dict(decision="keep",nsfw="yes",availability="available",category="test",notes="reviewed",last_post_date="2026-01-01"))
        a=core.import_data(self.db,archive("u_TestUser\nNew\n"),"zip")
        self.assertEqual((a["added"],a["missing"]),(1,1))
        e=next(r for r in core.entry_rows(self.db) if r["key"]=="subreddit:example")
        self.assertEqual((e["subscribed"],e["decision"],e["nsfw"],e["category"]),(0,"keep","yes","test"))
    def test_html(self):
        html=b'<div class="subscription-box"><ul><li><span data-sr_name="Example"></span><a class="title" href="https://old.reddit.com/r/Example/">Example</a><span class="sr-type-icon-nsfw"></span></li></ul></div>'
        core.import_data(self.db,html,"html")
        core.import_data(self.db,archive(),"zip")
        self.assertEqual(self.db.execute("SELECT nsfw FROM entries WHERE name='Example'").fetchone()[0],"yes")
    def test_csv_additive(self):
        core.import_data(self.db,archive(),"zip")
        core.import_data(self.db,b"subreddit\nExtra\n","csv")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM entries WHERE subscribed=1").fetchone()[0],3)
    def test_malformed_zip_preserves(self):
        core.import_data(self.db,archive(),"zip")
        with self.assertRaises(ValueError): core.import_data(self.db,archive(""),"zip")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM entries WHERE subscribed=1").fetchone()[0],2)
    def test_link_validation(self):
        self.assertEqual(core.permalink("javascript:alert(1)"),"")
        self.assertEqual(core.permalink("https://not-reddit.example"),"")
        self.assertEqual(core.permalink("//evil.example"),"")
    def test_csv_export_escaped(self):
        core.import_data(self.db,archive(),"zip")
        core.update_entry(self.db,"subreddit:example",dict(decision="keep",nsfw="unknown",availability="unknown",notes="=1+1"))
        self.assertIn(b"'=1+1",core.export_csv(self.db))
    def test_content_review_survives(self):
        core.import_data(self.db,archive(),"zip")
        core.update_item(self.db,"saved post","1",dict(decision="keep",category="test"))
        core.import_data(self.db,archive(),"zip")
        self.assertEqual(self.db.execute("SELECT decision FROM items").fetchone()[0],"keep")
    def test_engagement_not_last_post(self):
        b=io.BytesIO()
        with zipfile.ZipFile(b,"w") as z:
            z.writestr("subscribed_subreddits.csv","subreddit\nExample\nu_TestUser\n")
            z.writestr("post_votes.csv","id,permalink,direction\n1,https://www.reddit.com/r/Example/comments/1/,up\n2,https://www.reddit.com/r/Example/comments/2/,none\n3,https://www.reddit.com/r/u_TestUser/comments/3/,down\n")
            z.writestr("post_headers.csv","id,permalink,date,subreddit\n4,https://www.reddit.com/r/Example/comments/4/,2025-03-04 12:00:00 UTC,Example\n")
            z.writestr("hidden_posts.csv","id,permalink\n5,https://www.reddit.com/r/Example/comments/5/\n")
        core.import_data(self.db,b.getvalue(),"zip")
        rows={r["key"]:r for r in core.entry_rows(self.db)}
        r=rows["subreddit:example"]
        self.assertEqual(r["recorded_interactions"],2)
        self.assertEqual(r["last_interaction"],"2025-03-04")
        self.assertEqual(r["last_post_date"],"")
        self.assertEqual(r["engagement"]["hidden posts"],1)
        self.assertEqual(rows["user:testuser"]["recorded_interactions"],1)
        core.import_data(self.db,b.getvalue(),"zip")
        self.assertEqual(next(r for r in core.entry_rows(self.db) if r["key"]=="subreddit:example")["recorded_interactions"],2)

    def test_bulk_suggestions_non_overwrite_and_atomic(self):
        core.import_data(self.db,b"subreddit\nHomelab\nDocker\n","csv")
        core.update_entry(self.db,"subreddit:homelab",dict(decision="keep",nsfw="unknown",availability="unknown",category="My category"))
        self.assertEqual(core.bulk_update(self.db,{"keys":["subreddit:homelab","subreddit:docker"],"suggestions":True}),1)
        self.assertEqual(self.db.execute("SELECT category FROM entries WHERE name='Homelab'").fetchone()[0],"My category")
        self.assertEqual(self.db.execute("SELECT category FROM entries WHERE name='Docker'").fetchone()[0],"Technology & homelab")
        with self.assertRaises(ValueError):
            core.bulk_update(self.db,{"keys":["subreddit:docker","missing"],"decision":"remove"})
        self.assertEqual(self.db.execute("SELECT decision FROM entries WHERE name='Docker'").fetchone()[0],"review")
        self.assertEqual(core.bulk_update(self.db,{"keys":["subreddit:docker"],"decision":"remove"}),1)

    def test_sidebar_flag_separate_from_manual(self):
        html=b'<div class="subscription-box"><li><span data-sr_name="Example"></span><a class="title" href="/r/Example/">Example</a><span class="sr-type-icon-private"></span></li></div>'
        core.import_data(self.db,html,"html")
        core.import_data(self.db,archive(),"zip")
        r=next(r for r in core.entry_rows(self.db) if r["key"]=="subreddit:example")
        self.assertEqual(r["sidebar_flag"],"private")
        self.assertEqual(r["availability"],"unknown")
    def test_activity_observations(self):
        core.import_data(self.db,b"subreddit\nExample\nOther\n","csv")
        page=b"""<html><head><link rel="canonical" href="https://www.reddit.com/r/Example+Other/"></head>
        <body class="listing-page new-page multi-page"><div id="siteTable" class="sitetable linklisting">
        <div class="thing link" data-fullname="t3_a" data-subreddit="Example" data-promoted="false" data-timestamp="1735689600000"></div>
        <div class="thing link" data-fullname="t3_b" data-subreddit="Example" data-promoted="false" data-timestamp="1735603200000"></div>
        <div class="thing link" data-fullname="t3_c" data-subreddit="Other" data-promoted="true" data-timestamp="1735776000000"></div>
        <div class="thing link" data-fullname="t3_d" data-subreddit="Unrequested" data-promoted="false" data-timestamp="1735776000000"></div>
        </div></body></html>"""
        result=core.import_data(self.db,page,"activity")
        self.assertEqual((result["records"],result["not_visible"],result["posts"]),(1,1,2))
        rows={r["key"]:r for r in core.entry_rows(self.db)}
        self.assertEqual(rows["subreddit:example"]["observation"]["post_at"],"2025-01-01T00:00:00+00:00")
        self.assertEqual(rows["subreddit:example"]["last_post_date"],"")
        self.assertIsNone(rows["subreddit:other"]["observation"])
        self.assertEqual(len(rows),2)
        self.assertTrue(core.import_data(self.db,page,"html")["duplicate"])
        self.assertEqual(next(r for r in core.entry_rows(self.db) if r["key"]=="subreddit:other")["activity_attempt"]["misses"],1)
        self.assertEqual(next(r for r in core.entry_rows(self.db) if r["key"]=="subreddit:example")["activity_attempt"]["attempts"],1)
        older=page.replace(b"1735689600000",b"1735516800000")
        core.import_data(self.db,older,"activity")
        self.assertEqual(next(r for r in core.entry_rows(self.db) if r["key"]=="subreddit:example")["observation"]["post_at"],"2025-01-01T00:00:00+00:00")
        with self.assertRaises(ValueError): core.import_data(self.db,page.replace(b"new-page",b"hot-page"),"activity")
        self.assertIn(b"latest_visible_post_utc",core.export_csv(self.db))
    def test_inbox_stability_and_dedup(self):
        page=b"""<html><link rel="canonical" href="https://www.reddit.com/r/Example+Other/">
        <body class="listing-page new-page multi-page"><div id="siteTable" class="linklisting">
        <div class="thing link" data-fullname="t3_a" data-subreddit="Example" data-promoted="false" data-timestamp="1735689600000"></div>
        </div></body></html>"""
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/"inbox";root.mkdir()
            dbpath=Path(temp)/"test.db"
            with closing(core.connect(dbpath)) as db:
                core.import_data(db,b"subreddit\nExample\nOther\n","csv")
            watcher=Inbox(root,dbpath)
            (root/"example.htm").write_bytes(page)
            watcher.scan()
            with closing(core.connect(dbpath)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM activity_pages").fetchone()[0],0)
            watcher.scan()
            with closing(core.connect(dbpath)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM activity_pages").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT misses FROM activity_attempts WHERE entry_key='subreddit:other'").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT outcome FROM inbox_results").fetchone()[0],"imported")
            (root/"same-renamed.html").write_bytes(page)
            (root/"invalid.html").write_bytes(b"<html>not a listing</html>")
            watcher.scan()
            watcher.scan()
            with closing(core.connect(dbpath)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM activity_pages").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM inbox_results").fetchone()[0],2)
                self.assertEqual(db.execute("SELECT attempts FROM activity_attempts WHERE entry_key='subreddit:other'").fetchone()[0],1)
            self.assertTrue((root/"example.htm").exists())
if __name__=="__main__": unittest.main()
