"""Owner decisions bind the displayed stopped-game plan to the configured release channel."""
import uuid

from . import member_requests as requests
from . import member_site as site
from .model import Fault, job_id

ACTIVE = ('approved', 'dispatching', 'updating', 'uncertain')
RESULTS = set(ACTIVE) | {'disabled','permission_required','busy','backup_required','game_active',
                         'evidence_unavailable','current','updated','expired'}


def busy(store):
    return bool(store.db.execute("SELECT 1 FROM member_updates WHERE candidate!='simulation' AND state IN ('approved','dispatching','updating','uncertain') LIMIT 1").fetchone())


async def recover(control, key, actor, payload):
    try:
        reply = await control.broker.latest(key,actor,payload)
        state = reply.get('state')
        if state not in RESULTS:
            state = 'uncertain'
    except (Fault,OSError,TimeoutError):
        state = 'uncertain'
    with control.store.transaction():
        db = control.store.db
        db.execute("UPDATE member_updates SET state=? WHERE id=? AND state IN ('approved','dispatching','updating','uncertain')",(state,key))
        return {'item': requests.project(db.execute('SELECT * FROM member_updates WHERE id=?',(key,)).fetchone())}


async def decide(control, req, message):
    req.authorize()
    if (req.user != site.owner() or req.action != 'status' or not job_id(message['status'])
            or (message['ref'] and not job_id(message['ref']))):
        raise Fault('not_authorized')
    store = control.store
    db = store.db
    context = store.get(message['status'])
    now = int(store.clock())
    if (not context or context['user'] != req.user or context['action'] != 'status'
            or context['state'] != 'complete' or not 0 <= store.clock()-context['created'] < 300):
        raise Fault('request_expired')
    expiry = int(context['created'])+300
    catalog = message['catalog']
    from .member_catalog import compare
    if 'catalog_build' not in (compare({'installed':1,'candidate':None,'source_at':0},catalog,now) or {}):
        raise Fault('request_expired')
    async with control.lock:
        with store.transaction():
            requests.expired(store,now)
            db.execute('CREATE TABLE IF NOT EXISTS latest_clicks (status TEXT PRIMARY KEY, job TEXT NOT NULL)')
            db.execute('DELETE FROM latest_clicks WHERE status NOT IN (SELECT id FROM jobs)')
            key = message['ref']
            if not key:
                old = db.execute('SELECT job FROM latest_clicks WHERE status=?',(context['id'],)).fetchone()
                pending = db.execute("SELECT id FROM member_updates WHERE candidate!='simulation' AND state IN ('pending','approved','dispatching','updating','uncertain') ORDER BY seen,id LIMIT 1").fetchone()
                key = old[0] if old else pending[0] if pending else str(uuid.uuid4())
                if not old and not pending:
                    db.execute('INSERT INTO member_updates VALUES(?,?,?,?,?,?,?,?,?)',
                               (key,'latest','channel',now,now+7*86400,'pending','none','catalog',catalog['published']))
                db.execute('INSERT OR IGNORE INTO latest_clicks VALUES(?,?)',(context['id'],key))
            if message['ref']:
                db.execute('INSERT OR IGNORE INTO latest_clicks VALUES(?,?)',(context['id'],key))
            row = db.execute('SELECT * FROM member_updates WHERE id=?',(key,)).fetchone()
            if not row or row[1]==requests.DRY:
                raise Fault('invalid_request')
            if row[5] != 'pending':
                return {'item':requests.project(row)}
            if not control.enabled() or control.running or store.unresolved() or busy(store):
                raise Fault('review_required')
            db.execute("UPDATE member_updates SET state='approved' WHERE id=?",(key,))
        return await recover(control,key,req.user,{'expires':expiry,'catalog':catalog})
