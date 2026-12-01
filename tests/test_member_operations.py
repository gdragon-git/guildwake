import asyncio
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from profile_fixture import APPLICATION, CHANNEL, GUILD, OWNER, ROLE
from discord_amp.model import Fault, Request
from discord_amp.store import Store
from discord_amp.member_requests import handle, setup, dry_receipt
from discord_amp.member_evidence import describe, parse_manifest, validate_sample

class Operations(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store=Store(self.tmp.name)
        self.addCleanup(self.store.close)
        self.hostdir=tempfile.TemporaryDirectory()
        self.addCleanup(self.hostdir.cleanup)
        self.host=Store(self.hostdir.name)
        self.addCleanup(self.host.close)
        setup(self.store)
        self.sent=0
        self.drop=False
        async def endpoint(key,expires,record):
            self.sent+=int(record)
            receipt=dry_receipt(self.host, {'id':key,'expires':expires},record)
            if record and self.drop: raise Fault('broker_unavailable')
            return receipt
        self.control=SimpleNamespace(store=self.store,broker=SimpleNamespace(member_dry=endpoint),member_sample=None)
        self.owner=Request('123456789012345678',OWNER,GUILD,CHANNEL,APPLICATION,(),'status','gameserver')
        self.member=Request('123456789012345679','123456789012345679',GUILD,CHANNEL,APPLICATION,(ROLE,),'status','gameserver')
    async def call(self,actor,verb,ref=''):
        return await handle(self.control,actor,verb,ref)
    async def test_owner_double_approval_and_lookup_after_lost_receipt(self):
        key=(await self.call(self.owner,'preview'))['item']['id']
        with self.assertRaises(Fault):await self.call(self.member,'approve',key)
        self.drop=True
        first,second=await asyncio.gather(self.call(self.owner,'approve',key),self.call(self.owner,'approve',key))
        self.assertEqual(first['item']['state'],'uncertain')
        self.assertEqual(second['item']['state'],'simulated')
        self.assertEqual((await self.call(self.owner,'lookup',key))['item']['state'],'simulated')
        self.assertEqual(self.sent,1)
        self.assertEqual(self.host.db.execute('select count(*) from member_dry_receipts').fetchone()[0],1)
    async def test_expired_declined_and_foreign_context(self):
        from dataclasses import replace
        key=(await self.call(self.owner,'preview'))['item']['id']
        for actor in (replace(self.owner,guild='123456789012345670'),replace(self.member,roles=())):
            with self.assertRaises(Fault):await self.call(actor,'approve',key)
        await self.call(self.owner,'decline',key)
        self.assertEqual((await self.call(self.owner,'approve',key))['item']['state'],'declined')
        key=(await self.call(self.owner,'preview'))['item']['id']
        self.store.db.execute("UPDATE member_updates SET expires=CAST(strftime('%s','now') AS INTEGER)-1 WHERE id=?",(key,))
        self.assertEqual((await self.call(self.owner,'approve',key))['item']['state'],'expired')
        self.assertEqual(self.sent,0)
    async def test_pending_request_and_notice_dedup_and_lookup_scope(self):
        now=int(time.time())
        self.control.member_sample={'at':now,'builds':{'installed':100,'candidate':101,'source_at':now}}
        one,two=await asyncio.gather(self.call(self.member,'request','100/101'),self.call(self.member,'request','100/101'))
        key=one['item']['id']
        self.assertEqual(key,two['item']['id'])
        self.assertEqual((one['notify'],two['notify']),(True,False))
        await self.call(self.member,'notice_failed',key)
        self.assertEqual((await self.call(self.owner,'list'))['items'][0]['notice'],'failed')
        with self.assertRaises(Fault):await self.call(self.owner,'approve',key)
        with self.assertRaises(Fault):await self.call(self.member,'request','100/102')
        from dataclasses import replace
        with self.assertRaises(Fault):await self.call(replace(self.member,user='123456789012345690'),'lookup',key)
        await self.call(self.owner,'decline',key)
        self.assertEqual((await self.call(self.member,'list'))['items'][0]['state'],'declined')
        self.assertEqual(self.sent,0)
    def test_manifest_scope_freshness_and_silence(self):
        data='"AppState"\n{\n"appid" "2278520"\n"StateFlags" "6"\n"buildid" "100"\n"TargetBuildID" "101"\n"InstalledDepots"\n{\n"2278521"\n{\n"manifest" "42"\n}\n}\n}'
        self.assertEqual(parse_manifest(data,1000,1050)['candidate'],101)
        self.assertIsNone(parse_manifest(data,1000,1301)['candidate'])
        self.assertIsNone(parse_manifest(data.replace('"6"','"4"'),1000,1050)['candidate'])
        self.assertIsNone(parse_manifest(data.replace('2278521','1234567'),1000,1050))
        self.assertIsNone(parse_manifest(data+'\n"betakey" "beta"',1000,1050))
    def test_readiness_unknown_and_contradictory_count(self):
        s={'at':int(time.time()),'sibling':'activity','builds':None,'maintenance':'unknown','amp_state':'stopped','players':0}
        validate_sample(s)
        msg=describe({'status':{'state':'ready','amp_available':True,'controller':True},'member':dict(s,lan=False)},'Test World','Sibling')
        self.assertIn('Connected players: unverified',msg)
        self.assertNotIn('was not started',msg)
        with self.assertRaises(Fault):validate_sample(dict(s,at=0))
