import datetime as dt
from urllib.parse import parse_qs, urlsplit

from biwak.accounts.models import APIToken
from biwak.activity.models import Action, Event
from biwak.activity.operations import record
from biwak.activity.test_feed import FeedBase, event_at
from biwak.items import operations as ops
from biwak.projects.operations import archive_project
from biwak.test_utils import person, project


class FeedAPITest(FeedBase):
    def api(self, user, access="read"):
        _token, secret = APIToken.create_for(user=user, title="T", access=access)
        return {"authorization": f"Bearer {secret}"}

    def get(self, user, path, **params):
        return self.client.get(f"/api/v1/{path}", params, headers=self.api(user))

    def test_archived_projects_are_out_of_the_feed(self):
        archive_project(self.project, actor=self.ada)
        self.assertEqual(self.get(self.ada, "feed/").json()["results"], [])
        self.client.force_login(self.ada)
        self.assertNotContains(self.client.get("/feed/"), "Open point")

    def test_feed_as_staff_and_as_client(self):
        record(
            actor=self.ada,
            action=Action.COMPLETED,
            project=self.project,
            item=self.secret,
        )
        record(
            actor=self.ada,
            action=Action.COMPLETED,
            project=self.project,
            item=self.todo,
        )
        record(
            actor=self.ada,
            action=Action.MOVED,
            project=self.project,
            item=self.todo,
            to="Internal plans",
        )
        record(actor=self.ada, action=Action.JOINED, project=self.project)
        results = self.get(self.ada, "feed/").json()["results"]
        self.assertEqual(
            [(e["action"], e["item"]["title"] if e["item"] else None) for e in results],
            [
                ("joined", None),
                ("moved", "Open point"),
                ("completed", "Open point"),
                ("completed", "Secret"),
            ],
        )
        self.assertEqual(
            [e["visible_to_clients"] for e in results], [False, True, True, False]
        )
        self.assertEqual(results[1]["data"]["to"], "Internal plans")

        results = self.get(self.cleo, "feed/").json()["results"]
        self.assertEqual([e["action"] for e in results], ["moved", "completed"])
        self.assertTrue(all(e["visible_to_clients"] for e in results))
        self.assertNotIn("to", results[0]["data"])
        self.assertNotIn("Secret", str(results))

    def test_filters_and_scopes(self):
        other = project("Other", members=[self.ada, self.bob])
        item = ops_list(other, self.bob)
        Event.objects.all().delete()
        record(actor=self.bob, action=Action.EDITED, project=other, item=item)
        record(
            actor=self.ada,
            action=Action.COMPLETED,
            project=self.project,
            item=self.todo,
        )

        def actions(path, **params):
            return [
                e["action"]
                for e in self.get(self.ada, path, **params).json()["results"]
            ]

        self.assertEqual(actions("feed/", project_id=other.pk), ["edited"])
        self.assertEqual(actions(f"projects/{other.pk}/feed/"), ["edited"])
        self.assertEqual(actions("feed/", person_id=self.bob.pk), ["edited"])
        self.assertEqual(actions(f"people/{self.bob.pk}/feed/"), ["edited"])
        self.assertEqual(actions("feed/", action="completed"), ["completed"])
        self.assertEqual(actions("feed/", kind="list"), ["edited"])
        self.assertEqual(actions("feed/", visible_to_clients="true"), ["completed"])
        self.assertEqual(actions("feed/", since="2999-01-01"), [])
        self.assertEqual(self.get(self.ada, "feed/", kind="nope").status_code, 422)

    def test_project_and_person_feeds_take_the_other_filter(self):
        other = project("Other", members=[self.ada, self.bob])
        item = ops_list(other, self.bob)
        Event.objects.all().delete()
        record(actor=self.bob, action=Action.EDITED, project=other, item=item)
        record(actor=self.ada, action=Action.COMPLETED, project=other, item=item)
        record(
            actor=self.bob,
            action=Action.COMPLETED,
            project=self.project,
            item=self.todo,
        )

        def actors(path, **params):
            return [
                (e["actor"]["id"], e["action"])
                for e in self.get(self.ada, path, **params).json()["results"]
            ]

        self.assertEqual(
            actors(f"projects/{other.pk}/feed/", person_id=self.bob.pk),
            [(self.bob.pk, "edited")],
        )
        self.assertEqual(
            actors(f"people/{self.bob.pk}/feed/", project_id=other.pk),
            [(self.bob.pk, "edited")],
        )
        # Someone not in the project, or a hidden project: 404 as on feed/
        stranger = person("Dora")
        for path, params in [
            (f"projects/{other.pk}/feed/", {"person_id": stranger.pk}),
            (f"people/{self.bob.pk}/feed/", {"project_id": project("Y").pk}),
        ]:
            self.assertEqual(self.get(self.ada, path, **params).status_code, 404)

    def test_no_access_is_404(self):
        hidden = project("Hidden", members=[self.bob], all_access=False)
        stranger = person("Dora")
        self.assertEqual(
            self.get(self.ada, f"projects/{hidden.pk}/feed/").status_code, 404
        )
        self.assertEqual(
            self.get(self.ada, "feed/", project_id=hidden.pk).status_code, 404
        )
        self.assertEqual(
            self.get(self.cleo, f"projects/{self.project.pk}/feed/").status_code, 200
        )
        # The person filter takes whom the viewer may know (decided
        # 2026-11-22): own staff everybody, a client the members
        for user, status in [(self.ada, 200), (self.cleo, 404)]:
            self.assertEqual(
                self.get(user, f"people/{stranger.pk}/feed/").status_code, status
            )
            self.assertEqual(
                self.get(user, "feed/", person_id=stranger.pk).status_code, status
            )
        self.assertEqual(self.client.get("/api/v1/feed/").status_code, 401)

    def test_cursor_pagination(self):
        now = dt.datetime(2026, 11, 20, 12, tzinfo=dt.UTC)
        for n in range(5):
            event_at(self.ada, Action.EDITED, self.todo, now - dt.timedelta(minutes=n))
        first = self.get(self.ada, "feed/", page_size=2)
        first = first.json()
        self.assertEqual(len(first["results"]), 2)
        self.assertIsNone(first["previous"])
        seen = [e["id"] for e in first["results"]]
        cursor = cursor_of(first["next"])
        while cursor:
            page = self.get(self.ada, "feed/", page_size=2, cursor=cursor).json()
            seen += [e["id"] for e in page["results"]]
            cursor = cursor_of(page["next"])
        self.assertEqual(seen, list(Event.objects.values_list("pk", flat=True)))


def cursor_of(url):
    return parse_qs(urlsplit(url).query)["cursor"][0] if url else None


def ops_list(project, creator):
    from biwak.items import operations as ops

    return ops.create_list(project=project, title="Elsewhere", creator=creator)


class NewEventDataTest(FeedBase):
    """Edits carry what changed, unassigning is an event (specs/timeline.md);
    clients see them as they see any event"""

    def get(self, user):
        _token, secret = APIToken.create_for(user=user, title="T", access="read")
        return self.client.get(
            "/api/v1/feed/", headers={"authorization": f"Bearer {secret}"}
        ).json()["results"]

    def test_the_events_data_in_the_feed_as_staff_and_client(self):
        ops.update_todo(
            self.todo, actor=self.ada, title="Open points", due_on=dt.date(2026, 12, 1)
        )
        ops.assign(self.todo, [self.bob], actor=self.ada)
        ops.unassign(self.todo, [self.bob], actor=self.ada)
        ops.update_todo(self.secret, actor=self.ada, title="Secret plans")
        ops.assign(self.secret, [self.bob], actor=self.ada)
        ops.unassign(self.secret, [self.bob], actor=self.ada)
        for user, titles in [
            (self.ada, {"Open points", "Secret plans"}),
            (self.cleo, {"Open points"}),
        ]:
            results = self.get(user)
            self.assertEqual({e["item"]["title"] for e in results if e["item"]}, titles)
            edited = next(
                e
                for e in results
                if e["action"] == "edited" and e["item"]["title"] == "Open points"
            )
            self.assertEqual(edited["data"]["fields"], ["title", "due_on"])
            self.assertEqual(edited["data"]["due_on"], "2026-12-01")
            unassigned = next(
                e
                for e in results
                if e["action"] == "unassigned" and e["item"]["title"] == "Open points"
            )
            self.assertEqual(unassigned["data"]["assignees"], [self.bob.pk])

    def test_the_note_is_for_those_told(self):
        """ "Tell them now"'s note: the feed's pages don't show it, the API
        gave it to everybody (found 2026-11-28, verification round 2)"""
        from biwak.activity.operations import share

        share(self.todo, [self.bob], actor=self.ada, notify=True, note="Cleo haggles")
        dan = person("Dan")
        self.project.memberships.create(user=dan)
        for user, reads in [
            (self.ada, True),
            (self.bob, True),
            (dan, False),
            (self.cleo, False),
        ]:
            (event,) = [
                event for event in self.get(user) if event["action"] == "shared"
            ]
            with self.subTest(user=user):
                self.assertEqual("note" in event["data"], reads)

    def test_who_was_warned_is_for_staff(self):
        """The obsolete marking's ``warned`` (staff warned about the stale
        to-do) is left out for clients, like "Tell them now"'s note
        (decided 2026-12-04 by the user, verification round 15)"""
        from biwak.activity.api import event_out

        ops.mark_obsolete(self.todo, actor=None, warned=[self.ada.pk])
        event = Event.objects.get(action=Action.MARKED_OBSOLETE)
        self.assertEqual(event_out(event, self.bob)["data"]["warned"], [self.ada.pk])
        self.assertNotIn("warned", event_out(event, self.cleo)["data"])

    def test_a_limited_projects_list_isnt_named(self):
        """A move's trace names the target list by its title at the time
        only to who can open its project (round 2: own staff outside a
        limited project read it)"""
        limited = project("Staff matters", members=[self.ada], all_access=False)
        target = ops.create_list(project=limited, title="Zebra", creator=self.ada)
        ops.move_todos_to([self.todo], todolist=target, actor=self.ada)

        def trace(user):
            (event,) = [
                event
                for event in self.get(user)
                if event["action"] == "moved" and event["item"] is None
            ]
            return event["data"]

        self.assertEqual(trace(self.bob), {"todos": 1})
        self.assertEqual(trace(self.ada)["to"], "Zebra")
        # A list that is gone: the title at the time, as before
        Event.objects.filter(action=Action.MOVED, item=None).update(
            data={"todos": 1, "to": "Zebra", "to_id": 0}
        )
        self.assertEqual(trace(self.bob)["to"], "Zebra")

    def test_people_the_reader_may_not_know_are_left_out(self):
        """Clients learn about members only: people who aren't members (any
        more), assigned or mentioned, don't show in the events' data by ID
        either (specs/access.md)"""
        from biwak.activity import mentions
        from biwak.projects.operations import remove_member

        dan = person("Dan")
        ops.assign(self.todo, [dan, self.bob], actor=self.ada)
        ops.add_comment(
            self.todo,
            author=self.ada,
            content=f"{mentions.syntax(dan)} {mentions.syntax(self.bob)}",
        )
        ops.unassign(self.todo, [dan], actor=self.ada)
        record(
            actor=self.ada,
            action=Action.SHARED,
            project=self.project,
            item=self.todo,
            people=[dan.pk, self.bob.pk],
        )
        # Assigning made Dan a member; removed now
        remove_member(self.project, dan, actor=self.ada)
        for user, sees_dan in [(self.ada, True), (self.cleo, False)]:
            results = self.get(user)
            with self.subTest(user=user):
                for event in results:
                    for key in ["mentioned", "assigned", "people", "assignees"]:
                        if key in event["data"]:
                            self.assertEqual(
                                dan.pk in event["data"][key],
                                sees_dan,
                                (event["action"], key),
                            )
                keys = {
                    key
                    for event in results
                    for key in ["mentioned", "assigned", "people", "assignees"]
                    if key in event["data"]
                }
                self.assertTrue({"mentioned", "people", "assignees"} <= keys, keys)
                # Members stay
                self.assertTrue(
                    any(self.bob.pk in e["data"].get("people", []) for e in results)
                )

    def test_unmentioned_is_left_out(self):
        """``unmentioned`` is ``notify()``'s bookkeeping, people by ID:
        neither the feed nor the lantern shows it to anybody (found
        2026-12-02, verification round 13: clients read it)"""
        from biwak.activity import mentions

        dan = person("Dan")
        with self.captureOnCommitCallbacks(execute=True):
            comment = ops.add_comment(
                self.todo,
                author=self.ada,
                content=f"{mentions.syntax(dan)} {mentions.syntax(self.bob)}",
            )
        with self.captureOnCommitCallbacks(execute=True):
            ops.edit_comment(
                comment, actor=self.ada, content=f"{mentions.syntax(self.bob)}"
            )
        self.assertEqual(ops.comment_event(comment).data["unmentioned"], [dan.pk])
        for user in [self.ada, self.cleo]:
            (event,) = [e for e in self.get(user) if e["action"] == "commented"]
            with self.subTest(user=user):
                self.assertNotIn("unmentioned", event["data"])
        _token, secret = APIToken.create_for(user=self.bob, title="T", access="read")
        response = self.client.get(
            "/api/v1/lantern/", headers={"authorization": f"Bearer {secret}"}
        )
        (notification,) = response.json()["results"]
        self.assertEqual(notification["event"]["data"]["mentioned"], [self.bob.pk])
        self.assertNotIn("unmentioned", notification["event"]["data"])
