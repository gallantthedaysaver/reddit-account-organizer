"""Watch only an explicitly configured local directory for user-saved HTML.
No browser automation, external requests, moves, or deletes.
"""
import hashlib
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from . import core

class Inbox:
    def __init__(self, root, db_path, interval=4):
        self.root=Path(root)
        self.db_path=db_path
        self.interval=interval
        self.seen={}
        self.stop_event=threading.Event()
        self.thread=threading.Thread(target=self.run,daemon=True,name="activity-inbox")

    def start(self):
        self.thread.start()

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.scan()
            except (OSError,sqlite3.Error):
                pass
            self.stop_event.wait(self.interval)

    def scan(self):
        current=set()
        for file in sorted(self.root.iterdir(),key=lambda p:p.name.casefold()):
            if file.suffix.lower() not in (".html",".htm") or file.is_symlink() or not file.is_file():
                continue
            try:
                st=file.stat()
                sig=(st.st_size,st.st_mtime_ns)
                current.add(file)
                previous=self.seen.get(file)
                if not previous or previous[0]!=sig:
                    self.seen[file]=(sig,False)
                    continue
                if previous[1]:
                    continue
                # Require a stable size and mtime over two scans and do not read oversized files.
                if sig[0]>core.MAX_UPLOAD:
                    self.seen[file]=(sig,True)
                    continue
                with file.open("rb") as f:
                    data=f.read(core.MAX_UPLOAD+1)
                after=file.stat()
                if (after.st_size,after.st_mtime_ns)!=sig or len(data)!=sig[0]:
                    continue
                digest=hashlib.sha256(data).hexdigest()
                with closing(core.connect(self.db_path)) as db:
                    if db.execute("SELECT 1 FROM inbox_results WHERE digest=?",(digest,)).fetchone():
                        self.seen[file]=(sig,True)
                        continue
                    try:
                        result=core.import_activity(db,data)
                        if result.get("duplicate"):
                            outcome,detail="duplicate","Already imported"
                        else:
                            outcome,detail="imported",f'{result["records"]} observed; {result["not_visible"]} not visible'
                    except (ValueError,TypeError,AttributeError,UnicodeError,OverflowError):
                        outcome,detail="skipped","Not a supported New listing, or no requested community matches the inventory"
                    with db:
                        db.execute("INSERT OR IGNORE INTO inbox_results VALUES(?,?,?,?,?)",
                                   (digest,file.name[:250],core.now(),outcome,detail))
                    self.seen[file]=(sig,True)
            except (OSError,sqlite3.Error):
                continue
        self.seen={k:v for k,v in self.seen.items() if k in current}
