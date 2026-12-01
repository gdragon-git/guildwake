"""Loopback broker HTTP boundary and fixed controller/observer RPC handlers."""
import asyncio
import hmac
import json
import re
import time
from .guard import Verdict
from . import game_status, member_evidence, member_requests, member_site
from .model import decode, Fault, StartBlocked, Request, STATES
from .wire import close_writer, http_request, rpc
from .config import current


class BrokerClient:
    def __init__(self, path, token):
        self.path, self.token = path, token

    async def status(self):
        value = await http_request(self.path, self.token, '/v1/status', {})
        if (set(value) != {'amp_available', 'controller', 'state'} or value['amp_available'] is not True
                or type(value['controller']) is not bool or value['state'] not in STATES):
            raise Fault('broker_rejected')
        return value

    async def member(self):
        raw = await http_request(self.path, self.token, '/v2/member', {})
        if raw.pop('sibling_id',None) != member_site.sibling():
            raw['sibling']='hidden'
        return member_evidence.validate_sample(raw)

    async def latest(self, key, actor, payload, game='enshrouded'):
        path = '/v2/latest-run' if payload is not None else '/v2/latest-lookup'
        return await http_request(self.path,self.token,path,{'id':key,'user':actor,**({'game':game} if game!='enshrouded' else {}),**(payload or {})})

    async def member_dry(self, identity, expires, record):
        path = '/v2/dry-record' if record else '/v2/dry-lookup'
        return await http_request(self.path, self.token, path, {'id':identity,'expires':expires})

    async def start(self, identity, user):
        value = await http_request(self.path, self.token, '/v1/start', {'id': identity, 'user': user, 'at': time.time()})
        if value.get('state') == 'blocked':
            raise StartBlocked.parse(value, identity, user)
        if set(value) != {'id', 'code'} or value['id'] != identity or value['code'] not in {'starting', 'already_running'}:
            raise Fault('broker_rejected')
        return value


async def observer_call(path, uid=0):
    # Measure complete IPC age as well as host acquisition age. The observer
    # computes on demand; no cached permissive result is accepted on reconnect.
    began = time.monotonic()
    try:
        value = await rpc(path, {'operation': 'observe'}, uid, timeout=2)
        if set(value) != {'state', 'reason', 'covered', 'selected_active', 'age_ms', 'generation'}:
            return Verdict()
        if (value['state'] not in {'clear', 'busy', 'unknown'}
                or value['reason'] not in {'observed', 'other_activity', 'amp_maintenance', 'observation_failed', 'stale_observation',
                                          'coverage_mismatch', 'unclassified_process', 'observation_changed'}
                or type(value['covered']) is not bool or type(value['selected_active']) is not bool
                or time.monotonic() - began > 2):
            return Verdict()
        if value['reason'] == 'amp_maintenance' and (value['state'] != 'busy' or value['covered'] is not True):
            return Verdict()
        if value['state'] != 'unknown' and (type(value['age_ms']) is not int or not 0 <= value['age_ms'] <= 2000
                or not isinstance(value['generation'], str) or not re.fullmatch('[0-9a-f]{32}', value['generation'])):
            return Verdict()
        return Verdict(**value)
    except Fault:
        return Verdict()


async def observer_handler(collector, message):
    if set(message)=={'operation','game'} and message['operation'] in ('game_facts','recovery_ready'):
        from .update_targets import binding
        game=message['game']
        root=binding(game)[2]
        if message['operation']=='recovery_ready':
            from .member_recovery import ready
            return {'ready':await asyncio.to_thread(ready,game)}
        verdict=await asyncio.to_thread(collector.verdict)
        builds=await asyncio.to_thread(member_evidence.steam_builds,root,game)
        return {'builds':builds,'maintenance':'clear' if verdict.covered and verdict.state=='clear' and not verdict.selected_active else 'unknown'}
    if message == {'operation':'recovery_ready'}:
        from .member_recovery import ready
        return {'ready':await asyncio.to_thread(ready)}
    if message == {'operation': 'member_facts'}:
        def summary(verdict, snapshot):
            if not verdict.covered or verdict.state == 'unknown':
                return 'unknown', 'unknown'
            sibling = member_site.sibling()
            rows = snapshot['rows'].values()
            active = any(row['instances'] == (sibling,) and not row['management'] and row['application_activity'] for row in rows)
            maintenance = any(row.get('maintenance') for row in rows)
            return ('activity' if active else 'idle'), ('active' if maintenance else 'clear')
        stamp = int(time.time())
        value = await asyncio.to_thread(collector.verdict, summary)
        sibling, maintenance = value if isinstance(value, tuple) else ('unknown', 'unknown')
        builds = await asyncio.to_thread(member_evidence.steam_builds, member_site.root())
        return {'at': stamp, 'sibling_id':member_site.sibling(), 'sibling': sibling if member_site.sibling() else 'hidden',
                'maintenance': maintenance, 'builds': builds}
    if message != {'operation': 'observe'}:
        raise Fault('unsupported_command')
    return (await asyncio.to_thread(collector.verdict)).public()


async def controller_handler(controller, message):
    if set(message)=={'operation','request','game','catalog'} and message['operation']=='game_view':
        from .target_views import open_view
        return await open_view(controller,Request.parse(message['request']),message['game'],message['catalog'])
    if set(message)=={'operation','request','verb','ref','game','view'} and message['operation']=='members':
        return await member_requests.handle(controller,Request.parse(message['request']),message['verb'],message['ref'],message['game'],message['view'])
    if set(message) in ({'operation','request','status','ref','catalog'},{'operation','request','status','ref','catalog','game'}) and message['operation']=='latest_decision':
        from .latest_decision import decide
        return await decide(controller,Request.parse(message['request']),message)
    if set(message)=={'operation','request'} and message['operation']=='latest_access':
        req = Request.parse(message['request'])
        req.authorize()
        if req.user != member_site.owner() or req.action != 'status':
            raise Fault('not_authorized')
        return await http_request(controller.broker.path,controller.broker.token,'/v2/latest-access',{})
    if set(message)=={'operation','request','catalog'} and message['operation']=='member_catalog':
        from .member_catalog import compare
        request=Request.parse(message['request'])
        request.authorize()
        job=controller.store.get(request.id)
        sample=controller.member_sample
        if (request.action!='status' or not member_site.use_catalog() or not job or job['action']!='status'
                or job['user']!=request.user or job['state']!='complete' or not sample
                or not 0 <= time.time()-sample['at'] <= 10):
            raise Fault('request_expired')
        evidence=compare(sample['builds'],message['catalog'],int(time.time()))
        if evidence and 'catalog_build' in evidence:
            controller.member_catalog=message['catalog']
        else:
            controller.member_catalog=None
        return {'builds':evidence}
    if set(message)=={'operation','request','verb','ref'} and message['operation']=='members':
        return await member_requests.handle(controller, Request.parse(message['request']), message['verb'], message['ref'])
    if set(message) not in ({'operation', 'request'}, {'operation', 'request', 'job'}):
        raise Fault('invalid_request')
    request = Request.parse(message['request'])
    if message['operation'] == 'submit' and set(message) == {'operation', 'request'}:
        return await controller.submit(request)
    if message['operation'] == 'progress' and set(message) == {'operation', 'request', 'job'}:
        return await controller.progress(request, message['job'])
    raise Fault('unsupported_command')


async def broker_http(broker, token, host='127.0.0.1', port=18081):
    slots = asyncio.Semaphore(8)
    async def connection(reader, writer):
        ok = True
        try:
            async with asyncio.timeout(30), slots:
                head = await reader.readuntil(b'\r\n\r\n')
                if len(head) > 4096:
                    raise Fault('invalid_request')
                lines = head.decode('ascii').split('\r\n')
                method, path, version = lines[0].split(' ')
                if method != 'POST' or version != 'HTTP/1.1' or path not in {'/v1/status', '/v1/start', '/v2/member', '/v2/dry-record', '/v2/dry-lookup', '/v2/latest-access', '/v2/latest-run', '/v2/latest-lookup', '/v2/game-facts'}:
                    raise Fault('unsupported_command')
                headers = {}
                for line in lines[1:]:
                    if not line:
                        continue
                    name, value = line.split(':', 1)
                    name = name.lower()
                    if name in headers:
                        raise Fault('invalid_request')
                    headers[name] = value.strip()
                if not hmac.compare_digest(headers.get('authorization', ''), 'Bearer ' + token):
                    raise Fault('not_authorized')
                if not hmac.compare_digest(headers.get('x-profile-sha256', ''), current().fingerprint):
                    raise Fault('not_authorized')
                if ('transfer-encoding' in headers or not headers.get('content-length', '').isdigit()
                        or int(headers['content-length']) > 4096 or headers.get('content-type') != 'application/json'):
                    raise Fault('invalid_request')
                body = decode(await reader.readexactly(int(headers['content-length'])))
                if path == '/v1/status' and body == {}:
                    value = await broker.status()
                elif path == '/v2/member' and body == {}:
                    metric_reader = broker.backend.member_metric
                    facts, metric = await asyncio.gather(
                        rpc('/run/discord-amp-observer/observer.sock', {'operation':'member_facts'}, 0, timeout=2),
                        asyncio.to_thread(metric_reader), return_exceptions=True)
                    if not isinstance(facts, dict):
                        facts = {'at':int(time.time()),'sibling_id':member_site.sibling(),'sibling':'unknown' if member_site.sibling() else 'hidden',
                                 'maintenance':'unknown','builds':None}
                    state, players = metric if isinstance(metric,tuple) else ('unknown',None)
                    value = {**facts,'players':players,'amp_state':state}
                elif path=='/v2/game-facts' and set(body)=={'game','access'} and type(body['access']) is bool:
                    from .latest_host import facts,check_access
                    from .update_targets import binding
                    game=body['game']
                    binding(game)
                    try:
                        builds = (await facts(game))["builds"]
                    except Fault:
                        builds = None
                    value = {"game": game, "builds": builds}
                    if body['access']:
                        value['access']=await check_access(broker,game)
                    status = await game_status.sample(broker, game)
                    # Preserve the legacy observer label for older Controllers.
                    value["state"] = "no game activity observed" if status["state"] == "no_activity" else status["state"]
                    value["state_at"] = status["at"]
                elif path == '/v2/latest-access' and body == {}:
                    from .latest_host import check_access
                    value = {'access':await check_access(broker)}
                elif path in ('/v2/latest-run','/v2/latest-lookup'):
                    from .latest_host import run
                    value = await run(broker,body,path=='/v2/latest-run')
                elif path in ('/v2/dry-record','/v2/dry-lookup'):
                    value = member_requests.dry_receipt(broker.store, body, path == '/v2/dry-record')
                elif (path == '/v1/start' and set(body) == {'id', 'user', 'at'}
                      and type(body['at']) in {int, float} and abs(time.time() - body['at']) <= 60):
                    value = await broker.start(body['id'], body['user'])
                else:
                    raise Fault('invalid_request')
        except Exception as exc:
            ok = False
            value = exc.public() if isinstance(exc, StartBlocked) else {'error': exc.code if isinstance(exc, Fault) else 'request_failed'}
        try:
            raw = json.dumps(value, separators=(',', ':')).encode()
            # Authenticated structured error codes share 200 framing; secrets or
            # API error text are never included. Malformed/unauthenticated input
            # receives only a generic HTTP failure and a closed connection.
            status = '400 Bad Request' if not ok and value.get('error') in {'not_authorized', 'invalid_request', 'unsupported_command'} else '200 OK'
            writer.write(f'HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {len(raw)}\r\nConnection: close\r\n\r\n'.encode() + raw)
            await writer.drain()
        except OSError:
            pass
        finally:
            await close_writer(writer)
    return await asyncio.start_server(connection, host, port, limit=8192)
