"""The People page (specs/organizations.md, decided 2026-11-21)"""

import json
import re
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from biwak.test_utils import external, organization, person, project


class PeoplePageTest(TestCase):
    def setUp(self):
        self.own = organization("Example Team", is_own=True)
        self.root = person("Root", is_admin=True)
        self.ada = person("Ada")
        self.zed = person("Zed", is_active=False)
        self.cleo = person("Cleo", client=True, organization="Zebra Clients")
        self.dora = person("Dora", client=True, organization="Zebra Clients")
        self.pia = external("Pia", organization_name="Alpine Agency")
        self.finn = person("Finn", organization=None)  # a freelancer
        self.ivy = person("Ivy", client=True, organization=None)
        self.camp = project("Camp", members=[self.ada, self.pia, self.cleo])

    def page(self, user):
        self.client.force_login(user)
        response = self.client.get("/people/")
        self.assertEqual(response.status_code, 200)
        return response

    def headings_and_names(self, response):
        """The groups' headings and names in the page's order"""
        html = response.content.decode()
        main = html.split("<main", 1)[1].split("</main>", 1)[0]
        return [
            (m[0] or m[1]).strip()
            for m in re.findall(
                r'<h2 class="h5">\s*(?:<a [^>]*>)?([^<]*)|data-kb-row\s*>\s*<div[^>]*>\s*<[^>]*>[^<]*(?:</span>|<img[^>]*>)\s*<div>\s*(?:<a [^>]*>)?([^<\n]*)',
                main,
            )
        ]

    def test_own_staff_see_the_active_people_in_order(self):
        response = self.page(self.ada)
        self.assertEqual(
            self.headings_and_names(response),
            [
                "Example Team",
                "Ada Example",
                "Root Example",  # not Zed, inactive
                "Alpine Agency",
                "Pia Example",
                "Zebra Clients",
                "Cleo Example",
                "Dora Example",
                "Without an organization",
                "Finn Example",
                "Ivy Example",
            ],
        )
        self.assertContains(
            response, '<span class="badge wb-tone-neutral">External</span>'
        )
        self.assertContains(
            response, '<span class="badge wb-tone-neutral">Client</span>'
        )
        self.assertNotContains(response, "Zed Example")
        self.assertContains(response, 'aria-current="page"\n      >Active</a>')
        self.assertNotContains(response, "Everybody")
        self.assertContains(response, f'href="{self.own.get_absolute_url()}"')
        self.assertContains(response, "cleo@example.org")
        self.assertContains(response, f'href="/people/{self.cleo.pk}/"')
        self.assertContains(response, f"/people/{self.cleo.pk}/organization/")
        # A quiet icon in the row, named by the person (decided 2026-11-23)
        self.assertContains(
            response, 'title="Change the organization of Cleo Example"', count=1
        )
        self.assertNotContains(response, ">Change organization</a>")
        # Roles: the clients' badge, admins and externals as plain text,
        # nothing for staff, the normal case (decided 2026-12-13 by the user,
        # UI review)
        self.assertContains(
            response, '<span class="badge wb-client-badge">client</span>'
        )
        for word in ["admin", "external"]:
            self.assertContains(
                response,
                f'<span class="small text-body-secondary" data-role>{word}</span>',
            )
        self.assertNotContains(response, ">staff</span>")
        self.assertNotContains(response, '<span class="badge wb-tone-neutral">admin')

    def test_every_filter_groups_by_organization(self):
        """Inactive, people who left and invited too (decided 2026-11-28,
        GitHub issue #3)"""
        now = timezone.now()
        person("Kim", client=True, organization="Zebra Clients", is_active=False)
        person("Lou", organization=None, is_active=False)
        person("Max", organization="Alpine Agency", is_active=False)
        person("Nia", organization=None, left_at=now.date())
        person("Oli", organization="Zebra Clients", left_at=now.date())
        person("Pam", left_at=now.date())  # Own staff
        for name, org, days in [("Quin", "Zebra Clients", 1), ("Rae", None, 2)]:
            person(
                name,
                client=True,
                organization=org,
                invited_at=now - timedelta(days=days),
            )
        person("Sam", invited_at=now - timedelta(days=3))
        self.client.force_login(self.ada)
        filters = {
            "inactive": [
                "Example Team",
                "Zed Example",
                "Alpine Agency",
                "Max Example",
                "Zebra Clients",
                "Kim Example",
                "Without an organization",
                "Lou Example",
            ],
            "left": [
                "Example Team",
                "Pam Example",
                "Zebra Clients",
                "Oli Example",
                "Without an organization",
                "Nia Example",
            ],
            # The oldest invitation first within each group
            "invited": [
                "Example Team",
                "Sam Example",
                "Zebra Clients",
                "Quin Example",
                "Without an organization",
                "Rae Example",
            ],
        }
        for name, expected in filters.items():
            with self.subTest(name):
                response = self.client.get(f"/people/?{name}=1")
                self.assertEqual(self.headings_and_names(response), expected)
        response = self.client.get("/people/?inactive=1")
        self.assertContains(
            response, '<span class="badge wb-tone-neutral">Client</span>'
        )
        self.assertContains(
            response, '<span class="badge wb-tone-neutral">External</span>'
        )

    def test_an_external_sees_the_people_of_their_projects(self):
        response = self.page(self.pia)
        self.assertEqual(
            self.headings_and_names(response),
            [
                # The own staff open the all-access Camp: its people too
                # (decided 2026-11-21); not Dora, Finn and Ivy
                "Example Team",
                "Ada Example",
                "Root Example",
                "Alpine Agency",
                "Pia Example",
                "Zebra Clients",
                "Cleo Example",
            ],
        )
        # The same addresses as on a project's people page, no actions
        self.assertContains(response, "cleo@example.org")
        self.assertNotContains(response, "/organization/")
        self.assertNotContains(response, f'href="{self.own.get_absolute_url()}"')

    def test_a_client_sees_the_people_of_their_projects(self):
        dora_camp = project("Lake", members=[self.dora])
        self.assertTrue(dora_camp)
        response = self.page(self.cleo)
        names = self.headings_and_names(response)
        self.assertEqual(
            names,
            [
                "Example Team",
                "Ada Example",
                "Alpine Agency",
                "Pia Example",
                "Zebra Clients",
                "Cleo Example",
            ],
        )
        # Addresses of their own organization only
        self.assertContains(response, "cleo@example.org")
        self.assertNotContains(response, "ada@example.org")
        self.assertNotContains(response, "/organization/")

    def test_no_badge_for_the_own_organization(self):
        """The own organization comes first by its name alone, for everybody
        (decided 2026-12-13 by the user, UI review: "Your own organization"
        was a badge for the normal case)"""
        for viewer in [self.ada, self.cleo, self.pia]:
            with self.subTest(viewer=viewer):
                response = self.page(viewer)
                self.assertContains(response, "Example Team")
                self.assertNotContains(response, "Your own organization")

    def test_navigation_and_palette(self):
        response = self.page(self.cleo)
        self.assertContains(response, 'href="/people/"')
        html = response.content.decode()
        data = json.loads(
            html.split('<script id="wb-palette-data" type="application/json">')[
                1
            ].split("</script>")[0]
        )
        labels = {a["label"]: a for a in data["actions"]}
        self.assertEqual(labels["Go to people"]["url"], "/people/")
        self.assertNotIn("Go to organizations", labels)
