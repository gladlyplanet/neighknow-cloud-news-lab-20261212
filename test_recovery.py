from datetime import datetime,timedelta,timezone
from hashlib import sha256
import hmac
import unittest
from lab import authenticate_recovery,plan,REPOSITORY,digest,inspect,put
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch


class RecoveryProof(unittest.TestCase):
    when=datetime(2026,12,13,4,17,tzinfo=timezone.utc)
    secret='dec0de'*10+'dec0'

    def fixture(self):
        day='2026-12-13'
        seconds=str(int(self.when.timestamp()))
        proof=hmac.new(self.secret.encode(),f'{REPOSITORY}\n{day}\n{seconds}'.encode(),sha256).hexdigest()
        return {'mode':'cloudflare-cron','planned_date':day,'scheduled_at':seconds,'ticket':proof}

    def test_authenticate_cloudflare_slot(self):
        data=self.fixture()
        self.assertEqual(authenticate_recovery(data,self.secret,self.when+timedelta(minutes=5)),self.when.isoformat())
        job,outcome=plan('cloudflare-cron',None,self.when,None,self.when)
        self.assertEqual((job['mode'],outcome),('daily','ready'))

    def test_manual_cannot_supply_the_recovery_kind_without_proof(self):
        data=self.fixture()
        for altered in ({**data,'ticket':'0'*64},{**data,'planned_date':'2026-12-12'}):
            with self.assertRaises(ValueError):
                authenticate_recovery(altered,self.secret,self.when)
        with self.assertRaises(ValueError):
            authenticate_recovery(data,self.secret,self.when+timedelta(days=1))
        self.assertEqual(plan('workflow_dispatch',None,self.when,None)[0]['mode'],'manual')

    def test_completed_ledger_repairs_a_mismatching_published_manifest_from_existing_bytes(self):
        candidate={'meta':{'day':'2026-12-13','runId':'123','mode':'daily'},'items':[]}
        def live_hash(value):
            return {'sha256':value}
        with TemporaryDirectory() as temporary:
            root=Path(temporary)
            args=SimpleNamespace(store=root/'state',output=root/'out')
            put(args.store/'latest.json',{**candidate,'receipt':{'hash':digest(candidate)}})
            with patch('lab.event_info',return_value=('cloudflare-cron',self.when.isoformat(),'head','456','example')):
                with patch('lab.live_manifest',return_value=live_hash(digest(candidate))):
                    self.assertEqual(inspect(args,at=self.when),'skip')
                with patch('lab.live_manifest',return_value=live_hash('a'*64)), patch('lab.site') as copy_site:
                    self.assertEqual(inspect(args,at=self.when),'needs-deploy')
                    self.assertEqual(copy_site.call_args.args[0],candidate)

    def test_conflicting_ledger_proof_fails_before_collection(self):
        with TemporaryDirectory() as temporary:
            root=Path(temporary)
            args=SimpleNamespace(store=root/'state',output=root/'out')
            put(args.store/'latest.json',{'meta':{'day':'2026-12-13'},'items':[],'receipt':{'hash':'a'*64}})
            with patch('lab.event_info',return_value=('cloudflare-cron',self.when.isoformat(),'head','456','example')):
                with self.assertRaisesRegex(ValueError,'conflicts'):
                    inspect(args,at=self.when)

    def test_followup_does_not_repeat_completed_day(self):
        self.assertEqual(plan('cloudflare-cron',None,self.when,'2026-12-13',self.when),(None,'day-already-published'))


if __name__=='__main__':unittest.main(verbosity=2)
