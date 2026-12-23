import unittest
from calc import sum_of_squares


class UnitTest(unittest.TestCase):
    def test_values(self):
        for n, expected in [(0, 0), (1, 1), (3, 14), (10, 385)]:
            self.assertEqual(sum_of_squares(n), expected)
