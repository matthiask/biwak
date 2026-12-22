import datetime as dt
import re
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext

from biwak.accounts.models import APIToken
from biwak.activity.models import Mention
from biwak.checkins import operations as ops
from biwak.checkins.models import Mode, Occurrence, Question, QuestionMail
from biwak.checkins.support import CheckinTestCase, on_the_checkins_day
from biwak.items import editing, operations as item_ops
from biwak.items.models import Item
from biwak.organizations import activation
from biwak.reactions import operations as reactions_ops
from biwak.richtext import checklists
from biwak.test_utils import person, project


class APITestCase(CheckinTestCase):
    def setUp(self):
        super().setUp()
        self.shared = self.question(
            "Shared question", visible=True, people=[self.ada, self.cleo]
        )
        self.run_at("2027-03-22 09:00")
        self.first = Occurrence.objects.filter(question__item=self.item).get()
        self.sent()

    def api(self, user, access="write"):
        _token, secret = APIToken.create_for(user=user, title="Test", access=access)
        return {"authorization": f"Bearer {secret}"}

    def get(self, user, path, **params):
        return self.client.get(f"/api/v1/{path}", params, headers=self.api(user))

    def send(self, method, user, path, data=None, access="write"):
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data or {},
            content_type="application/json",
            headers=self.api(user, access),
        )

    def post(self, user, path, data=None, **kwargs):
        return self.send("post", user, path, data, **kwargs)

    def patch(self, user, path, data=None):
        return self.send("patch", user, path, data)


@on_the_checkins_day
class QuestionsAPITest(APITestCase):
    def test_list(self):
        data = self.get(self.ada, f"projects/{self.project.pk}/checkins/").json()
        self.assertEqual(
            [q["title"] for q in data], ["How are you?", "Shared question"]
        )
        question = data[0]
        self.assertEqual(question["rule"], "FREQ=WEEKLY;BYDAY=MO")
        self.assertEqual(question["schedule_description"], "every Monday")
        self.assertEqual(question["time_of_day"], "09:00:00")
        self.assertNotIn("time_zone", question, "the installation's only")
        self.assertNotIn("remind_after", question, "no reminders")
        self.assertEqual(
            sorted(p["short_name"] for p in question["people"]), ["Ada", "Bob"]
        )
        self.assertFalse(question["paused"])
        self.assertFalse(question["visible_to_clients"])
        self.assertTrue(data[1]["visible_to_clients"])
        self.assertEqual(question["latest_occurrence_id"], self.first.pk)
        self.assertEqual(question["mail"], "summary")
        self.assertEqual(question["next_at"], "2027-03-29T07:00:00Z")
        self.assertEqual(question["kind"], "question")
        self.assertEqual(
            question["url"], f"https://biwak.example.org/questions/{question['id']}/"
        )

    def test_a_client_gets_visible_questions_only(self):
        data = self.get(self.cleo, f"projects/{self.project.pk}/checkins/").json()
        self.assertEqual([q["title"] for q in data], ["Shared question"])
        self.assertEqual(
            self.get(self.cleo, f"checkins/{self.item.pk}/").status_code, 404
        )
        self.assertEqual(
            self.get(self.cleo, f"checkins/{self.shared.pk}/").status_code, 200
        )

    def test_somebody_elses_project_is_404(self):
        other = project("Secret", all_access=False)
        self.assertEqual(
            self.get(self.ada, f"projects/{other.pk}/checkins/").status_code, 404
        )
        self.assertEqual(
            self.post(
                self.ada,
                f"projects/{other.pk}/checkins/",
                {"title": "x", "schedule": "weekly", "time_of_day": "09:00"},
            ).status_code,
            404,
        )

    def test_create(self):
        response = self.post(
            self.ada,
            f"projects/{self.project.pk}/checkins/",
            {
                "title": "What did you read?",
                "schedule": "weekly",
                "starts_on": "2027-03-26",
                "time_of_day": "08:30",
                "people": [self.ada.pk, self.bob.pk],
            },
        )
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        self.assertEqual(data["rule"], "FREQ=WEEKLY;BYDAY=FR")
        self.assertEqual(len(data["people"]), 2)
        self.assertEqual(data["creator"]["short_name"], "Ada")
        self.assertIsNotNone(data["next_at"])

    def test_create_defaults(self):
        data = self.post(
            self.ada,
            f"projects/{self.project.pk}/checkins/",
            {"title": "Defaults", "schedule": "FREQ=DAILY", "time_of_day": "09:00"},
        ).json()
        self.assertEqual(data["starts_on"], dt.date.today().isoformat())
        data = self.post(
            self.ada,
            f"projects/{self.project.pk}/checkins/",
            {
                "title": "Weekdays",
                "schedule": "weekdays",
                "time_of_day": "09:00",
            },
        ).json()
        self.assertEqual(data["rule"], "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR")

    def test_create_mistakes(self):
        base = {"title": "Bad", "schedule": "weekly", "time_of_day": "09:00"}
        for changes in [
            {"schedule": "sometimes"},
            {"schedule": "FREQ=HOURLY"},
            {"people": [999999]},
            {"people": [self.cleo.pk]},  # internal
            {"time_of_day": "late"},
            # Looped forever (INTERVAL=0) or never asked (a huge interval)
            {"schedule": "FREQ=DAILY;INTERVAL=0"},
            {"schedule": "FREQ=DAILY;INTERVAL=99999999999"},
            {"schedule": "FREQ=MONTHLY;BYMONTHDAY=0"},
            # A 500 (DataError) or an empty title
            {"title": "x" * 501},
            {"title": "   "},
        ]:
            response = self.post(
                self.ada, f"projects/{self.project.pk}/checkins/", base | changes
            )
            self.assertIn(response.status_code, {400, 422}, changes)
        self.assertFalse(Item.objects.filter(title="Bad").exists())

    def test_create_for_clients_on_visible_questions(self):
        data = self.post(
            self.ada,
            f"projects/{self.project.pk}/checkins/",
            {
                "title": "With a client", "schedule": "weekly", "time_of_day": "09:00",
                "people": [self.cleo.pk], "visible_to_clients": True,
            },
        ).json()  # fmt: skip
        self.assertTrue(data["visible_to_clients"])
        self.assertEqual(data["people"][0]["short_name"], "Cleo")

    def test_clients_and_read_only_tokens_cant_write(self):
        path = f"projects/{self.project.pk}/checkins/"
        body = {"title": "Mine", "schedule": "weekly", "time_of_day": "09:00"}
        self.assertEqual(self.post(self.cleo, path, body).status_code, 403)
        self.assertEqual(
            self.patch(
                self.cleo, f"checkins/{self.shared.pk}/", {"title": "x"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.post(self.ada, path, body, access="read").status_code, 403
        )
        self.assertFalse(Item.objects.filter(title="Mine").exists())

    def test_only_times_without_an_offset(self):
        """Found 2026-12-20 (verification round 37): "09:00+05:00" was
        stored as 09:00 in the installation's time zone; strict like the
        dates, ninja's 422"""
        path = f"projects/{self.project.pk}/checkins/"
        base = {"title": "Timed", "schedule": "weekly"}
        for time in ["09:00+05:00", "09:00Z", "9:00", "0900", 32400, "09:00:00.5"]:
            with self.subTest(time=time):
                response = self.post(self.ada, path, base | {"time_of_day": time})
                self.assertEqual(response.status_code, 422, response.content)
                response = self.patch(
                    self.ada, f"checkins/{self.item.pk}/", {"time_of_day": time}
                )
                self.assertEqual(response.status_code, 422, response.content)
        self.assertFalse(Item.objects.filter(title="Timed").exists())
        for time, stored in [("07:30", "07:30:00"), ("07:30:15", "07:30:15")]:
            response = self.post(self.ada, path, base | {"time_of_day": time})
            self.assertEqual(response.status_code, 201, response.content)
            self.assertEqual(response.json()["time_of_day"], stored)
            response = self.patch(
                self.ada, f"checkins/{self.item.pk}/", {"time_of_day": time}
            )
            self.assertEqual(response.json()["time_of_day"], stored)

    def test_the_schema_documents_times_without_an_offset(self):
        """Found 2026-12-21 (verification round 38): documented as
        ``format: time``, which RFC 3339 reads with an offset"""
        from biwak.api import api

        schema = api.get_openapi_schema()["components"]["schemas"]
        time = schema["QuestionIn"]["properties"]["time_of_day"]
        self.assertNotIn("format", time)
        self.assertEqual(time["type"], "string")
        pattern = re.compile(time["pattern"])
        for good in ["07:30", "07:30:15", "23:59"]:
            self.assertTrue(pattern.search(good), good)
        for bad in ["09:00+05:00", "09:00Z", "9:00", "24:00", "07:30:15.5"]:
            self.assertFalse(pattern.search(bad), bad)

    def test_update(self):
        response = self.patch(
            self.ada,
            f"checkins/{self.item.pk}/",
            {
                "title": "How is it going?", "schedule": "biweekly",
                "starts_on": "2027-03-22", "time_of_day": "10:00",
                "people": [self.bob.pk],
            },
        )  # fmt: skip
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data["title"], "How is it going?")
        self.assertEqual(data["rule"], "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO")
        self.assertEqual(data["time_of_day"], "10:00:00")
        self.assertEqual([p["short_name"] for p in data["people"]], ["Bob"])

    def test_the_first_date_at_most_a_year_ago(self):
        """When it's set or changed (decided 2026-11-28 by the user,
        verification)"""
        response = self.post(
            self.ada,
            f"projects/{self.project.pk}/checkins/",
            {
                "title": "Old",
                "schedule": "weekly",
                "starts_on": "2020-01-06",
                "time_of_day": "09:00",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["detail"],
            "The first date can be at most a year in the past.",
        )
        response = self.patch(
            self.ada, f"checkins/{self.item.pk}/", {"starts_on": "2020-01-06"}
        )
        self.assertEqual(response.status_code, 400)
        Question.objects.filter(item=self.item).update(starts_on=dt.date(2020, 1, 6))
        response = self.patch(
            self.ada,
            f"checkins/{self.item.pk}/",
            {"starts_on": "2020-01-06", "title": "Kept"},
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_the_first_date_within_20_years(self):
        """Like due and start dates (decided 2026-12-02 by the user,
        verification round 13)"""
        response = self.post(
            self.ada,
            f"projects/{self.project.pk}/checkins/",
            {
                "title": "Far",
                "schedule": "weekly",
                "starts_on": "2047-03-20",
                "time_of_day": "09:00",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["detail"], "Dates must be within 20 years of today."
        )
        response = self.patch(
            self.ada, f"checkins/{self.item.pk}/", {"starts_on": "9999-12-31"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Item.objects.filter(title="Far").exists())

    def test_the_importer_brings_basecamps_first_date(self):
        from biwak.activity.operations import importing

        with importing():
            item = self.question("Imported", starts_on=dt.date(2020, 1, 6))
        self.assertEqual(item.question.starts_on, dt.date(2020, 1, 6))

    def test_update_keeps_people_asked_who_were_deactivated(self):
        # Kept, not added (decided 2026-11-28), like the edit form
        activation.deactivate([self.bob], actor=person("Root", is_admin=True))
        response = self.patch(
            self.ada,
            f"checkins/{self.item.pk}/",
            {"people": [self.ada.pk, self.bob.pk]},
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(set(self.item.question.people.all()), {self.ada, self.bob})
        response = self.patch(
            self.ada,
            f"checkins/{self.shared.pk}/",
            {"people": [self.ada.pk, self.bob.pk]},
        )
        self.assertEqual(response.status_code, 400)
        response = self.post(
            self.ada,
            f"projects/{self.project.pk}/checkins/",
            {"title": "x", "schedule": "weekly", "time_of_day": "09:00",
             "people": [self.bob.pk]},
        )  # fmt: skip
        self.assertEqual(response.status_code, 400)

    def test_people_asked_say_whether_theyre_asked(self):
        """Deactivated people and those who can't see the question stay
        among the people asked but aren't asked (decided 2026-11-28)"""
        activation.deactivate([self.bob], actor=person("Root", is_admin=True))
        item_ops.set_visibility(
            Item.objects.get(pk=self.shared.pk), visible=False, actor=self.ada
        )
        data = self.get(self.ada, f"projects/{self.project.pk}/checkins/").json()
        asked = {
            (question["title"], p["short_name"]): p["asked"]
            for question in data
            for p in question["people"]
        }
        self.assertEqual(
            asked,
            {
                ("How are you?", "Ada"): True,
                ("How are you?", "Bob"): False,
                ("Shared question", "Ada"): True,
                ("Shared question", "Cleo"): False,
            },
        )
        data = self.get(self.ada, f"checkins/{self.shared.pk}/").json()
        self.assertEqual(
            {p["short_name"]: p["asked"] for p in data["people"]},
            {"Ada": True, "Cleo": False},
        )

    def test_rules_are_stored_canonical(self):
        """However it's written (decided 2026-11-21)"""
        data = self.patch(
            self.ada,
            f"checkins/{self.item.pk}/",
            {"schedule": "BYDAY=TH,MO;FREQ=WEEKLY;INTERVAL=1"},
        ).json()
        self.assertEqual(data["rule"], "FREQ=WEEKLY;BYDAY=MO,TH")
        self.item.question.refresh_from_db()
        self.assertEqual(self.item.question.rule, "FREQ=WEEKLY;BYDAY=MO,TH")
        data = self.post(
            self.ada,
            f"projects/{self.project.pk}/checkins/",
            {"title": "x", "schedule": "freq=daily;wkst=mo", "time_of_day": "09:00"},
        ).json()
        self.assertEqual(data["rule"], "FREQ=DAILY")

    def test_update_checks_the_title(self):
        for title in ["", "   ", "x" * 501]:
            response = self.patch(
                self.ada, f"checkins/{self.item.pk}/", {"title": title}
            )
            self.assertIn(response.status_code, {400, 422}, title)
        self.item.refresh_from_db()
        self.assertEqual(self.item.title, "How are you?")

    def test_update_refuses_a_schedule_which_hangs(self):
        for schedule in ["FREQ=DAILY;INTERVAL=0", "FREQ=DAILY;INTERVAL=-1"]:
            response = self.patch(
                self.ada, f"checkins/{self.item.pk}/", {"schedule": schedule}
            )
            self.assertEqual(response.status_code, 400, schedule)

    def test_update_leaves_out_what_doesnt_change(self):
        data = self.patch(
            self.ada, f"checkins/{self.item.pk}/", {"title": "New"}
        ).json()
        self.assertEqual(data["rule"], "FREQ=WEEKLY;BYDAY=MO")
        self.assertEqual(len(data["people"]), 2)
        for body in [
            {"title": None},
            {"title": ""},
            {"schedule": None},
            {"time_of_day": None},
        ]:
            self.assertIn(
                self.patch(self.ada, f"checkins/{self.item.pk}/", body).status_code,
                {400, 422},
            )
        for body in [{"schedule": "FREQ=SECONDLY"}]:
            self.assertEqual(
                self.patch(self.ada, f"checkins/{self.item.pk}/", body).status_code,
                400,
                body,
            )

    def test_people_null_is_refused(self):
        response = self.patch(self.ada, f"checkins/{self.item.pk}/", {"people": None})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.item.question.people.count(), 2)

    def test_paused_null_is_refused(self):
        """Like the other nulls (verification round 6: ignored)"""
        response = self.patch(
            self.ada, f"checkins/{self.item.pk}/", {"title": "New", "paused": None}
        )
        self.assertEqual(response.status_code, 400)
        self.item.refresh_from_db()
        self.assertEqual(self.item.title, "How are you?")

    def test_clients_get_404_before_403(self):
        """A client can't learn that a project or question exists"""
        other = project("Secret", members=[self.ada])
        body = {"title": "x", "schedule": "weekly", "time_of_day": "09:00"}
        self.assertEqual(
            self.post(self.cleo, f"projects/{other.pk}/checkins/", body).status_code,
            404,
        )
        self.assertEqual(
            self.patch(
                self.cleo, f"checkins/{self.item.pk}/", {"title": "x"}
            ).status_code,
            404,
        )

    def test_update_is_one_transaction(self):
        with mock.patch.object(ops, "pause", side_effect=ValueError("No")):
            response = self.patch(
                self.ada, f"checkins/{self.item.pk}/", {"title": "New", "paused": True}
            )
        self.assertEqual(response.status_code, 400)
        self.item.refresh_from_db()
        self.assertEqual(self.item.title, "How are you?")

    def test_pause_and_resume(self):
        data = self.patch(
            self.ada, f"checkins/{self.item.pk}/", {"paused": True}
        ).json()
        self.assertTrue(data["paused"])
        self.assertIsNone(data["next_at"])
        self.assertEqual(
            self.run_at("2027-03-29 09:00")["asked"], 1, "only the other one"
        )
        data = self.patch(
            self.ada, f"checkins/{self.item.pk}/", {"paused": False}
        ).json()
        self.assertFalse(data["paused"])
        self.assertIsNotNone(data["next_at"])

    def test_resuming_all_of_a_project(self):
        ops.pause(self.item, actor=self.ada)
        ops.pause(self.shared, actor=self.ada)
        path = f"projects/{self.project.pk}/checkins/resume/"
        data = self.post(self.ada, path).json()
        self.assertEqual(
            [q["title"] for q in data], ["How are you?", "Shared question"]
        )
        self.assertTrue(all(not q["paused"] and q["next_at"] for q in data))
        self.assertEqual(self.post(self.ada, path).json(), [], "nothing paused")

    def test_resuming_all_needs_staff_and_write_access(self):
        ops.pause(self.item, actor=self.ada)
        path = f"projects/{self.project.pk}/checkins/resume/"
        self.assertEqual(self.post(self.cleo, path).status_code, 403)
        self.assertEqual(self.post(self.ada, path, access="read").status_code, 403)
        self.assertTrue(Question.objects.get(item=self.item).is_paused)
        # A project a client can't see doesn't exist for them
        other = project("Secret", members=[self.ada])
        self.assertEqual(
            self.post(self.cleo, f"projects/{other.pk}/checkins/resume/").status_code,
            404,
        )

    def test_trashing_through_the_items_endpoint(self):
        response = self.client.delete(
            f"/api/v1/items/{self.item.pk}/", headers=self.api(self.ada)
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.get(self.ada, f"checkins/{self.item.pk}/").status_code, 404
        )

    def test_the_visibility_switch(self):
        self.send(
            "put",
            self.ada,
            f"items/{self.item.pk}/visibility/",
            {"visible_to_clients": True, "show_to_clients": True},
        )
        self.assertEqual(
            self.get(self.cleo, f"checkins/{self.item.pk}/").status_code, 200
        )


class AnswersAPITest(APITestCase):
    def test_access_lost_meanwhile(self):
        """Between the endpoint's check and the operation: 410 for what
        the person can't see anymore (gone meanwhile, decided 2026-11-29 by
        the user, verification round 9: a 404 before), 403 when they see
        it but can't answer, as the check answers (found 2026-11-29,
        verification round 7: a 500)"""
        original = ops.answer

        def made_internal(item, **kwargs):
            item_ops.set_visibility(
                Item.objects.get(pk=item.pk), visible=False, actor=self.ada
            )
            return original(item, **kwargs)

        path = f"checkins/{self.shared.pk}/answer/"
        with mock.patch.object(ops, "answer", made_internal):
            response = self.post(self.cleo, path, {"content": "Fine"})
        self.assertEqual(response.status_code, 410, response.content)
        item_ops.set_visibility(self.shared, visible=True, actor=self.ada)
        with mock.patch.object(ops, "can_answer", side_effect=[True, False, False]):
            response = self.post(self.cleo, path, {"content": "Fine"})
        self.assertEqual(
            (response.status_code, response.json()["detail"]),
            (403, "You can't answer this question."),
        )
        self.assertFalse(Item.objects.filter(kind="answer").exists())

    def test_answer_and_change_it(self):
        response = self.post(
            self.ada, f"checkins/{self.item.pk}/answer/", {"content": "Fine **really**"}
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data["content"], "Fine **really**")
        self.assertIn("<strong>really</strong>", data["content_html"])
        self.assertEqual(data["author"]["short_name"], "Ada")
        self.assertEqual(data["occurrence_id"], self.first.pk)
        self.assertEqual(data["kind"], "answer")
        self.assertEqual(data["parent_id"], self.item.pk)
        again = self.post(
            self.ada, f"checkins/{self.item.pk}/answer/", {"content": "Better"}
        ).json()
        self.assertEqual(again["id"], data["id"])
        self.assertEqual(Item.objects.filter(kind="answer").count(), 1)

    def test_a_tick_meanwhile_isnt_undone(self):
        """``base_version``, the answer's ``version`` as read: ticked since,
        answering again is a 409 like a doc's edit, as the page's form
        refuses it; without it, saved as before (decided 2026-12-21,
        verification round 38)"""
        for question, author, ticker in [
            (self.item, self.ada, self.bob),
            (self.shared, self.cleo, self.ada),
        ]:
            path = f"checkins/{question.pk}/answer/"
            data = self.post(author, path, {"content": "- [ ] Tent"}).json()
            listed = self.get(author, f"checkins/{question.pk}/occurrences/").json()
            version = listed["results"][0]["answers"][0]["version"]
            self.assertEqual(version, data["version"])
            answer = Item.objects.get(pk=data["id"])
            item_ops.tick(
                answer,
                actor=ticker,
                index=0,
                version=checklists.text_hash("- [ ] Tent"),
            )
            response = self.post(
                author, path, {"content": "- [ ] Tent, big", "base_version": version}
            )
            self.assertEqual(response.status_code, 409, response.content)
            self.assertIn("Changed by", response.json()["detail"])
            answer.answer.refresh_from_db()
            self.assertEqual(answer.answer.content, "- [x] Tent")
            # The version as it is now, or none
            version = editing.version(answer)
            response = self.post(
                author, path, {"content": "- [x] Tent, big", "base_version": version}
            )
            self.assertEqual(response.status_code, 200, response.content)
            response = self.post(author, path, {"content": "- [ ] Tent"})
            self.assertEqual(response.status_code, 200, response.content)
            answer.answer.refresh_from_db()
            self.assertEqual(answer.answer.content, "- [ ] Tent")

    def test_renaming_the_question_leaves_the_version(self):
        """The answer's title is the question's: renaming it made every open
        edit of an answer stale (found 2026-12-22, verification round 39).
        The version is the one ticking uses."""
        path = f"checkins/{self.item.pk}/answer/"
        data = self.post(self.ada, path, {"content": "- [ ] Tent"}).json()
        answer = Item.objects.get(pk=data["id"])
        self.assertEqual(data["version"], checklists.text_hash("- [ ] Tent"))
        self.assertEqual(data["version"], editing.version(answer))
        ops.update_question(self.item, actor=self.bob, title="Renamed?")
        self.assertEqual(data["version"], editing.version(answer))
        response = self.post(
            self.ada, path, {"content": "Stove", "base_version": data["version"]}
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_a_version_without_an_answer_to_edit(self):
        """Trashed since it was read: answered anew, as on the page (decided
        2026-12-22 by the user, verification round 39)"""
        path = f"checkins/{self.shared.pk}/answer/"
        first = self.post(self.cleo, path, {"content": "Tent"}).json()
        item_ops.trash(Item.objects.get(pk=first["id"]), actor=self.cleo)
        response = self.post(
            self.cleo, path, {"content": "Stove", "base_version": first["version"]}
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotEqual(response.json()["id"], first["id"])
        self.assertEqual(response.json()["content"], "Stove")

    def test_answer_an_older_occurrence_and_mentions(self):
        self.run_at("2027-03-29 09:00")
        data = self.post(
            self.ada,
            f"checkins/{self.item.pk}/answer/",
            {
                "content": "Back then, thanks @bob@example.org",
                "occurrence_id": self.first.pk,
            },
        ).json()
        self.assertEqual(data["occurrence_id"], self.first.pk)
        self.assertIn(f"(person:{self.bob.pk})", data["content"])

    def test_clients_mention_members_only(self):
        """Not staff who see the project because it's all-access
        (specs/access.md)"""
        dora = person("Dora")
        data = self.post(
            self.cleo,
            f"checkins/{self.shared.pk}/answer/",
            {"content": f"@Dora, [@x](person:{dora.pk}) and @Ada"},
        ).json()
        self.assertTrue(data["content"].startswith("@Dora, "), data["content"])
        self.assertIn(f"(person:{self.ada.pk})", data["content"])
        self.assertNotIn("Dora Example", data["content_html"])
        answer = Item.objects.get(pk=data["id"])
        self.assertFalse(Mention.objects.filter(item=answer, user=dora).exists())
        self.assertTrue(Mention.objects.filter(item=answer, user=self.ada).exists())

    def test_mistakes(self):
        path = f"checkins/{self.item.pk}/answer/"
        self.assertEqual(self.post(self.ada, path, {"content": "  "}).status_code, 400)
        self.assertEqual(
            self.post(
                self.ada, path, {"content": "x", "occurrence_id": 999999}
            ).status_code,
            404,
        )
        other = Occurrence.objects.filter(question__item=self.shared).get()
        self.assertEqual(
            self.post(
                self.ada, path, {"content": "x", "occurrence_id": other.pk}
            ).status_code,
            404,
        )
        new = self.question("New", people=[self.ada])
        self.assertEqual(
            self.post(
                self.ada, f"checkins/{new.pk}/answer/", {"content": "Too early"}
            ).status_code,
            400,
        )

    def test_anybody_who_can_see_it(self):
        """Asked or not (decided 2026-11-21)"""
        dora = person("Dora")
        self.assertEqual(
            self.post(
                dora, f"checkins/{self.item.pk}/answer/", {"content": "Hi"}
            ).status_code,
            200,
        )
        # A client: the internal question doesn't exist for them
        self.assertEqual(
            self.post(
                self.cleo, f"checkins/{self.item.pk}/answer/", {"content": "Hi"}
            ).status_code,
            404,
        )
        data = self.post(
            self.cleo, f"checkins/{self.shared.pk}/answer/", {"content": "Hi"}
        ).json()
        self.assertTrue(data["visible_to_clients"])

    def test_read_only_tokens_cant_answer(self):
        response = self.post(
            self.ada,
            f"checkins/{self.item.pk}/answer/",
            {"content": "Hi"},
            access="read",
        )
        self.assertEqual(response.status_code, 403)

    def test_occurrences_with_answers(self):
        ops.answer(self.item, user=self.ada, content="One")
        self.run_at("2027-03-29 09:00")
        ops.answer(self.item, user=self.bob, content="Two")
        data = self.get(self.ada, f"checkins/{self.item.pk}/occurrences/").json()
        self.assertEqual(
            [o["date"] for o in data["results"]], ["2027-03-29", "2027-03-22"]
        )
        latest, older = data["results"]
        self.assertEqual([a["content"] for a in latest["answers"]], ["Two"])
        self.assertEqual([a["content"] for a in older["answers"]], ["One"])
        self.assertEqual([p["short_name"] for p in latest["missing"]], ["Ada"])
        self.assertIsNone(older["missing"])
        self.assertIsNone(data["next"])

    def test_occurrences_paginate(self):
        for n in range(4):
            self.run_at(f"2027-04-{5 + 7 * n:02d} 09:00")
        data = self.get(
            self.ada, f"checkins/{self.item.pk}/occurrences/", page_size=2
        ).json()
        self.assertEqual(len(data["results"]), 2)
        self.assertIsNotNone(data["next"])
        seen = [o["id"] for o in data["results"]]
        cursor = data["next"].split("cursor=")[1].split("&")[0]
        from urllib.parse import unquote

        data = self.get(
            self.ada,
            f"checkins/{self.item.pk}/occurrences/",
            page_size=2,
            cursor=unquote(cursor),
        ).json()
        seen += [o["id"] for o in data["results"]]
        self.assertEqual(len(set(seen)), 4)
        self.assertEqual(seen, sorted(seen, reverse=True))

    def test_occurrences_of_one_person(self):
        ops.answer(self.item, user=self.ada, content="Ada's")
        ops.answer(self.item, user=self.bob, content="Bob's")
        self.run_at("2027-03-29 09:00")
        data = self.get(
            self.ada, f"checkins/{self.item.pk}/occurrences/", person_id=self.bob.pk
        ).json()
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(
            [a["content"] for a in data["results"][0]["answers"]], ["Bob's"]
        )

    def test_clients_ask_only_about_members(self):
        outsider = person("Dora")  # all-access projects: staff need no membership
        ops.set_people(self.shared, [self.ada, self.cleo, outsider], actor=self.ada)
        ops.answer(self.shared, user=outsider, content="Dora's")
        path = f"checkins/{self.shared.pk}/occurrences/"
        self.assertEqual(
            self.get(self.cleo, path, person_id=outsider.pk).status_code, 404
        )
        self.assertEqual(
            self.get(self.ada, path, person_id=outsider.pk).status_code, 200
        )
        self.assertEqual(
            self.get(self.cleo, path, person_id=self.ada.pk).status_code, 200
        )

    def test_clients_dont_see_internal_answers(self):
        ops.answer(self.shared, user=self.cleo, content="Client answer")
        ops.answer(self.item, user=self.ada, content="Internal answer")
        data = self.get(self.cleo, f"checkins/{self.shared.pk}/occurrences/").json()
        self.assertEqual(data["results"][0]["answers"][0]["content"], "Client answer")
        self.assertEqual(
            self.get(self.cleo, f"checkins/{self.item.pk}/occurrences/").status_code,
            404,
        )

    def test_clients_dont_see_staff_who_arent_members(self):
        outsider = person("Dora")  # all-access projects: staff need no membership
        ops.set_people(self.shared, [self.ada, self.cleo, outsider], actor=self.ada)
        self.run_at("2027-03-29 09:00")

        def names(user):
            question = self.get(user, f"checkins/{self.shared.pk}/").json()
            occurrences = self.get(user, f"checkins/{self.shared.pk}/occurrences/")
            latest = occurrences.json()["results"][0]
            return (
                {p["short_name"] for p in question["people"]},
                {p["short_name"] for p in latest["missing"]},
            )

        self.assertEqual(names(self.cleo), ({"Ada", "Cleo"}, {"Ada", "Cleo"}))
        self.assertEqual(
            names(self.ada), ({"Ada", "Cleo", "Dora"}, {"Ada", "Cleo", "Dora"})
        )
        listed = self.get(self.cleo, f"projects/{self.project.pk}/checkins/").json()
        self.assertNotIn("Dora", str(listed))

    def test_comments_on_answers_use_the_comment_endpoints(self):
        answer = self.post(
            self.ada, f"checkins/{self.item.pk}/answer/", {"content": "Fine"}
        ).json()
        response = self.post(
            self.bob, f"items/{answer['id']}/comments/", {"content": "Glad"}
        )
        self.assertEqual(response.status_code, 201)
        comments = self.get(self.ada, f"items/{answer['id']}/comments/").json()
        self.assertEqual(comments["results"][0]["content"], "Glad")
        self.assertEqual(
            self.post(
                self.bob, f"items/{self.item.pk}/comments/", {"content": "x"}
            ).status_code,
            400,
        )

    def test_mail_mode(self):
        path = f"checkins/{self.item.pk}/mail/"
        self.assertEqual(self.get(self.bob, path).json()["mode"], "summary")
        response = self.send("put", self.bob, path, {"mode": "each"})
        self.assertEqual(response.json(), {"question_id": self.item.pk, "mode": "each"})
        self.assertEqual(QuestionMail.objects.get().mode, Mode.EACH)
        self.assertEqual(
            self.get(self.bob, f"checkins/{self.item.pk}/").json()["mail"], "each"
        )
        self.assertEqual(self.get(self.ada, path).json()["mode"], "summary")
        self.assertEqual(
            self.send("put", self.bob, path, {"mode": "sometimes"}).status_code, 422
        )
        self.assertEqual(
            self.send("put", self.cleo, path, {"mode": "each"}).status_code, 404
        )

    def test_due(self):
        data = self.get(self.ada, "me/checkins/due/").json()
        self.assertEqual(
            sorted(d["title"] for d in data), ["How are you?", "Shared question"]
        )
        item = next(d for d in data if d["title"] == "How are you?")
        self.assertEqual(item["occurrence_id"], self.first.pk)
        self.assertEqual(item["date"], "2027-03-22")
        self.assertEqual(item["project_name"], "Website")
        self.assertEqual(
            item["url"],
            f"https://biwak.example.org/questions/{self.item.pk}/answer/?occurrence={self.first.pk}",
        )
        self.post(self.ada, f"checkins/{self.item.pk}/answer/", {"content": "x"})
        data = self.get(self.ada, "me/checkins/due/").json()
        self.assertEqual([d["title"] for d in data], ["Shared question"])
        data = self.get(self.ada, "me/checkins/due/", project_id=self.project.pk).json()
        self.assertEqual(len(data), 1)
        # A client's: only what they see
        data = self.get(self.cleo, "me/checkins/due/").json()
        self.assertEqual([d["title"] for d in data], ["Shared question"])
        item_ops.set_visibility(
            Item.objects.get(pk=self.shared.pk), visible=False, actor=self.ada
        )
        self.assertEqual(self.get(self.cleo, "me/checkins/due/").json(), [])


class QueriesTest(APITestCase):
    """The lists take the same number of queries for any number of rows"""

    def queries(self, user, path):
        headers = self.api(user)
        with CaptureQueriesContext(connection) as context:
            response = self.client.get(f"/api/v1/{path}", headers=headers)
        self.assertEqual(response.status_code, 200)
        return len(context)

    def test_question_list(self):
        path = f"projects/{self.project.pk}/checkins/"
        few = {user: self.queries(user, path) for user in [self.ada, self.cleo]}
        for n in range(3):
            item = self.question(
                f"More {n}", visible=True, people=[self.ada, self.bob, self.cleo]
            )
            ops.set_mail_mode(item, user=self.ada, mode=Mode.EACH)
            ops.set_mail_mode(item, user=self.cleo, mode=Mode.EACH)
        self.run_at("2027-03-29 09:00")
        for user, count in few.items():
            self.assertEqual(self.queries(user, path), count, user)

    def test_occurrence_list(self):
        path = f"checkins/{self.shared.pk}/occurrences/"
        ops.answer(self.shared, user=self.ada, content="One")
        few = {user: self.queries(user, path) for user in [self.ada, self.cleo]}
        for date in ["2027-03-29", "2027-04-05", "2027-04-12"]:
            self.run_at(f"{date} 09:00")
            answer = ops.answer(self.shared, user=self.ada, content="Again")
            ops.answer(self.shared, user=self.cleo, content="Me too")
            reactions_ops.add_reaction(self.cleo, "👍", item=answer)
        for user, count in few.items():
            self.assertEqual(self.queries(user, path), count, user)
