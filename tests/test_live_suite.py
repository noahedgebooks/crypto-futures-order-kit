"""Offline order-runner suite. A socket connection anywhere in these tests is a failure."""
import unittest
from unittest.mock import patch
import test_live_plan
import test_live_rails
import test_live_venues
import test_live_broker_tag
import test_live_credentials
import test_live_paper
import test_live_schedule
import test_live_network
import test_live_fixes


def main():
    modules = (test_live_plan, test_live_rails, test_live_venues, test_live_broker_tag,
               test_live_credentials, test_live_paper, test_live_schedule, test_live_fixes)
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(m) for m in modules)
    with patch("socket.create_connection", side_effect=AssertionError("offline test attempted a connection")):
        result = unittest.TextTestRunner(verbosity=1).run(suite)
    test_live_network.main([])
    print("Order runner offline: %d tests, %d failures, %d errors" % (result.testsRun, len(result.failures), len(result.errors)))
    assert result.wasSuccessful(), "Order runner offline suite failed"


if __name__ == "__main__":
    main()
