import unittest
from calc import report


class IntegrationTest(unittest.TestCase):
    def test_report(self):
        self.assertEqual(report(3), "Sum of squares up to 3 is 14")
