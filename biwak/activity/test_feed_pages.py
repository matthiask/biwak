"""The feed's older pages appended in place (specs/feed.md, "Paging",
decided 2026-12-14 by the user): the same address answers the entries only
for ``frontend/feed.js`` (the ``HX-Feed-Page`` header), with their own
"Older"; a page further down offers "Newest". The scrolling itself is
``biwak/test_e2e_feed.py``'s."""

import datetime as dt
import re

from biwak.activity import feed
from biwak.activity.models import Action
from biwak.activity.test_feed import NOW, FeedBase, event_at
from biwak.projects.models import Membership


FRAGMENT = {"HTTP_HX_FEED_PAGE": "true"}


def older_link(html):
    """The address of a page's "Older", unescaped"""
    found = re.search(r'href="([^"]+)" data-feed-older', html)
    return found and found.group(1).replace("&amp;", "&")


def days(html):
    return re.findall(r'data-feed-day="([^"]+)"', html)


class FeedPagesTest(FeedBase):
    def setUp(self):
        # More than a page, also for a client, one day, Ada and Bob in
        # turns (nothing merges), every fifth on the internal to-do
        for n in range(feed.PAGE_SIZE + 20):
            event_at(
                [self.ada, self.bob][n % 2],
                Action.EDITED,
                self.secret if n % 5 == 0 else self.todo,
                NOW - dt.timedelta(minutes=5 * n),
            )

    def test_the_next_page_alone(self):
        self.client.force_login(self.ada)
        first = self.client.get("/feed/")
        html = first.content.decode()
        self.assertIn("data-feed-pages", html)
        older = older_link(html)
        self.assertEqual(older, first.context["older"])
        self.assertIn("before=", older)
        # The first page offers no way to the newest: it is
        self.assertNotContains(first, "Newest")

        response = self.client.get(older, **FRAGMENT)
        self.assertEqual(response.status_code, 200)
        self.assertIn("HX-Feed-Page", response["Vary"])
        self.assertIn("HX-Feed-Page", first["Vary"])
        fragment = response.content.decode()
        # The entries and nothing around them
        self.assertNotIn("<html", fragment)
        self.assertNotIn("wb-filters", fragment)
        self.assertNotIn("Newest", fragment)
        self.assertIn("wb-feed-entry", fragment)
        # The last page: no "Older"
        self.assertIsNone(older_link(fragment))
        # The same day as the first page's last: feed.js joins them
        self.assertEqual(days(html)[-1], days(fragment)[0])

    def test_without_the_header_the_page(self):
        self.client.force_login(self.ada)
        older = self.client.get("/feed/").context["older"]
        response = self.client.get(older)
        self.assertContains(response, "wb-filters")
        self.assertContains(response, "data-feed-pages")
        # A way back to the top
        self.assertContains(
            response, '<a class="btn btn-sm btn-quiet" href="/feed/">Newest</a>'
        )

    def test_filters_are_carried(self):
        self.client.force_login(self.ada)
        first = self.client.get("/feed/", {"person": self.bob.pk, "kind": "todo"})
        # Bob's half of them: one page
        self.assertIsNone(first.context["older"])
        for n in range(feed.PAGE_SIZE):
            event_at(
                self.bob,
                Action.EDITED,
                [self.todo, self.secret][n % 2],
                NOW - dt.timedelta(minutes=5 * n + 2),
            )
        first = self.client.get("/feed/", {"person": self.bob.pk, "kind": "todo"})
        older = older_link(first.content.decode())
        self.assertIn(f"person={self.bob.pk}", older)
        self.assertIn("kind=todo", older)
        fragment = self.client.get(older, **FRAGMENT)
        names = {
            entry.latest.actor
            for _day, _label, entries in fragment.context["days"]
            for entry in entries
        }
        self.assertEqual(names, {self.bob})
        # The page further down: "Newest" keeps the filters
        page = self.client.get(older)
        self.assertContains(
            page,
            f'href="/feed/?person={self.bob.pk}&amp;kind=todo">Newest</a>',
        )

    def test_a_client_gets_what_it_sees(self):
        # Cleo sees the shared to-do's events only, more than a page
        self.client.force_login(self.cleo)
        url = f"/projects/{self.project.pk}/feed/"
        first = self.client.get(url)
        older = older_link(first.content.decode())
        self.assertTrue(older.startswith(f"{url}?before="))
        fragment = self.client.get(older, **FRAGMENT)
        self.assertEqual(fragment.status_code, 200)
        self.assertNotContains(fragment, "<html")
        self.assertContains(fragment, "Open point")
        self.assertNotContains(fragment, "Secret")

    def test_staff_get_the_internal_ones(self):
        self.client.force_login(self.ada)
        url = f"/projects/{self.project.pk}/feed/"
        fragment = self.client.get(self.client.get(url).context["older"], **FRAGMENT)
        self.assertContains(fragment, "Secret")

    def test_an_empty_page_says_nothing(self):
        # Everything trashed between two pages, say: not "Nothing yet."
        # under the entries shown
        self.client.force_login(self.ada)
        before = "1000000000000000,1"
        response = self.client.get("/feed/", {"before": before}, **FRAGMENT)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Nothing yet.")
        self.assertNotContains(response, "wb-feed-day")
        self.assertContains(
            self.client.get("/feed/", {"before": before}), "Nothing yet."
        )

    def test_invalid_cursor(self):
        self.client.force_login(self.ada)
        response = self.client.get("/feed/", {"before": "x"}, **FRAGMENT)
        self.assertEqual(response.status_code, 400)
        # The same address answers the page and its entries, refused too
        self.assertIn("HX-Feed-Page", response["Vary"])

    def test_a_refused_filter_is_refused(self):
        """The filtered person removed from the project between two pages:
        the next page is refused, not everybody's entries under Bob's
        (found 2026-12-16 in verification round 33); the page itself shows
        the form's error"""
        for n in range(feed.PAGE_SIZE):
            event_at(
                self.bob,
                Action.EDITED,
                self.todo,
                NOW - dt.timedelta(minutes=5 * n + 2),
            )
        self.client.force_login(self.ada)
        url = f"/projects/{self.project.pk}/feed/"
        older = self.client.get(url, {"person": self.bob.pk}).context["older"]
        self.assertIn(f"person={self.bob.pk}", older)
        Membership.objects.filter(project=self.project, user=self.bob).delete()
        response = self.client.get(older, **FRAGMENT)
        self.assertEqual(response.status_code, 400)
        self.assertIn("HX-Feed-Page", response["Vary"])
        self.assertNotContains(response, "wb-feed-entry", status_code=400)
        page = self.client.get(older)
        self.assertEqual(page.status_code, 200)
        self.assertTrue(page.context["form"].errors)

    def test_a_filter_refused_on_the_opened_page_isnt_carried(self):
        """Refused when the page is opened (``?kind=foo``, a person no longer
        to choose): "Older" and "Newest" leave it out, so scrolling goes on
        instead of every appended page being refused (found 2026-12-17 in
        verification round 34)"""
        self.client.force_login(self.ada)
        page = self.client.get("/feed/", {"kind": "foo"})
        self.assertTrue(page.context["form"].errors)
        older = page.context["older"]
        self.assertNotIn("kind=", older)
        self.assertEqual(self.client.get(older, **FRAGMENT).status_code, 200)
        further = self.client.get(f"{older}&kind=foo")
        self.assertNotIn("kind=", further.context["older"] or "")
        self.assertContains(
            further, '<a class="btn btn-sm btn-quiet" href="/feed/">Newest</a>'
        )

    def test_a_refused_filter_drops_only_itself(self):
        """The valid filters still apply, as the text by the refused field
        says (decided 2026-12-17 by the user, verification round 34)"""
        self.client.force_login(self.ada)
        page = self.client.get("/feed/", {"person": self.bob.pk, "kind": "foo"})
        self.assertEqual(set(page.context["form"].errors), {"kind"})
        names = {
            entry.latest.actor
            for _day, _label, entries in page.context["days"]
            for entry in entries
        }
        self.assertEqual(names, {self.bob})

    def test_a_refused_filter_says_so_by_its_field(self):
        """Not only ``aria-invalid``: a short text by the field, as on the
        to-dos page, in the reader's language (decided 2026-12-16 by the
        user, verification round 33)"""
        Membership.objects.filter(project=self.project, user=self.bob).delete()
        url = f"/projects/{self.project.pk}/feed/"
        self.client.force_login(self.ada)
        response = self.client.get(url, {"person": self.bob.pk, "kind": "nope"})
        html = " ".join(response.content.decode().split())
        self.assertEqual(
            re.findall(r'<div class="invalid-feedback d-block">([^<]*)</div>', html),
            ["Not a choice here, ignored."] * 2,
        )
        self.ada.language = "de"
        self.ada.save()
        response = self.client.get(url, {"person": self.bob.pk})
        self.assertContains(response, "Hier nicht wählbar, ignoriert.")
        self.assertNotContains(self.client.get(url), "invalid-feedback")
