"""The test runner: Django's, with fresh copies of the test database for the
processes of a parallel run also with ``--keepdb``, and ``--shard K/N`` to run
one of N parts of the suite (CI runs the parts on separate machines)"""

import argparse
import unittest

from django.db import connections
from django.test.runner import DiscoverRunner, partition_suite_by_case
from django.test.utils import iter_test_cases


def shard(value):
    """``K/N`` from the command line as (K, N), 1 <= K <= N"""
    try:
        index, count = (int(part) for part in value.split("/"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} isn't K/N") from None
    if not 1 <= index <= count:
        raise argparse.ArgumentTypeError(f"{value!r}: K must be from 1 to N")
    return index, count


def class_path(test):
    cls = type(test)
    return f"{cls.__module__}.{cls.__qualname__}"


def shard_tests(tests, index, count):
    """The tests of shard ``index`` (from 1) of ``count``, in their order

    Whole test classes, so that a class's setUpClass and setUpTestData run
    once: the classes sorted by their path and dealt out in turn. Tests that
    failed to load are in every shard, so that no shard hides them."""
    classes = sorted({class_path(test) for test in tests})
    mine = set(classes[index - 1 :: count])
    return [
        test
        for test in tests
        if isinstance(test, unittest.loader._FailedTest) or class_path(test) in mine
    ]


class TestRunner(DiscoverRunner):
    def __init__(self, shard=None, **kwargs):
        super().__init__(**kwargs)
        self.shard = shard

    @classmethod
    def add_arguments(cls, parser):
        super().add_arguments(parser)
        parser.add_argument(
            "--shard",
            type=shard,
            metavar="K/N",
            help="Run only the K-th of N parts of the tests (whole test classes).",
        )

    def build_suite(self, test_labels=None, **kwargs):
        if not self.shard:
            return super().build_suite(test_labels, **kwargs)
        # Django's suite, ordered and filtered by tags, in one process; then
        # this shard's part, split into processes the way Django does it
        parallel, self.parallel = self.parallel, 1
        try:
            suite = super().build_suite(test_labels, **kwargs)
        finally:
            self.parallel = parallel
        all_tests = list(iter_test_cases(suite))
        tests = shard_tests(all_tests, *self.shard)
        index, count = self.shard
        self.log(f"Shard {index}/{count}: {len(tests)} of {len(all_tests)} test(s).")
        suite = self.test_suite(tests)
        if self.parallel > 1:
            subsuites = partition_suite_by_case(suite)
            # As Django does it: no more processes than test classes, and
            # "parallel" decides how many copies of the database there are
            self.parallel = min(self.parallel, len(subsuites))
            if self.parallel > 1:
                suite = self.parallel_test_suite(
                    subsuites,
                    self.parallel,
                    self.failfast,
                    self.debug_mode,
                    self.buffer,
                )
        return suite

    def setup_databases(self, **kwargs):
        # With --keepdb Django keeps the copies of the last parallel run, which
        # miss the migrations added since: the database itself is migrated,
        # the copies aren't. Copying takes a fraction of a second.
        if self.keepdb and self.parallel > 1:
            for alias in kwargs.get("aliases") or connections:
                creation = connections[alias].creation
                # The copies' names as get_test_db_clone_settings() makes them
                # from the test database's (not yet set up here)
                test_name = creation._get_test_db_name()
                with creation._nodb_cursor() as cursor:
                    for index in range(self.parallel):
                        cursor.execute(
                            "DROP DATABASE IF EXISTS {}".format(
                                creation._quote_name(f"{test_name}_{index + 1}")
                            )
                        )
        return super().setup_databases(**kwargs)
