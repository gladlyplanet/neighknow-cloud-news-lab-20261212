from datetime import datetime,timedelta,timezone
from hashlib import sha256
import hmac
import unittest
from lab import authenticate_recovery,plan,REPOSITORY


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

    def test_followup_does_not_repeat_completed_day(self):
        self.assertEqual(plan('cloudflare-cron',None,self.when,'2026-12-13',self.when),(None,'day-already-published'))


if __name__=='__main__':unittest.main(verbosity=2)
