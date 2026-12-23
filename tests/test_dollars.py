import unittest

import helpers  # noqa: F401  (puts the repository root on sys.path)
from scalemas.runtime import DollarBudget


class DollarTests(unittest.TestCase):
    def test_parallel_admission_and_refund(self):
        b = DollarBudget(.61)
        first, second = b.reserve(16384), b.reserve(16384)
        self.assertGreater(first, 0)
        self.assertGreater(second, 0)
        self.assertEqual(b.reserve(16384), 0)
        b.settle(first, {'input_tokens': 5000, 'output_tokens': 1000})
        self.assertGreater(b.reserve(16384), 0)
        self.assertLessEqual(b.used + b.reserved, b.limit)

    def test_ambiguous_usage_retains_reservation(self):
        b = DollarBudget(3)
        reservation = b.reserve(16384)
        with self.assertRaises(RuntimeError):
            b.settle(reservation, None)
        self.assertEqual(b.reserved, reservation)

    def test_full_context_and_output_bound(self):
        b = DollarBudget(3)
        reservation = b.reserve(128000)
        b.settle(reservation, {'input_tokens': 1050000, 'output_tokens': 128000})
        self.assertEqual(b.used, reservation)
        self.assertEqual(b.reserved, 0)
