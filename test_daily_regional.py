
from datetime import date,datetime,timedelta,timezone
from types import SimpleNamespace
from unittest import TestCase
from collect import CHINA_SERIES,Page,source_publication_date,combine,gate,SOURCES
from lab import plan,PRIMARY,RECOVERY

byid={item['id']:item for item in SOURCES}


class DailyRegional(TestCase):
    def test_same_beijing_day_allows_one_success_and_a_backup_after_failure(self):
        moment=datetime(2026,12,13,3,18,tzinfo=timezone.utc)
        main,_=plan('schedule',PRIMARY,moment,None,moment)
        backup_time=moment+timedelta(minutes=31)
        backup,_=plan('schedule',RECOVERY,backup_time,None,backup_time)
        self.assertEqual((main['day'],backup['day']),('2026-12-13','2026-12-13'))
        self.assertEqual(plan('schedule',RECOVERY,backup_time,main['day'],backup_time),
                         (None,'day-already-published'))

    def test_stats_record_requires_matching_institution_date_release_period_and_bilingual_copy(self):
        doc=Page(b'<meta name="PubDate" content="2026/12/10 09:30">'
                 b'<h1>Consumer Price Index in November 2026</h1><p>2026-12-10 09:30</p>')
        src=byid['nbs-statistics']
        url='https://www.stats.gov.cn/english/PressRelease/202612/t20261210_test.html'
        self.assertEqual(source_publication_date(src,doc,url),'2026-12-10T09:30:00+08:00')
        projection,result=gate(src,doc,url,date(2026,12,12))
        self.assertEqual((result,projection['category']),('eligible','business'))
        self.assertIn('2026年11月居民消费价格指数',projection['title'][0])
        self.assertIn('November 2026',projection['summary'][1])
        self.assertEqual(gate(src,doc,url.replace('1210','1211'),date(2026,12,12))[1],
                         'missing-title-or-official-publication-date')

    def test_same_statistics_series_revises_its_date_without_repeating_a_new_item(self):
        older=dict(id='series',source='https://www.ssb.no/en/reference',originalTitle='Building statistics',
                   published='2026-12-11T08:00:00+01:00',firstFound='2026-12-11',sourceId='ssb-statistics',
                   found='2026-12-11',kind='updating-statistical-series',revisions=[],category='business')
        current={**older,'published':'2027-01-12T08:00:00+01:00'}
        unchanged,added,revised,duplicates=combine([older],[older])
        self.assertEqual((added,revised,len(duplicates)),([],[],1))
        changed,added,revised,duplicates=combine([older],[current])
        self.assertEqual((added,revised,changed[0]['published']),([],['series'],current['published']))

    def test_registration_notice_lands_in_policy_not_major_alert(self):
        src=byid['uk-remedies']
        url='https://www.gov.uk/government/publications/trade-remedies-notices-abc/registration'
        body=(b'<meta name="govuk:first-published-at" content="2026-12-03T10:00:03Z">'
              b'<h1>Trade remedies notice 2026/34: registration of imports of coated steel products from India and Vietnam</h1>'
              b'<p>Registration of the goods applies, from 4 December 2026. The ongoing investigation may result in a definitive remedy.</p>')
        row,result=gate(src,Page(body),url,date(2026,12,12))
        self.assertEqual((result,row['category'],row['lifecycle'],row['effective']),
                         ('eligible','policy','registration','2026-12-04'))
