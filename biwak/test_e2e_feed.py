"""The activity in the browser: older pages appended as it scrolls
(``frontend/feed.js``, specs/feed.md, "Paging", decided 2026-12-14 by the
user)"""

import datetime as dt
import re

from django.contrib.sessions.models import Session
from django.utils import timezone

from biwak.activity import feed
from biwak.activity.models import Action, Event
from biwak.activity.operations import record
from biwak.items.models import Item
from biwak.projects.models import Membership
from biwak.test_e2e import E2ETestCase, expect


# Two pages and some, also filtered by one of the two people
EVENTS = 2 * feed.PAGE_SIZE + 20


class FeedScrollTest(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.make_list(visible=True, todos=["Plan", "Pack"])
        todos = list(Item.objects.filter(title__in=["Plan", "Pack"]))
        Event.objects.all().delete()
        # All of them yesterday from 8:00, three minutes apart, Ada and
        # Cleo in turns (nothing merges): one day across the pages
        yesterday = timezone.localdate() - dt.timedelta(days=1)
        start = timezone.make_aware(dt.datetime.combine(yesterday, dt.time(8)))
        for n in range(EVENTS):
            event = record(
                actor=[self.ada, self.cleo][n % 2],
                action=Action.EDITED,
                project=self.project,
                item=todos[n // 2 % 2],
            )
            Event.objects.filter(pk=event.pk).update(
                created_at=start + dt.timedelta(minutes=3 * (EVENTS - n))
            )

    def scroll_to_the_end(self, page):
        """ "Older" into view until there's none: each time the next page
        comes in its place, with its own "Older" (or none)"""
        older = page.locator("[data-feed-older]")
        while older.count():
            href = older.get_attribute("href")
            older.scroll_into_view_if_needed()
            expect(page.locator(f'[data-feed-older][href="{href}"]')).to_have_count(0)

    def test_scrolling_appends_the_older_pages(self):
        page = self.page
        self.goto(page, "/feed/")
        entries = page.locator(".wb-feed-entry")
        expect(entries).to_have_count(feed.PAGE_SIZE)
        # In view, "Older" brings the next page, and that one's the next:
        # everything on one page in the end, under one day heading
        self.scroll_to_the_end(page)
        expect(entries).to_have_count(EVENTS)
        expect(page.locator(".wb-feed-day-heading")).to_have_count(1)
        expect(page.locator("[data-feed-day]")).to_have_count(1)
        # The address is the page's in view, further down
        expect(page).to_have_url(re.compile(r"/feed/\?before="))
        self.assertEqual(self.errors, [])

        # Reloaded: that page from its top, with a way to the newest
        page.reload()
        expect(entries.first).to_be_visible()
        newest = page.get_by_role("link", name="Newest")
        expect(newest).to_have_attribute("href", "/feed/")
        self.assertEqual(self.errors, [])

    def cleos_own(self):
        """Cleo's own, an hour and a minute apart (nothing merges): two
        pages and some of hers alone, over several days"""
        Event.objects.all().delete()
        todo = Item.objects.get(title="Plan")
        start = timezone.now() - dt.timedelta(hours=2)
        for n in range(EVENTS):
            event = record(
                actor=self.cleo, action=Action.EDITED, project=self.project, item=todo
            )
            Event.objects.filter(pk=event.pk).update(
                created_at=start - dt.timedelta(minutes=61 * n)
            )

    def hold_pages(self, page):
        """The next pages' requests held (``held``) until the test lets them
        go on"""
        held = []

        def hold(route):
            # A function of our own: Playwright marks handlers, which a
            # builtin method (held.append) can't be
            held.append(route)

        page.route(re.compile(r"/feed/\?(.*&)?before="), hold)
        return held

    def wait_for(self, page, held, count=1):
        while len(held) < count:
            page.wait_for_timeout(50)

    def test_the_filter_stays(self):
        self.cleos_own()
        page = self.page
        self.goto(page, f"/feed/?person={self.cleo.pk}")
        entries = page.locator(".wb-feed-entry")
        expect(page.locator("[data-feed-older]")).to_have_count(1)
        self.scroll_to_the_end(page)
        # Cleo's only, all of hers, each day once
        expect(entries.filter(has_text="Ada")).to_have_count(0)
        expect(entries.filter(has_text="Cleo")).to_have_count(EVENTS)
        days = page.locator(".wb-feed-day-heading").all_inner_texts()
        self.assertEqual(len(days), len(set(days)))
        expect(page).to_have_url(re.compile(rf"/feed/\?person={self.cleo.pk}&before="))
        self.assertEqual(self.errors, [])

    def test_a_ring_turns_while_the_next_page_loads(self):
        """ "Older" shows a turning ring while its page loads (decided
        2026-12-14 by the user): the request held until it's checked"""
        page = self.page
        held = self.hold_pages(page)
        self.goto(page, "/feed/")
        older = page.locator("[data-feed-older]")
        older.scroll_into_view_if_needed()
        expect(older).to_have_attribute("aria-busy", "true")
        self.assertEqual(
            older.evaluate("el => getComputedStyle(el, '::before').animationName"),
            "wb-spin",
        )
        self.wait_for(page, held)
        held[0].continue_()
        page.unroute_all()
        expect(page.locator(".wb-feed-entry")).to_have_count(2 * feed.PAGE_SIZE)
        self.assertEqual(self.errors, [])

    def test_a_refused_filter_keeps_older(self):
        """Cleo removed from the project between two pages: the next page
        is refused, not everybody's entries under hers; "Older" stays and,
        activated, opens the page with the form's error (decided 2026-12-16
        by the user, verification round 33)"""
        self.cleos_own()
        page = self.page
        held = self.hold_pages(page)
        self.goto(page, f"/projects/{self.project.pk}/feed/?person={self.cleo.pk}")
        entries = page.locator(".wb-feed-entry")
        older = page.locator("[data-feed-older]")
        older.scroll_into_view_if_needed()
        self.wait_for(page, held)
        Membership.objects.filter(project=self.project, user=self.cleo).delete()
        held[0].continue_()
        page.unroute_all()
        expect(older).not_to_have_attribute("aria-busy", "true")
        expect(older).to_have_count(1)
        expect(entries).to_have_count(feed.PAGE_SIZE)
        expect(entries.filter(has_text="Ada")).to_have_count(0)

        older.click()
        expect(page).to_have_url(re.compile(r"\?person=\d+&before="))
        expect(page.locator("#id_person")).to_have_attribute("aria-invalid", "true")
        # The browser logs the refused request, nothing else went wrong
        self.assertEqual(
            [error for error in self.errors if "status of 400" not in error], []
        )

    def test_signed_out_between_pages(self):
        """Signed out between two pages: the sign-in page isn't appended
        (found 2026-12-16 in verification round 33); "Older" stays and,
        activated, it's the page, which signs in"""
        page = self.page
        held = self.hold_pages(page)
        self.goto(page, "/feed/")
        entries = page.locator(".wb-feed-entry")
        older = page.locator("[data-feed-older]")
        older.scroll_into_view_if_needed()
        self.wait_for(page, held)
        Session.objects.all().delete()
        held[0].continue_()
        page.unroute_all()
        expect(older).not_to_have_attribute("aria-busy", "true")
        expect(older).to_have_count(1)
        expect(entries).to_have_count(feed.PAGE_SIZE)
        expect(page.locator("[data-feed-pages] form")).to_have_count(0)
        expect(page).to_have_url(re.compile(r"/feed/$"))

        older.click()
        expect(page).to_have_url(re.compile(r"/accounts/login/"))
        self.assertEqual(self.errors, [])

    def test_the_address_follows_the_page_in_view(self):
        """The address is the page's whose entries are in view: an appended
        page's once its first entry reaches the top, the earlier one's
        again above it, never before the reader scrolls (decided
        2026-12-16 by the user, verification round 33)"""
        # On top, a page of Ada's edits in one line, two hours after the
        # others: the next page comes in at once, without scrolling
        plan = Item.objects.get(title="Plan")
        newest = Event.objects.latest("created_at").created_at
        for n in range(feed.PAGE_SIZE):
            event = record(
                actor=self.ada, action=Action.EDITED, project=self.project, item=plan
            )
            Event.objects.filter(pk=event.pk).update(
                created_at=newest + dt.timedelta(hours=2, minutes=n)
            )
        page = self.page
        self.goto(page, "/feed/")
        entries = page.locator(".wb-feed-entry")
        start = entries.nth(1)
        expect(start).to_be_attached()
        self.assertTrue(page.url.endswith("/feed/"), page.url)

        # The appended page's first entry at the top: its address
        to_top = "(el, by) => window.scrollBy(0, el.getBoundingClientRect().top + by)"
        start.evaluate(to_top, 1)
        expect(page).to_have_url(re.compile(r"/feed/\?before="))
        second = page.url
        # Above it again: the first page's
        start.evaluate(to_top, -20)
        expect(page).to_have_url(re.compile(r"/feed/$"))

        # Reloaded at the appended page: that page from its top
        start.evaluate(to_top, 1)
        expect(page).to_have_url(second)
        page.reload()
        expect(page.get_by_role("link", name="Newest")).to_be_visible()
        expect(entries.first).to_be_in_viewport()
        self.assertEqual(self.errors, [])

    def test_activated_while_its_page_loads(self):
        """ "Older" activated while scrolling's fetch of its page runs: the
        activation applies when it ends, the focus on the first new entry
        (found 2026-12-16 in verification round 33: nothing, the focus
        lost)"""
        page = self.page
        held = self.hold_pages(page)
        self.goto(page, "/feed/")
        entries = page.locator(".wb-feed-entry")
        older = page.locator("[data-feed-older]")
        older.scroll_into_view_if_needed()
        self.wait_for(page, held)
        expect(older).to_have_attribute("aria-busy", "true")
        older.focus()
        page.keyboard.press("Enter")
        held[0].continue_()
        page.unroute_all()
        expect(entries).to_have_count(2 * feed.PAGE_SIZE)
        expect(entries.nth(feed.PAGE_SIZE).locator("[data-kb-open]")).to_be_focused()
        # One request, the scroll's
        self.assertEqual(len(held), 1)
        self.assertEqual(self.errors, [])

    def test_an_activated_empty_page_keeps_the_focus(self):
        """An activated page coming back empty (everything below trashed
        meanwhile): the focus on the last entry, not lost with "Older"
        (found 2026-12-16 in verification round 33)"""
        page = self.page
        held = self.hold_pages(page)
        self.goto(page, "/feed/")
        entries = page.locator(".wb-feed-entry")
        older = page.locator("[data-feed-older]")
        older.click()
        self.wait_for(page, held)
        Event.objects.all().delete()
        held[0].continue_()
        page.unroute_all()
        expect(older).to_have_count(0)
        expect(entries).to_have_count(feed.PAGE_SIZE)
        expect(entries.last.locator("[data-kb-open]")).to_be_focused()
        self.assertEqual(self.errors, [])
