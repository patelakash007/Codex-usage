import contextlib
import io
import sys
import unittest
from unittest.mock import patch

import run_retest


class RetestTests(unittest.TestCase):
    def test_non_finite_budgets_are_rejected_before_account_access(self):
        for option,value in (('--max-api-usd','nan'),('--max-minutes','inf'),
                             ('--max-five-hour-points','nan'),('--max-weekly-points','inf')):
            with self.subTest(option=option),patch.object(sys,'argv',['run_retest.py','--models','a,b',option,value]):
                with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit) as raised:
                    run_retest.main()
                self.assertEqual(raised.exception.code,2)

    def test_retest_requires_at_least_two_models(self):
        with patch.object(sys,'argv',['run_retest.py','--models','a']),contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:run_retest.main()
        self.assertEqual(raised.exception.code,2)


if __name__=='__main__':unittest.main()
