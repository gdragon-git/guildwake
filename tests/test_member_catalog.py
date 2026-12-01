import asyncio
import time
import unittest
from unittest.mock import patch

from discord_amp.member_catalog import Catalog, compare
from discord_amp.member_evidence import describe


class CatalogueTests(unittest.IsolatedAsyncioTestCase):
    def test_conflicts_dates_and_matching_build(self):
        local = {'installed': 100, 'candidate': None, 'source_at': 12}
        mirror = {'build': 101, 'checked': 1000, 'published': 950}
        self.assertEqual(compare(local,mirror,1001)['candidate'],101)
        self.assertIsNone(compare(local,dict(mirror,build=100),1001)['candidate'])
        self.assertIsNone(compare(local,dict(mirror,build=99),1001)['candidate'])
        self.assertIsNone(compare(local,dict(mirror,checked=400),1001)['candidate'])
        self.assertIsNone(compare(local,dict(mirror,published=2000),1001)['candidate'])
        self.assertIsNone(compare(dict(local,candidate=103),mirror,1001)['candidate'])
        self.assertIsNone(compare(None,mirror,1001))

    async def test_concurrent_catalogue_reads_coalesce(self):
        service = Catalog()
        expected = {'build': 101, 'checked': 1000, 'published': 950}
        with patch('discord_amp.member_catalog.read_public',return_value=expected) as read:
            self.assertEqual(await asyncio.gather(service.get(),service.get()),[expected,expected])
            read.assert_called_once_with()

    def test_contradictory_ready_and_lan_do_not_promise_play(self):
        sample = {'at':int(time.time()),'sibling':'hidden','builds':None,'maintenance':'unknown',
                  'amp_state':'stopped','players':0,'lan':True}
        text = describe({'status':{'state':'ready','amp_available':True,'controller':True},
                         'member':sample},'Fixture World','Sibling')
        self.assertIn('readiness unverified',text)
        self.assertNotIn('Look for Fixture World',text)
        self.assertNotIn('Sibling:',text)
