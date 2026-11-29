"""Pages answering an operation's ``Gone`` with a 404 (out of sight, as a
reload shows) answer ``MovedAway``, moved to another project meanwhile,
with the spec's 410 saying so (found 2026-11-29, verification round 11;
specs/access.md, "Where an item is now")"""

from unittest import mock

from django.test import TestCase

from biwak.items import operations as ops
from biwak.test_utils import person, project


def moved_away(*args, **kwargs):
    raise ops.MovedAway


class MovedAwayPagesTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.p = project(members=[self.ada, self.bob])
        self.list = ops.create_list(project=self.p, title="Chores", creator=self.ada)
        self.todo = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        self.client.force_login(self.ada)

    def assertMovedAway(self, response):
        self.assertContains(
            response,
            "It was moved to another project meanwhile: nothing was changed.",
            status_code=410,
        )

    def test_subscribing(self):
        with mock.patch("biwak.items.views.subscribe_oneself", moved_away):
            response = self.client.post(
                f"/items/{self.todo.pk}/subscription/", {"subscribe": "1"}
            )
        self.assertMovedAway(response)

    def test_reactions(self):
        with mock.patch("biwak.reactions.operations.toggle_reaction", moved_away):
            response = self.client.post(
                f"/items/{self.todo.pk}/reactions/", {"content": "👍"}
            )
        self.assertMovedAway(response)

    def test_adding_subscribers(self):
        with mock.patch("biwak.activity.views.share", moved_away):
            response = self.client.post(
                f"/items/{self.todo.pk}/subscribers/",
                {"people": [self.bob.pk], "note": ""},
            )
        self.assertMovedAway(response)

    def test_a_new_doc_in_a_folder(self):
        folder = ops.create_folder(project=self.p, title="Specs", creator=self.ada)
        with mock.patch.object(ops, "create_draft", moved_away):
            response = self.client.get(
                f"/projects/{self.p.pk}/docs/new/?folder={folder.pk}"
            )
        self.assertMovedAway(response)

    def test_out_of_sight_stays_404(self):
        def gone(*args, **kwargs):
            raise ops.Gone

        with mock.patch("biwak.items.views.subscribe_oneself", gone):
            response = self.client.post(
                f"/items/{self.todo.pk}/subscription/", {"subscribe": "1"}
            )
        self.assertEqual(response.status_code, 404)
