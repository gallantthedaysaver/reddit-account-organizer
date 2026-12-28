import io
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
if __name__=="__main__": unittest.main()
