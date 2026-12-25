import csv
from datetime import date,datetime,time
import tempfile
import unittest
from pathlib import Path

import billing


class BillingTests(unittest.TestCase):
    def test_period_is_start_inclusive_and_end_exclusive(self):
        row=billing.parse_period('2026-12-01','2026-12-03',20,'USD')
        calls=[
            dict(ts=datetime.combine(date(2026,12,1),time.min).timestamp(),known=True,cost=1,total=100),
            dict(ts=datetime.combine(date(2026,12,2),time(12)).timestamp(),known=True,cost=2,total=200),
            dict(ts=datetime.combine(date(2026,12,3),time.min).timestamp(),known=True,cost=8,total=800),
        ]
        result=billing.compare(calls,row)
        self.assertTrue(result['available'])
        self.assertEqual((result['calls'],result['tokens'],result['api_value']),(2,300,3))

    def test_unpriced_calls_do_not_become_zero_value(self):
        row=billing.parse_period('2026-12-01','2026-12-02',20,'USD')
        result=billing.compare([dict(ts=datetime(2026,12,1,12).timestamp(),known=False,cost=0,total=50)],row)
        self.assertFalse(result['available'])
        self.assertIn('no saved API price',result['reason'])

    def test_inr_requires_an_explicit_exchange_rate(self):
        with self.assertRaises(ValueError):billing.parse_period('2026-12-01','2026-12-02',1000,'INR')
        row=billing.parse_period('2026-12-01','2026-12-02',1000,'INR',80)
        result=billing.compare([dict(ts=datetime(2026,12,1,12).timestamp(),known=True,cost=10,total=50)],row)
        self.assertEqual(result['api_value'],800)
        self.assertEqual(result['difference'],-200)

    def test_invalid_dates_amount_and_currency_are_rejected(self):
        for args in (('2026-12-02','2026-12-01',20,'USD'),('2026-12-01','2026-12-02',0,'USD'),
                     ('2026-12-01','2026-12-02',20,'EUR')):
            with self.subTest(args=args),self.assertRaises(ValueError):billing.parse_period(*args)

    def test_saved_period_is_replaced_by_same_date_and_currency(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'bills.csv'
            first=billing.parse_period('2026-12-01','2026-12-02',20,'USD')
            second=billing.parse_period('2026-12-01','2026-12-02',25,'USD')
            billing.save(path,first);billing.save(path,second)
            with path.open(newline='') as stream:rows=list(csv.DictReader(stream))
            self.assertEqual(len(rows),1)
            self.assertEqual(float(rows[0]['amount']),25)

    def test_html_escapes_untrusted_bill_fields_and_reason(self):
        markup=billing.html(dict(available=False,reason='<script>alert(1)</script>',
                                 bill=dict(start='2026-12-01',end='2026-12-02',amount=20,currency='<b>USD</b>')))
        self.assertNotIn('<script>',markup)
        self.assertNotIn('<b>USD</b>',markup)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;',markup)


if __name__=='__main__':unittest.main()
