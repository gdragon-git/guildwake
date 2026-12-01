"""One stopped-game update attempt for the selected Windows public-branch server."""
import asyncio
import time

from . import member_site as site
from . import update_targets as targets
from .member_catalog import compare
from .model import Fault, job_id
from .wire import rpc

SOCKET = '/run/discord-amp-observer/observer.sock'
ACTIVE = ('dispatching', 'updating', 'uncertain')


def table(store):
    store.db.execute('CREATE TABLE IF NOT EXISTS latest_attempts (id TEXT PRIMARY KEY, floor INTEGER NOT NULL, state TEXT NOT NULL, stamp INTEGER NOT NULL)')


    if 'game' not in {r[1] for r in store.db.execute('PRAGMA table_info(latest_attempts)')}:
        store.db.execute("ALTER TABLE latest_attempts ADD COLUMN game TEXT NOT NULL DEFAULT 'enshrouded'")


def busy(store):
    table(store)
    return bool(store.db.execute("SELECT 1 FROM latest_attempts WHERE state IN ('dispatching','updating','uncertain') LIMIT 1").fetchone())


def save(store, key, minimum, state, game='enshrouded'):
    with store.transaction():
        table(store)
        store.db.execute('INSERT INTO latest_attempts VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state',
                         (key, minimum, state, int(store.clock()),game))
    return {'state': state}


async def facts(game='enshrouded'):
    if game!='enshrouded':
        return await rpc(SOCKET,{'operation':'game_facts','game':game},0,timeout=3)
    return await rpc(SOCKET, {'operation':'member_facts'}, 0, timeout=2)


async def check_access(broker, game='enshrouded'):
    if not broker.enabled():
        return 'disabled'
    try:
        allowed=await asyncio.to_thread(broker.backend.update_permission,*(() if game==targets.PRIMARY else (game,)))
    except Fault as exc:
        return 'instance_access_required' if exc.code=='amp_authentication_failed' else 'evidence_unavailable'
    if not allowed:
        return 'permission_required'
    return 'available'


async def status_for(broker,game):
    if game==targets.PRIMARY:
        return await broker.status()
    return {'controller':True,'state':await asyncio.to_thread(broker.backend.game_status,game)}


async def run(broker, body, send):
    game=body.get('game',targets.PRIMARY)
    if game!=targets.PRIMARY:targets.binding(game)
    args=() if game==targets.PRIMARY else (game,)
    keys = ({'game'} if 'game' in body else set()) | {'id', 'user'} | ({'expires','catalog'} if send else set())
    if set(body) != keys or not job_id(body['id']) or body['user'] != site.owner():
        raise Fault('not_authorized')
    key, store = body['id'], broker.store
    def record(minimum,state):
        return save(store,key,minimum,state,game)
    async with broker.lock:
        table(store)
        previous = store.db.execute('SELECT floor,state,stamp,game FROM latest_attempts WHERE id=?',(key,)).fetchone()
        if previous:
            floor, state, stamp, recorded_game = previous
            if recorded_game!=game:raise Fault('invalid_request')
            if state in ACTIVE:
                observed = await facts(*args)
                build = (observed.get('builds') or {}).get('installed', 0)
                status = await status_for(broker,game)
                guard = await broker.observe()
                if (floor > 0 and build >= floor and status['state']=='stopped' and guard.covered
                        and guard.state=='clear' and not guard.selected_active and observed['maintenance']=='clear'):
                    return record(floor,'updated')
                if store.clock()-stamp > 600:
                    return record(floor,'uncertain')
            return {'state':state}
        if not send:
            return {'state':'uncertain'}
        def valid_time():
            return type(body['expires']) is int and 0 < body['expires']-store.clock() <= 301
        if not valid_time():
            return record(0,'expired')
        if busy(store) or store.unresolved():
            return record(0,'busy')
        access = await check_access(broker,*args)
        if access != 'available':
            return record(0,access)
        observed = await facts(*args)
        catalog=targets.catalogue(game,body['catalog']) if args else body['catalog']
        builds = compare(observed['builds'], catalog, int(store.clock()))
        if not builds or 'catalog_build' not in builds:
            return record(0,'evidence_unavailable')
        if not builds['candidate']:
            return record(0,'current')
        minimum = builds['catalog_build']
        if (await status_for(broker,game))['state'] != 'stopped':
            return record(minimum,'game_active')
        recovery = await rpc(SOCKET, {'operation':'recovery_ready',**({'game':game} if args else {})}, 0, timeout=8)
        if recovery != {'ready':True}:
            return record(minimum,'backup_required')
        status = await status_for(broker,game)
        began = broker.now()
        guard = await broker.observe()
        if status['state'] != 'stopped' or not status['controller'] or guard.selected_active:
            return record(minimum,'game_active')
        if not guard.covered or guard.state != 'clear' or guard.age_ms is None:
            return record(minimum,'busy')
        # The adapter invokes this synchronously after login, immediately before HTTP.
        called = False
        def permit():
            nonlocal called
            if not broker.enabled() or not valid_time() or guard.age_ms/1000 + broker.now()-began > 2:
                raise Fault('update_guard_changed')
            called = True
        record(minimum,'dispatching')
        try:
            await broker.backend.update_application(permit,*args)
        except (Fault,OSError,TimeoutError):
            return record(minimum,'uncertain' if called else 'busy')
        return record(minimum,'updating')
