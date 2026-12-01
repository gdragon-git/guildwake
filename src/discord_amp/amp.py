"""AMP adapter with fixed routes, bearer authentication, and bounded responses."""
from .config import current
import asyncio
import json
import threading
import urllib.error
import urllib.request
from .model import Fault

READ = {("ADSModule", "GetInstanceStatuses"), ("Core", "GetStatus"), ("Core", "CurrentSessionHasPermission")}
ALLOWED = READ | {("Core", "UpdateApplication"), ("Core", "Login"), ("Core", "Logout"), ("Core", "Start"), ("ADSModule", "StartInstance")}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def update_routes():
    from .member_site import update_instances
    from .update_targets import route
    return {route(game) for game in update_instances()}


class Session:
    def __init__(self, suffix, password):
        if suffix not in {"", current().child_route} | update_routes():
            raise Fault("invalid_request")
        self.base, self.password, self.token = current().amp_origin + suffix, password, ""
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def call(self, module, method, body, authorize=None):
        if (module, method) not in ALLOWED:
            raise Fault("unsupported_command")
        if method == "StartInstance" and (self.base != current().amp_origin or body != {"InstanceName": (current().selected)}):
            raise Fault("unsupported_command")
        update_bases={current().amp_origin + r for r in update_routes() | {current().child_route}}
        if method == "UpdateApplication" and (self.base not in update_bases or body != {}):
            raise Fault("unsupported_command")
        if method == "CurrentSessionHasPermission" and (self.base not in update_bases or body != {"PermissionNode":"Core.AppManagement.UpdateApplication"}):
            raise Fault("unsupported_command")
        if method == "Start" and (self.base != current().amp_origin + current().child_route or body != {}):
            raise Fault("unsupported_command")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        request = urllib.request.Request(self.base + "/API/" + module + "/" + method,
                                         json.dumps(body).encode(), headers, method="POST")
        try:
            if method in {"StartInstance", "Start", "UpdateApplication"}:
                if authorize is None:
                    raise Fault("guard_unknown")
                authorize()
            with self.opener.open(request, timeout=8) as reply:
                raw = reply.read(2 * 1024 * 1024 + 1)
                if len(raw) > 2 * 1024 * 1024:
                    raise Fault("amp_unknown")
                value = json.loads(raw)
                auth = reply.headers.get("Authorization", "")
                if auth.startswith("Bearer "):
                    self.token = auth[7:]
                if isinstance(value, dict):
                    # AMP also reports an invalid session in an HTTP-200 body.
                    # Let read() refresh once; mutation callers never retry.
                    if value.get("Title") == "Unauthorized Access":
                        self.token = ""
                        raise Fault("amp_authentication_failed")
                    if "Error" in value:
                        raise Fault("amp_unknown")
                return value
        except urllib.error.HTTPError:
            self.token = ""
            raise Fault("amp_authentication_failed") from None
        except (OSError, urllib.error.URLError):
            raise Fault("amp_unavailable") from None
        except (ValueError, UnicodeError):
            raise Fault("amp_unknown") from None

    def login(self):
        if self.token:
            return
        value = self.call("Core", "Login", {"username": current().amp_username, "password": self.password, "token": "", "rememberMe": False})
        if not isinstance(value, dict) or value.get("success") is not True:
            raise Fault("amp_authentication_failed")
        self.token = self.token or value.get("sessionID", "")
        if not isinstance(self.token, str) or not self.token or any(c in self.token for c in "\r\n"):
            self.token = ""
            raise Fault("amp_authentication_failed")

    def read(self, module, method, body=None):
        if (module, method) not in READ:
            raise Fault("unsupported_command")
        body = {} if body is None else body
        self.login()
        try:
            return self.call(module, method, body)
        except Fault as exc:
            if exc.code != "amp_authentication_failed":
                raise
            # A single session refresh for a read is safe. Start calls are never
            # retried, including after an authentication/transport error.
            self.token = ""
            self.login()
            return self.call(module, method, body)


class AMP:
    def __init__(self, password):
        self.ads = Session("", password)
        self.child = Session(current().child_route, password)
        self.lock = threading.Lock()
        self.extra_sessions = {}

    def _controller_states(self):
        rows = self.ads.read("ADSModule", "GetInstanceStatuses")
        expected = {data[0] for data in current().instances.values()}
        if not isinstance(rows, list) or len(rows) != len(expected):
            raise Fault("amp_unknown")
        states = {}
        for row in rows:
            if (not isinstance(row, dict) or set(row) != {"InstanceID", "Running"}
                    or not isinstance(row["InstanceID"], str)
                    or row["InstanceID"] not in expected or row["InstanceID"] in states
                    or type(row["Running"]) is not bool):
                raise Fault("amp_unknown")
            states[row["InstanceID"]] = row["Running"]
        return states

    def _status(self):
        with self.lock:
            if not self._controller_states()[current().selected_id]:
                self.child.token = ""
                return {"controller": False, "state": "controller_stopped"}
            status = self.child.read("Core", "GetStatus")
            state = status.get("State") if isinstance(status, dict) else None
            if type(state) is not int:
                raise Fault("amp_unknown")
            return {"controller": True, "state": {0: "stopped", 5: "starting", 7: "starting", 10: "starting", 20: "ready", 30: "starting"}.get(state, "unknown")}

    def member_metric(self):
        with self.lock:
            data = self.child.read('Core','GetStatus')
            if not isinstance(data,dict) or type(data.get('State')) is not int:
                return 'unknown',None
            state = {20:'ready',0:'stopped'}.get(data['State'],'unknown')
            users = (data.get('Metrics') or {}).get('Active Users') or {}
            value, capacity = users.get('RawValue'), users.get('MaxValue')
            if (state != 'ready' or type(value) is not int or type(capacity) is not int
                    or not 0 <= value <= capacity <= 10000):
                return state,None
            return state,value

    async def status(self):
        return await asyncio.to_thread(self._status)

    def _start(self, child, permit_send):
        with self.lock:
            session = self.ads if child else self.child
            session.login()
            value = session.call("ADSModule" if child else "Core", "StartInstance" if child else "Start", {"InstanceName": (current().selected)} if child else {}, authorize=permit_send)
            if not isinstance(value, dict) or value.get("Status") is not True:
                raise Fault("amp_unknown")

    async def start_child(self, permit_send):
        await asyncio.to_thread(self._start, True, permit_send)

    async def start_application(self, permit_send):
        await asyncio.to_thread(self._start, False, permit_send)

    def update_session(self, game):
        from .update_targets import route
        if game=='enshrouded':
            return self.child
        if game not in self.extra_sessions:
            self.extra_sessions[game]=Session(route(game),self.child.password)
        return self.extra_sessions[game]

    def game_status(self,game):
        with self.lock:
            value=self.update_session(game).read('Core','GetStatus')
            state=value.get('State') if isinstance(value,dict) else None
            return {0:'stopped',20:'ready'}.get(state,'unknown') if type(state) is int else 'unknown'

    def application_status(self, game):
        """Read an enrolled game's current application state for display."""
        from .game_status import AMP_STATES
        from .update_targets import PRIMARY, binding

        instance = current().selected_id if game == PRIMARY else binding(game)[1]
        with self.lock:
            session = self.update_session(game)
            if not self._controller_states()[instance]:
                session.token = ""
                return "controller_stopped"
            data = session.read("Core", "GetStatus")
        state = data.get("State") if isinstance(data, dict) else None
        return AMP_STATES.get(state, "unverified") if type(state) is int else "unverified"

    def update_permission(self, game='enshrouded'):
        with self.lock:
            session = self.update_session(game)
            return session.read('Core', 'CurrentSessionHasPermission',
                                {'PermissionNode': 'Core.AppManagement.UpdateApplication'}) is True

    def _update_application(self, permit, game='enshrouded'):
        with self.lock:
            session=self.update_session(game)
            session.login()
            reply = session.call('Core','UpdateApplication',{},authorize=permit)
            if not isinstance(reply,dict) or reply.get('Status') is not True:
                raise Fault('amp_unknown')

    async def update_application(self, permit, game='enshrouded'):
        await asyncio.to_thread(self._update_application,permit,game)
