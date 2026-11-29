import argparse
import unittest

from django.test import SimpleTestCase
from django.test.runner import ParallelTestSuite
from django.test.utils import iter_test_cases

from biwak.test_runner import TestRunner, shard, shard_tests


def fake_classes():
    """Test classes of their own, inside a function so that the test run
    doesn't find and run them too"""

    class First(unittest.TestCase):
        def test_a(self):
            pass

        def test_b(self):
            pass

    class Second(unittest.TestCase):
        def test_a(self):
            pass

    class Third(unittest.TestCase):
        def test_a(self):
            pass

        def test_b(self):
            pass

    return First, Second, Third


def ids(tests):
    return [test.id() for test in tests]


class ShardTest(SimpleTestCase):
    def test_parsing(self):
        self.assertEqual(shard("2/3"), (2, 3))
        for value in ["0/3", "4/3", "3", "a/b", "1/2/3"]:
            with self.subTest(value), self.assertRaises(argparse.ArgumentTypeError):
                shard(value)

    def test_whole_classes_dealt_out(self):
        First, Second, Third = fake_classes()
        tests = [
            First("test_a"),
            Second("test_a"),
            First("test_b"),
            Third("test_a"),
            Third("test_b"),
        ]
        shards = [shard_tests(tests, index, 2) for index in (1, 2)]
        # Sorted by path: First, Second, Third; in their order within a shard
        self.assertEqual(
            [[type(test).__name__ for test in part] for part in shards],
            [["First", "First", "Third", "Third"], ["Second"]],
        )

    def test_failed_loads_in_every_shard(self):
        First, _, _ = fake_classes()
        failed = unittest.loader._FailedTest("broken", ImportError("no"))
        for index in (1, 2, 3):
            self.assertIn(failed, shard_tests([failed, First("test_a")], index, 3))

    def test_shards_of_a_label_are_the_whole_suite(self):
        # The real suite of an app, as manage.py test --shard builds it
        everything = ids(
            TestRunner(verbosity=0, exclude_tags=["e2e"]).build_suite([
                "biwak.bookmarks"
            ])
        )
        self.assertTrue(everything)
        shards = []
        for index in (1, 2, 3):
            runner = TestRunner(
                verbosity=0, exclude_tags=["e2e"], shard=(index, 3), parallel=2
            )
            suite = runner.build_suite(["biwak.bookmarks"])
            if isinstance(suite, ParallelTestSuite):
                suite = unittest.TestSuite(suite.subsuites)
            shards.append(ids(iter_test_cases(suite)))
        found = [test for part in shards for test in part]
        self.assertCountEqual(found, everything)
        self.assertEqual(len(found), len(set(found)))
        classes = [{test.rsplit(".", 1)[0] for test in part} for part in shards]
        self.assertFalse(classes[0] & classes[1] or classes[1] & classes[2])
