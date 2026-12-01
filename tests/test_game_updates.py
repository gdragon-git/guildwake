import asyncio
import tempfile
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from profile_fixture import APPLICATION, CHANNEL, GUILD, OWNER, ROLE
from discord_amp import latest_decision, latest_host, member_evidence, member_requests, target_views
from discord_amp.model import Fault, Request
from discord_amp.store import Store


class GameUpdates(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now=int(time.time())
        def store():
            tmp=tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            db=Store(tmp.name)
            self.addCleanup(db.close)
            return db
        self.controller=store()
        member_requests.setup(self.controller)
        self.host=store()
        self.owner=Request('123456789012345670',OWNER,GUILD,CHANNEL,APPLICATION,(),'status','gameserver')
        self.member=Request('123456789012345671','123456789012345671',GUILD,CHANNEL,APPLICATION,(ROLE,),'status','gameserver')
        self.setpatch('discord_amp.member_site.update_instances',lambda:{g:(g,str(uuid.UUID(int=i+1)),'/srv/'+g) for i,g in enumerate(('ark','zomboid'))})
        self.builds={'ark':21,'zomboid':11}
        self.game_states={'ark':'stopped','zomboid':'stopped'}
        self.calls=[]
        self.guard=SimpleNamespace(state='clear',covered=True,selected_active=False,age_ms=4)
        async def update(permit,game):
            permit()
            self.calls.append(game)
        async def facts(game):
            return {'maintenance':'clear','builds':{'candidate':None,'installed':self.builds[game],'source_at':self.now}}
        self.setpatch('discord_amp.latest_host.facts',facts)
        self.copy=self.setpatch('discord_amp.latest_host.rpc',AsyncMock(return_value={'ready':True}))
        self.broker=SimpleNamespace(lock=asyncio.Lock(),store=self.host,now=time.monotonic,enabled=lambda:True,
                                    backend=SimpleNamespace(update_application=update,update_permission=lambda game:True,
                                                            game_status=self.game_states.__getitem__),
                                    observe=AsyncMock(return_value=self.guard))
        async def latest(key,actor,payload,game):
            return await latest_host.run(self.broker,{'game':game,'user':actor,'id':key,**(payload or {})},payload is not None)
        self.control=SimpleNamespace(lock=asyncio.Lock(),store=self.controller,running=None,enabled=lambda:True,
                                     broker=SimpleNamespace(latest=latest,path='fixture',token='fixture'))
        async def api(path,token,endpoint,data):
            game=data['game']
            return {'game':game,**await facts(game),'access':'available','state':self.game_states[game]}
        self.setpatch('discord_amp.target_views.http_request',api)
    def setpatch(self,name,value):
        p=patch(name,value)
        self.addCleanup(p.stop)
        return p.start()
    def catalog(self,game,build):
        return {'game':game,'build':build,'checked':self.now,'published':self.now-1}
    async def view(self,req,game):
        from dataclasses import replace
        actor=replace(req,interaction=str(int(req.interaction)+(20 if game=='ark' else 40)))
        page=await target_views.open_view(self.control,actor,game,self.catalog(game,50))
        return page['job']
    async def request(self,game):
        key=await self.view(self.member,game)
        return (await member_requests.handle(self.control,self.member,'request','latest',game,key))['item']
    async def approve(self,game,key,ref='',catalog_game=None):
        return (await latest_decision.decide(self.control,self.owner,{'status':key,'ref':ref,'game':game,
                'catalog':self.catalog(catalog_game or game,60)}))['item']
    async def test_parallel_requests_and_approval_are_scoped(self):
        a,z=await asyncio.gather(self.request('ark'),self.request('zomboid'))
        self.assertNotEqual(a['id'],z['id'])
        self.assertEqual(a['id'],(await self.request('ark'))['id'])
        ak=await self.view(self.owner,'ark')
        zk=await self.view(self.owner,'zomboid')
        for key,ref,cat in ((ak,z['id'],'ark'),(zk,a['id'],'ark'),(ak,a['id'],'zomboid')):
            with self.assertRaises(Fault):await self.approve('ark',key,ref,cat)
        self.assertEqual(self.calls,[])
        await asyncio.gather(self.approve('ark',ak,a['id']),self.approve('ark',ak))
        self.assertEqual(self.calls,['ark'])
        with self.assertRaises(Fault):await self.approve('zomboid',zk,z['id'])
        self.builds['ark']=62
        self.assertEqual((await member_requests.handle(self.control,self.owner,'lookup',a['id'],'ark',ak))['item']['state'],'updated')
        await self.approve('zomboid',zk,z['id'])
        self.assertEqual(self.calls,['ark','zomboid'])
        self.assertEqual(self.copy.await_args.args[1],{'operation':'recovery_ready','game':'zomboid'})
        with self.assertRaises(Fault):
            await latest_host.run(self.broker,{'game':'ark','id':z['id'],'user':OWNER},False)
    async def test_active_and_unknown_servers_are_protected(self):
        for game,state in (('ark','ready'),('zomboid','unknown')):
            self.game_states[game]=state
            key=await self.view(self.owner,game)
            self.assertEqual((await self.approve(game,key))['state'],'game_active')
        self.assertEqual(self.calls,[])
    async def test_no_instance_access_still_allows_member_request(self):
        self.broker.backend.update_permission=lambda game:False
        z=await self.request('zomboid')
        self.assertEqual(z['state'],'pending')
        self.assertEqual((await self.approve('zomboid',await self.view(self.owner,'zomboid'),z['id']))['state'],'permission_required')
        self.assertEqual(self.calls,[])
    def test_manifest_checks_application_platform_and_branch(self):
        def acf(app,depots):
            return f'"appid" "{app}"\n"buildid" "10"\n"StateFlags" "4"\n"InstalledDepots"\n{{\n'+''.join(f'"{d}" {{ "manifest" "42" }}\n' for d in depots)+'}\n'
        z=acf(380870,(380871,380873))+'"BetaName" "public"\n'
        a=acf(2430930,(2430931,1004))
        for game,ok,other in (('ark',a,z),('zomboid',z,a)):
            self.assertEqual(member_evidence.parse_manifest(ok,100,100,game)['installed'],10)
            self.assertIsNone(member_evidence.parse_manifest(other,100,100,game))
            self.assertIsNone(member_evidence.parse_manifest(ok+'"BetaName" "unstable"',100,100,game))
        self.assertIsNone(member_evidence.parse_manifest(z.replace('380873','380874'),100,100,'zomboid'))
