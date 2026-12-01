"""One stopped-game update attempt for the selected Windows public-branch server."""
import asyncio
import time

from . import member_site as site
from .member_catalog import compare
from .model import Fault, job_id
from .wire import rpc

SOCKET = '/run/discord-amp-observer/observer.sock'
ACTIVE = ('dispatching', 'updating', 'uncertain')


def table(store):
    store.db.execute('CREATE TABLE IF NOT EXISTS latest_attempts (id TEXT PRIMARY KEY, floor INTEGER NOT NULL, state TEXT NOT NULL, stamp INTEGER NOT NULL)')


def busy(store):
    table(store)
    return bool(store.db.execute("SELECT 1 FROM latest_attempts WHERE state IN ('dispatching','updating','uncertain') LIMIT 1").fetchone())


def save(store, key, minimum, state):
    with store.transaction():
        table(store)
        store.db.execute('INSERT INTO latest_attempts VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state',
                         (key, minimum, state, int(store.clock())))
    return {'state': state}


async def facts():
    return await rpc(SOCKET, {'operation':'member_facts'}, 0, timeout=2)


async def check_access(broker):
    if not broker.enabled():
        return 'disabled'
    if not await asyncio.to_thread(broker.backend.update_permission):
        return 'permission_required'
    return 'available'


async def run(broker, body, send):
    keys = {'id', 'user'} | ({'expires','catalog'} if send else set())
    if set(body) != keys or not job_id(body['id']) or body['user'] != site.owner():
        raise Fault('not_authorized')
    key, store = body['id'], broker.store
    async with broker.lock:
        table(store)
        previous = store.db.execute('SELECT floor,state,stamp FROM latest_attempts WHERE id=?',(key,)).fetchone()
        if previous:
            floor, state, stamp = previous
            if state in ACTIVE:
                observed = await facts()
                build = (observed.get('builds') or {}).get('installed', 0)
                status = await broker.status()
                guard = await broker.observe()
                if (floor > 0 and build >= floor and status['state']=='stopped' and guard.covered
                        and guard.state=='clear' and not guard.selected_active and observed['maintenance']=='clear'):
                    return save(store,key,floor,'updated')
                if store.clock()-stamp > 600:
                    return save(store,key,floor,'uncertain')
            return {'state':state}
        if not send:
            return {'state':'uncertain'}
        def valid_time():
            return type(body['expires']) is int and 0 < body['expires']-store.clock() <= 301
        if not valid_time():
            return save(store,key,0,'expired')
        if busy(store) or store.unresolved():
            return save(store,key,0,'busy')
        access = await check_access(broker)
        if access != 'available':
            return save(store,key,0,access)
        observed = await facts()
        builds = compare(observed['builds'], body['catalog'], int(store.clock()))
        if not builds or 'catalog_build' not in builds:
            return save(store,key,0,'evidence_unavailable')
        if not builds['candidate']:
            return save(store,key,0,'current')
        minimum = builds['catalog_build']
        if (await broker.status())['state'] != 'stopped':
            return save(store,key,minimum,'game_active')
        recovery = await rpc(SOCKET, {'operation':'recovery_ready'}, 0, timeout=5)
        if recovery != {'ready':True}:
            return save(store,key,minimum,'backup_required')
        status = await broker.status()
        began = broker.now()
        guard = await broker.observe()
        if status['state'] != 'stopped' or not status['controller'] or guard.selected_active:
            return save(store,key,minimum,'game_active')
        if not guard.covered or guard.state != 'clear' or guard.age_ms is None:
            return save(store,key,minimum,'busy')
        # The adapter invokes this synchronously after login, immediately before HTTP.
        called = False
        def permit():
            nonlocal called
            if not broker.enabled() or not valid_time() or guard.age_ms/1000 + broker.now()-began > 2:
                raise Fault('update_guard_changed')
            called = True
        save(store,key,minimum,'dispatching')
        try:
            await broker.backend.update_application(permit)
        except (Fault,OSError,TimeoutError):
            return save(store,key,minimum,'uncertain' if called else 'busy')
        return save(store,key,minimum,'updating')
