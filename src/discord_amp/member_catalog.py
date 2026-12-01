"""Optional on-demand read of one public SteamCMD mirror record (Discord frontend)."""
import asyncio
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import json
import re
import time
import urllib.request

URL = 'https://api.steamcmd.net/v1/info/2278520'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read_public():
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request(URL, headers={'Accept':'application/json','User-Agent':'Guildwake member status'})
    with opener.open(request,timeout=2.5) as reply:
        fetched = int(time.time())
        date = int(parsedate_to_datetime(reply.headers['Date']).timestamp())
        if not -5 <= fetched-date <= 60 or int(reply.headers.get('Age','0')) > 60:
            return None
        raw = reply.read(131073)
        if len(raw)>131072:
            return None
    body=json.loads(raw)
    app=body['data']['2278520']
    common=app['common']
    depot=app['depots']['2278521']
    if (body['status']!='success' or common['gameid']!='2278520' or common['type']!='Tool'
            or common['oslist']!='windows' or depot['config']['oslist']!='windows'
            or not depot.get('manifests',{}).get('public')):
        return None
    branch=app['depots']['branches']['public']
    build=branch['buildid']
    if not isinstance(build,str) or not re.fullmatch('[1-9][0-9]{0,15}',build):
        return None
    return {'build':int(build),'checked':min(fetched,date),'published':int(branch['timeupdated'])}


class Catalog:
    def __init__(self):
        self.lock=asyncio.Lock()
        self.until=0
        self.value=None

    async def get(self):
        async with self.lock:
            if time.monotonic() >= self.until:
                try:
                    self.value=await asyncio.to_thread(read_public)
                except (HTTPException,OSError,TypeError,ValueError,KeyError,OverflowError,AttributeError):
                    self.value=None
                self.until=time.monotonic()+15
            return self.value


def compare(local, remote, now):
    if (not local or not isinstance(remote,dict) or set(remote)!={'build','checked','published'}
            or any(type(v) is not int for v in remote.values())
            or not 0 < remote['build'] < 10**16 or not 0 <= now-remote['checked'] <= 60
            or not 0 < remote['published'] <= now+5):
        return local
    installed=local['installed']
    build=remote['build']
    if build < installed or local['candidate'] not in (None,build):
        return {**local,'candidate':None}
    return {**local,'candidate':build if build>installed else None,'catalog_build':build,
            'source_at':remote['checked'],'published':remote['published']}
