import asyncio
import tempfile
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from profile_fixture import APPLICATION, CHANNEL, GUILD, OWNER, ROLE
from discord_amp import latest_host, latest_decision, member_requests
from discord_amp.member_evidence import describe
from discord_amp.model import Fault, Request
from discord_amp.store import Store


class LatestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = int(time.time())
        def store():
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            value = Store(tmp.name)
            self.addCleanup(value.close)
            return value
        self.host = store()
        self.controller = store()
        member_requests.setup(self.controller)
        self.owner = Request('123456789012345670',OWNER,GUILD,CHANNEL,APPLICATION,(),'status','gameserver')
        self.member = Request('123456789012345671','123456789012345671',GUILD,CHANNEL,APPLICATION,(ROLE,),'status','gameserver')
        self.controller.create(self.owner.id,'status',OWNER)
        self.controller.update(self.owner.id,'complete','stopped')
        self.build = {'installed':100,'candidate':None,'source_at':self.now}
        self.facts = {'builds':self.build,'maintenance':'clear'}
        self.guard = SimpleNamespace(state='clear',age_ms=5,covered=True,selected_active=False)
        self.calls = 0
        async def update(permit):
            permit()
            self.calls += 1
        self.backend = SimpleNamespace(update_permission=lambda:True,update_application=update)
        self.broker = SimpleNamespace(store=self.host,backend=self.backend,lock=asyncio.Lock(),now=time.monotonic,
                                     observe=AsyncMock(return_value=self.guard),enabled=lambda:True,
                                     status=AsyncMock(return_value={'state':'stopped','controller':True}))
        async def latest(key, actor, payload):
            return await latest_host.run(self.broker,{'id':key,'user':actor,**(payload or {})},payload is not None)
        self.control = SimpleNamespace(store=self.controller,broker=SimpleNamespace(latest=latest),
                                       enabled=lambda:True,running=None,lock=asyncio.Lock(),
                                       member_sample={'at':self.now,'builds':self.build})
        self.control.member_catalog = self.catalog(101)
        self.start_patch('facts',AsyncMock(return_value=self.facts))
        self.backup = self.start_patch('rpc',AsyncMock(return_value={'ready':True}))

    def start_patch(self,name,value):
        p = patch.object(latest_host,name,value)
        self.addCleanup(p.stop)
        return p.start()

    def catalog(self,build):
        return {'checked':self.now,'published':self.now-20,'build':build}

    async def request(self):
        return await member_requests.handle(self.control,self.member,'request','latest')

    async def approve(self,ref='',actor=None):
        return (await latest_decision.decide(self.control,actor or self.owner,
                {'status':self.owner.id,'ref':ref,'catalog':self.catalog(103)}))['item']

    async def test_new_release_between_request_approval_and_dispatch(self):
        first = await self.request()
        self.control.member_catalog = self.catalog(102)
        second = await self.request()
        self.assertEqual(first['item']['id'],second['item']['id'])
        self.assertTrue(first['notify'])
        self.assertFalse(second['notify'])
        key = first['item']['id']
        with self.assertRaises(Fault): await self.approve(key,self.member)
        self.assertEqual(self.calls,0)
        one,two = await asyncio.gather(self.approve(),self.approve(key))
        self.assertEqual(one['id'],two['id'])
        self.assertEqual(self.calls,1)
        self.build['installed'] = 104
        observed=await member_requests.handle(self.control,self.member,'lookup',key)
        self.assertEqual(observed['item']['state'],'updated')
        self.assertEqual(self.calls,1)

    async def test_direct_approval_lost_receipt_and_reconciliation(self):
        self.backend.update_application=self.lost
        one = await self.approve()
        self.assertEqual(one['state'],'uncertain')
        self.assertEqual((await self.approve())['id'],one['id'])
        self.build['installed'] = 103
        self.assertEqual((await member_requests.handle(self.control,self.owner,'lookup',one['id']))['item']['state'],'updated')
        self.assertEqual(self.calls,1)

    async def lost(self,permit):
        permit()
        self.calls+=1
        raise OSError()

    async def test_guard_rejects_player_arrival(self):
        self.broker.status.side_effect=[{'state':'stopped','controller':True},{'state':'ready','controller':True}]
        self.assertEqual((await self.approve())['state'],'game_active')
        self.assertEqual(self.calls,0)

    async def test_recovery_copy_required(self):
        self.backup.return_value={'ready':False}
        self.assertEqual((await self.approve())['state'],'backup_required')
        self.assertEqual(self.calls,0)

    async def test_missing_permission(self):
        self.backend.update_permission=lambda:False
        self.assertEqual((await self.approve())['state'],'permission_required')
        self.assertEqual(self.calls,0)

    async def test_current_no_dispatch(self):
        self.build['installed']=103
        self.assertEqual((await self.approve())['state'],'current')
        self.assertEqual(self.calls,0)

    async def test_member_sees_no_release_timeline(self):
        sample={'lan':False,'players':None,'at':self.now,'amp_state':'stopped','sibling':'hidden','maintenance':'clear',
                'builds':dict(self.build,candidate=105,catalog_build=105,published=self.now)}
        msg=describe({'member':sample,'status':{'amp_available':True,'controller':True,'state':'stopped'}},'Test','Other')
        self.assertIn('request an update',msg)
        self.assertNotIn('105',msg)
        self.assertNotIn('published',msg)
