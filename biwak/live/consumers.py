"""The websocket of every page (specs/lantern.md): ``/ws/live/``, one per
browser tab, ``?item=ID`` for a page showing an item (or a list)

The server only ever sends that something changed, with IDs, as JSON:
``{"type": "changed", "item": ID, "watched": ID, "action": "commented"}``
(``item`` changed; the page shows ``watched``, the item or its parent)
and ``{"type": "lantern"}`` (the person's notifications changed). The page
then fetches what changed through the normal views, with their permission
checks (``frontend/live.js``, ``frontend/lantern.js``).

Joining an item's group checks that the person sees the item, like the
pages (``Item.objects.visible_to()``); clients join the group that hears
only of what happened while clients saw the item (``announce``). Access is
checked again whenever the live editor's sessions check theirs
(``collab.live.check_access()``: moves, visibility, the trash, members,
people and projects changed in the admin, logging out), before passing on
every message (a few queries, announcements are rare: losing access
doesn't depend on the one message telling the pages, lost when Redis
evicts it or never sent when something changed in the database
directly), and every 60 seconds; a page that can't see its item anymore
is closed with 4404 (it then fetches the page, which says so). An item
moved to another project takes its pages into that project's group, as
the live editor's (found 2026-11-29, verification round 11: removed from
the new project, the page wasn't told).
"""

import asyncio
import json
from collections import Counter

from channels.generic.websocket import AsyncWebsocketConsumer

from biwak.accounts import sso
from biwak.collab import live as collab
from biwak.collab.consumers import db
from biwak.items.models import Item
from biwak.live import announce


# Not logged in, or the session ended (logged out): the page doesn't
# reconnect
CLOSE_NO_LOGIN = 4401
# Too many tabs of the person: the page reconnects later (backing off)
CLOSE_TOO_MANY = 4429
# The item doesn't exist for the person (anymore), like the pages' 404
CLOSE_NOT_FOUND = 4404
# Open websockets of a person in one process (**?**, a value the spec
# didn't fix): one per tab, so generous; it protects the server from a
# script opening many. Per process: nothing to clean up after a process
# died, and the workers together allow a few times as many.
MAX_PER_PERSON = 50
# The open websockets by person, in this process
connections = Counter()
# The most digits of an item's ID (fits a bigint)
MAX_ID_DIGITS = 18
# Access is checked this often besides the changes telling the pages
# (seconds, as in the live editor)
CHECK_EVERY = 60


class LiveConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.user = self.scope["user"]
        session = self.scope.get("session")
        self.session_key = session.session_key if session else None
        self.groups_joined = []
        self.check_task = None
        self.closed = False
        self.item = None
        self.project_id = None
        self.as_client = None
        self.counted = False
        # One access check at a time: the periodic one runs beside the
        # messages (found 2026-11-29, verification round 11)
        self.checking = asyncio.Lock()
        await self.accept()
        if not self.user.is_authenticated:
            await self.refuse(CLOSE_NO_LOGIN)
            return
        if connections[self.user.pk] >= MAX_PER_PERSON:
            await self.refuse(CLOSE_TOO_MANY)
            return
        connections[self.user.pk] += 1
        self.counted = True
        value = dict(
            pair.split("=", 1)
            for pair in self.scope.get("query_string", b"").decode().split("&")
            if "=" in pair
        ).get("item", "")
        if value:
            # IDs are positive bigints: anything longer doesn't exist (and
            # would raise in int() or the database)
            if (
                not (value.isascii() and value.isdecimal())
                or len(value) > MAX_ID_DIGITS
            ):
                await self.refuse(CLOSE_NOT_FOUND)
                return
            self.item = int(value)
        found, self.project_id = await db(self._access)()
        if found is not True:
            await self.refuse(found)
            return
        await self.join(announce.person_group(self.user.pk))
        await self.join(collab.user_group(self.user.pk))
        if self.item is not None:
            await self.join(collab.project_group(self.project_id))
            await self.join_item()
        # Once more: a change before joining told nobody
        await self.access_check()
        if self.closed:
            return
        await self.send_json({"type": "ready"})
        self.check_task = asyncio.create_task(self.check_periodically())

    async def join(self, group):
        await self.channel_layer.group_add(group, self.channel_name)
        self.groups_joined.append(group)

    async def join_item(self):
        """The item's group for staff or for clients, as the person is now"""
        self.as_client = self.user.is_client
        await self.join(announce.item_group(self.item, clients=self.as_client))

    def _access(self):
        """True and the item's project (None without an item), or the code
        to close with. The person as they are now (deactivated, a client
        now), the login session still there, the item visible to them."""
        self.user.refresh_from_db()
        if not self.user.is_active:
            return CLOSE_NO_LOGIN, None
        if self.session_key is not None and not sso.session_alive(
            self.session_key, self.user
        ):
            # Logged out, expired, or no longer counting for an organization
            # requiring single sign-on (specs/sso.md)
            return CLOSE_NO_LOGIN, None
        if self.item is None:
            return True, None
        project_id = (
            Item.objects
            .visible_to(self.user)
            .filter(pk=self.item)
            .values_list("project_id", flat=True)
            .first()
        )
        if project_id is None:
            return CLOSE_NOT_FOUND, None
        return True, project_id

    async def disconnect(self, code):
        if self.check_task is not None:
            self.check_task.cancel()
        await self.leave()

    async def leave(self):
        """Leaves the groups, and doesn't count as one of the person's
        websockets anymore"""
        if self.counted:
            self.counted = False
            connections[self.user.pk] -= 1
            if not connections[self.user.pk]:
                del connections[self.user.pk]
        for group in self.groups_joined:
            await self.channel_layer.group_discard(group, self.channel_name)
        self.groups_joined = []

    async def receive(self, text_data=None, bytes_data=None):
        """Only pings (the page said what it shows when connecting): the
        page sends one every 30 seconds and reconnects when no pong comes
        (frontend/live.js), so a connection that died without a close is
        noticed"""
        try:
            data = json.loads(text_data or "")
        except ValueError:
            return
        if isinstance(data, dict) and data.get("type") == "ping":
            await self.send_json({"type": "pong"})

    # From the channel layer --------------------------------------------

    async def live_changed(self, event):
        # One's own changes are on one's page already
        if event.get("actor") == self.user.pk:
            return
        as_client = self.as_client
        await self.access_check()
        if self.as_client != as_client:
            # Sent to the group of who the person was: maybe staff's
            return
        await self.send_json({
            "type": "changed",
            "item": event["item"],
            "watched": event["watched"],
            "action": event["action"],
        })

    async def lantern_changed(self, event):
        await self.access_check()
        await self.send_json({"type": "lantern"})

    async def access_check(self, event=None):
        if event and event.get("session") and event["session"] == self.session_key:
            # Logged out (the session may not be deleted yet)
            await self.refuse(CLOSE_NO_LOGIN)
            return
        async with self.checking:
            if self.closed:
                return
            while True:
                found, project_id = await db(self._access)()
                if found is not True:
                    await self.refuse(found)
                    return
                # Moved: once more, a change in the new project before
                # joining its group told nobody
                if not await self.follow(project_id):
                    break
            if self.item is not None and self.as_client != self.user.is_client:
                # Made a client (or staff) meanwhile: the other group
                old = announce.item_group(self.item, clients=self.as_client)
                await self.channel_layer.group_discard(old, self.channel_name)
                self.groups_joined.remove(old)
                await self.join_item()

    async def follow(self, project_id):
        """Joins the group of the item's project after it moved, leaving
        the old one (as ``collab.consumers.DocConsumer.follow()``). Returns
        whether it moved."""
        if project_id is None or project_id == self.project_id:
            return False
        old = collab.project_group(self.project_id)
        await self.join(collab.project_group(project_id))
        await self.channel_layer.group_discard(old, self.channel_name)
        self.groups_joined.remove(old)
        self.project_id = project_id
        return True

    async def check_periodically(self):
        while True:
            await asyncio.sleep(CHECK_EVERY)
            await self.access_check()

    # Sending -----------------------------------------------------------

    async def send_json(self, data):
        if not self.closed:
            await self.send(text_data=json.dumps(data))

    async def refuse(self, code):
        """Closes: nothing goes out anymore"""
        self.closed = True
        await self.leave()
        if self.check_task not in {None, asyncio.current_task()}:
            self.check_task.cancel()
        await self.close(code=code)
