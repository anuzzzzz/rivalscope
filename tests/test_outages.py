"""Outages must not turn into news: a check that couldn't reach a source keeps the last good data, and an item
is reported as new only once. No network or API keys needed."""
import os
import tempfile
import unittest
from unittest import mock

os.environ["RIVALSCOPE_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")

import httpx  # noqa: E402

from rivalscope import db, events, http, pipeline, tracking  # noqa: E402
from rivalscope.modules import blog, hiring, launches  # noqa: E402
from rivalscope.modules.base import item, result  # noqa: E402

ACME = {"name": "Acme", "url": "https://acme.test", "domain": "acme.test"}


def posts(*names):
    return result("ok", items=[item(n, f"https://acme.test/blog/{n}", "", "Blog") for n in names])


def offline(*args, **kwargs):
    raise httpx.ConnectError("[Errno 8] nodename nor servname provided, or not known")


class Tracking(unittest.TestCase):
    def setUp(self):
        db.init()
        self.scan = db.create_scan("widgets", "Widgets", [ACME])
        db.track(self.scan)

    def check(self, fetch, tier="daily", online=True, llm=False, ask=None):
        """Run one tracking check with the blog as the only source."""
        with mock.patch.object(tracking, "PER_COMPANY", {"blog": fetch}), \
                mock.patch.object(tracking, "modules_for", lambda tier: ["blog"]), \
                mock.patch.object(http, "online", lambda: online), \
                mock.patch("rivalscope.llm.available", lambda: llm), \
                mock.patch("rivalscope.llm.ask", ask or (lambda *a, **k: {"text": "fresh summary"})):
            return tracking.run(self.scan, tier, notify=False)

    def titles(self, run_id):
        return sorted(e["title"] for e in db.get_events(self.scan) if e["run_id"] == run_id)

    def saved(self):
        return db.get_results(self.scan)["blog"]["Acme"]

    def test_outage_is_not_saved_as_empty_and_nothing_is_reported_twice(self):
        self.check(lambda c, ctx: posts("one", "two"))
        with mock.patch("httpx.request", offline):
            self.check(blog.run)  # the real blog module, which catches its own request errors
        self.assertEqual(len(self.saved()["items"]), 2)
        again = self.check(lambda c, ctx: posts("one", "two", "three"))
        self.assertEqual(self.titles(again), ["New blog post: three"])

    def test_item_missing_from_one_check_is_not_new_when_it_returns(self):
        self.check(lambda c, ctx: posts("one", "two"))
        self.check(lambda c, ctx: posts("one"))
        self.assertEqual(self.titles(self.check(lambda c, ctx: posts("one", "two"))), [])

    def test_offline_check_does_not_start_and_stays_due(self):
        before = db.get_tracking(self.scan)
        self.assertIsNone(self.check(lambda c, ctx: posts("one"), online=False))
        self.assertEqual(db.get_tracking(self.scan), before)
        self.assertEqual(db.list_runs(self.scan), [])
        self.assertIn("no internet", tracking.STATUS[self.scan]["note"])

    def test_old_repeats_are_hidden(self):
        e = events._ev("Acme", "blog", "Blog", "new", "New blog post: one", url="https://acme.test/blog/one")
        for run_id in (1, 2, 3):
            db.add_events(run_id, self.scan, [e])
        self.assertEqual([x["run_id"] for x in db.get_events(self.scan)], [1])

    def test_failed_summary_keeps_the_last_one_and_is_retried(self):
        def brief(m="blog"):
            return db.get_results(self.scan)[m]["__brief__"]
        self.check(lambda c, ctx: posts("one"), "weekly", llm=True, ask=lambda *a, **k: {"text": "good summary"})
        self.assertEqual(brief(), {"text": "good summary"})
        self.check(lambda c, ctx: posts("one"), "weekly", llm=True, ask=offline)
        self.assertEqual(brief(), {"text": "good summary", "retry": True})
        self.check(lambda c, ctx: posts("one"), "daily", llm=True)
        self.assertEqual(brief(), {"text": "fresh summary"})
        self.assertEqual(brief("executive"), {"text": "fresh summary"})

    def test_summary_that_failed_in_an_earlier_version_is_rewritten(self):
        self.check(lambda c, ctx: posts("one"))
        db.save_result(self.scan, "__brief__", "blog", {"text": "_Summary failed: APIConnectionError_"})
        self.check(lambda c, ctx: posts("one"), llm=True)
        self.assertEqual(db.get_results(self.scan)["blog"]["__brief__"], {"text": "fresh summary"})


class Sources(unittest.TestCase):
    def test_modules_that_catch_their_own_errors(self):
        for module in (blog, launches, hiring):
            with self.subTest(module.__name__), mock.patch("httpx.request", offline), \
                    mock.patch.object(hiring, "key", lambda name: "x"):
                self.assertEqual(pipeline._safe(module.run, ACME, {})["status"], "error")

    def test_really_empty_stays_empty(self):
        with mock.patch("httpx.request", lambda method, url, **kw: httpx.Response(404, request=httpx.Request(method, url))):
            self.assertEqual(pipeline._safe(blog.run, ACME, {})["status"], "empty")

    def test_ad_library_error_is_not_ads_stopping(self):
        ad = item("Buy Acme", "https://ads.test/1", "", "Google") | {"platform": "google"}
        up, down = result("ok", items=[ad]), result("empty", details={"Google error": "429"})
        self.assertEqual(events.diff("Acme", "ads", up, down), [])
        self.assertEqual(events.diff("Acme", "ads", down, up), [])
        self.assertEqual(len(events.diff("Acme", "ads", up, result("empty"))), 1)

    def test_api_keys_never_reach_an_error_message(self):
        def limited(method, url, **kw):
            return httpx.Response(429, request=httpx.Request(method, url, params=kw.get("params")))
        with mock.patch("httpx.request", limited), self.assertRaises(httpx.HTTPStatusError) as err:
            http.get("https://serpapi.com/search.json", params={"q": "acme", "api_key": "SECRET123"})
        self.assertNotIn("SECRET123", str(err.exception))
        self.assertIn("api_key=***", str(err.exception))


if __name__ == "__main__":
    unittest.main()
