"""Owner review, member lookup and a fixed, non-game dry run."""
import time
import uuid

from .member_catalog import compare
from .model import Fault, job_id
from . import member_site as site
from . import update_targets as targets

TABLES = (
    'CREATE TABLE IF NOT EXISTS member_updates (id TEXT PRIMARY KEY, candidate TEXT NOT NULL, installed TEXT NOT NULL, seen INTEGER NOT NULL, expires INTEGER NOT NULL, state TEXT NOT NULL, notice TEXT NOT NULL, source TEXT NOT NULL, published INTEGER NOT NULL)',
    'CREATE TABLE IF NOT EXISTS member_followers (job TEXT NOT NULL, actor TEXT NOT NULL, PRIMARY KEY(job,actor))',
)
DRY = 'simulation'


def setup(store):
    with store.transaction():
        for sql in TABLES:
            store.db.execute(sql)
        db=store.db
        if 'game' not in {r[1] for r in db.execute('PRAGMA table_info(member_updates)')}:
            db.execute("ALTER TABLE member_updates ADD COLUMN game TEXT NOT NULL DEFAULT 'enshrouded'")
        db.execute("DROP INDEX IF EXISTS member_one_pending")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS member_game_pending ON member_updates(game,candidate,installed) WHERE state='pending'")
        db.execute("CREATE TABLE IF NOT EXISTS game_views (id TEXT PRIMARY KEY,game TEXT,actor TEXT,stamp INTEGER,installed INTEGER,candidate INTEGER)")
        # Older versions keyed requests by observed builds. Preserve lookup and followers.
        pending = store.db.execute("SELECT id FROM member_updates WHERE game='enshrouded' AND candidate!='simulation' AND state='pending' ORDER BY seen,id").fetchall()
        if len(pending)>1:
            for (old,) in pending[1:]:
                store.db.execute('INSERT OR IGNORE INTO member_followers SELECT ?,actor FROM member_followers WHERE job=?',(pending[0][0],old))
                store.db.execute("UPDATE member_updates SET state='joined' WHERE id=?",(old,))


def expired(store, now):
    store.db.execute("UPDATE member_updates SET state='expired' WHERE state='pending' AND expires<=?", (now,))
    store.db.execute("DELETE FROM member_updates WHERE expires<? AND state IN ('declined','expired','simulated')",(now-30*86400,))
    store.db.execute('DELETE FROM member_followers WHERE NOT EXISTS (SELECT 1 FROM member_updates u WHERE u.id=job)')


def project(row):
    return dict(zip(('id','candidate','installed','seen','expires','state','notice','source','published','game'),row))


async def handle(control, req, verb, ref, game='enshrouded', view=''):
    req.authorize()
    if req.action != 'status' or not isinstance(verb,str) or not isinstance(ref,str) or len(ref)>100:
        raise Fault('invalid_request')
    owner = req.user == site.owner()
    if verb not in ('list','request','preview','approve','decline','lookup','notice_sent','notice_failed','notice_uncertain'):
        raise Fault('invalid_request')
    if verb in ('preview','approve','decline') and not owner:
        raise Fault('not_authorized')
    store = control.store
    db = store.db
    now = int(store.clock())
    if verb == 'list' and ref and (not ref.isascii() or not ref.isdecimal() or len(ref)>7):
        raise Fault('invalid_request')
    if verb=='preview' and ref:
        raise Fault('invalid_request')
    evidence = None
    if game!=targets.PRIMARY:
        from .target_views import read
        targets.binding(game)
        stamp,installed,candidate=read(control,req,view,game)
        if verb=='preview':
            raise Fault('invalid_request')
        if verb=='request':
            if ref!='latest' or not candidate:
                raise Fault('request_expired')
            evidence=True
            b={'candidate':candidate,'installed':installed,'source_at':stamp,'catalog_build':candidate}
    if verb == 'request' and game==targets.PRIMARY:
        # Lookup by the exact evidence shown. The controller rechecks its age.
        evidence = getattr(control,'member_sample',None)
        if not evidence or not 0 <= now-evidence['at'] <= 10:
            try:
                evidence=await control.broker.member()
            except (Fault,OSError,TimeoutError):
                raise Fault('request_expired') from None
            now=int(store.clock())
        if not evidence or not 0 <= now-evidence['at'] <= 10:
            raise Fault('request_expired')
        b = compare(evidence['builds'], getattr(control,'member_catalog',None), now)
        if not b or not b['candidate'] or ref not in ('latest',f'{b["installed"]}/{b["candidate"]}') or not 0 <= now-b['source_at'] <= 300:
            raise Fault('request_expired')
    with store.transaction():
        expired(store,now)
        if verb == 'list':
            offset=int(ref or 0)
            if owner:
                rows=db.execute("SELECT * FROM member_updates WHERE game=? ORDER BY CASE WHEN state IN ('pending','approved','uncertain') THEN 0 ELSE 1 END,seen DESC,id LIMIT 9 OFFSET ?",(game,offset))
            else:
                rows=db.execute('SELECT u.* FROM member_updates u JOIN member_followers f ON u.id=f.job WHERE f.actor=? AND u.game=? ORDER BY u.seen DESC,u.id LIMIT 9 OFFSET ?',(req.user,game,offset))
            items=[project(row) for row in rows]
            return {'items':items[:8],'next':str(offset+8) if len(items)>8 else ''}
        if verb in ('request','preview'):
            candidate, installed, seen = (str(b['candidate']),str(b['installed']),b['source_at']) if evidence else (DRY,'fixture',now)
            if evidence:
                row=db.execute("SELECT * FROM member_updates WHERE game=? AND candidate!='simulation' AND state IN ('pending','approved','dispatching','updating','uncertain') ORDER BY seen,id LIMIT 1",(game,)).fetchone()
            else:
                row=db.execute("SELECT * FROM member_updates WHERE candidate=? AND installed=? AND state='pending'",(candidate,installed)).fetchone()
            if row is None and evidence:
                row=db.execute("SELECT * FROM member_updates WHERE game=? AND candidate=? AND installed=? AND state='declined' AND expires>? ORDER BY seen DESC LIMIT 1",(game,candidate,installed,now)).fetchone()
            notify=False
            if not row:
                identity=str(uuid.uuid4())
                notify=verb=='request' and not owner
                source='simulation' if not evidence else 'catalog' if 'catalog_build' in b else 'manifest'
                published=b.get('published',seen) if evidence else seen
                expiry = seen + (7*86400 if evidence else 300)
                db.execute('INSERT INTO member_updates VALUES(?,?,?,?,?,?,?,?,?,?)',(identity,candidate,installed,seen,expiry,'pending','attempted' if notify else 'none',source,published,game))
                row=db.execute('SELECT * FROM member_updates WHERE id=?',(identity,)).fetchone()
            db.execute('INSERT OR IGNORE INTO member_followers VALUES(?,?)',(row[0],req.user))
            return {'item':project(row),'notify':notify}
        if not job_id(ref):
            raise Fault('invalid_request')
        row=db.execute('SELECT * FROM member_updates WHERE id=?',(ref,)).fetchone()
        follower=db.execute('SELECT 1 FROM member_followers WHERE job=? AND actor=?',(ref,req.user)).fetchone()
        if not row or row[9]!=game or not (owner or follower):
            raise Fault('not_authorized')
        if verb.startswith('notice_'):
            db.execute("UPDATE member_updates SET notice=? WHERE id=? AND notice='attempted'",(verb[7:],ref))
        elif verb=='decline' and row[5]=='pending':
            db.execute("UPDATE member_updates SET state='declined' WHERE id=?",(ref,))
        elif verb=='approve':
            if row[1]!=DRY:
                raise Fault('unqualified_update')
            if row[5]=='pending':
                db.execute("UPDATE member_updates SET state='approved' WHERE id=?",(ref,))
                dispatch=True
            else:
                dispatch=False
        row=db.execute('SELECT * FROM member_updates WHERE id=?',(ref,)).fetchone()
    if row[1]==DRY and row[5] in ('approved','uncertain') and verb in ('approve','lookup'):
        send = verb=='approve' and dispatch
        try:
            result=await control.broker.member_dry(ref,row[4],send)
            state='simulated' if result=={'recorded':True} else 'uncertain'
        except (Fault,OSError,TimeoutError):
            state='uncertain'
        with store.transaction():
            db.execute("UPDATE member_updates SET state=? WHERE id=? AND state IN ('approved','uncertain')",(state,ref))
            row=db.execute('SELECT * FROM member_updates WHERE id=?',(ref,)).fetchone()
    if verb=='lookup' and row[1]!=DRY and row[5] in ('approved','dispatching','updating','uncertain'):
        from .latest_decision import recover
        return await recover(control,ref,site.owner(),None,game)
    return {'item':project(row)}


def dry_receipt(store, data, record):
    # This endpoint has no reference to AMP, wake, backup or service operations.
    if (set(data)!={'id','expires'} or not job_id(data['id']) or type(data['expires']) is not int
            or (record and not 0 < data['expires']-time.time() <= 301)):
        raise Fault('request_expired')
    with store.transaction():
        db=store.db
        db.execute('CREATE TABLE IF NOT EXISTS member_dry_receipts(id TEXT PRIMARY KEY, expires INTEGER NOT NULL)')
        db.execute('DELETE FROM member_dry_receipts WHERE expires<?',(time.time()-31*86400,))
        if record:
            db.execute('INSERT OR IGNORE INTO member_dry_receipts VALUES(?,?)',(data['id'],data['expires']))
        return {'recorded':bool(db.execute('SELECT 1 FROM member_dry_receipts WHERE id=? AND expires=?',(data['id'],data['expires'])).fetchone())}
