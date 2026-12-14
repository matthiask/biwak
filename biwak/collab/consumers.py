"""The websocket of a doc edited live (specs/collaboration.md)

Speaks the protocol of y-websocket's provider (``frontend/collab.js``):
Yjs' sync and awareness messages, plus one of ours telling the editor
whether it may type. Whoever is connected with write access holds the
doc's editing marker (``items.editing``: no ticks meanwhile), renewed
with the periodic access check, gone when the connection closes. Every update somebody may make is stored as it
arrives (``LiveUpdate``) and sent to the doc's other editors through the
channel layer; ``Doc.content``, the events and the versions follow on a
debounce (``files.operations.save_live()``). The state lives in the
database, so any number of processes can serve the same doc.
"""

import asyncio
import json
import logging
import secrets
import time

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from pycrdt import (
    Decoder,
    Encoder,
    YMessageType,
    YSyncMessageType,
    create_awareness_message,
    create_sync_message,
    create_update_message,
    handle_sync_message,
    read_message,
)

from biwak.collab import live, ytext
from biwak.items import editing
from biwak.items.models import Item
from biwak.projects.locks import Busy, briefly


logger = logging.getLogger(__name__)


def db(function):
    """``function`` run in a thread of the pool, not in the one thread all
    of the process' websockets share (``thread_sensitive=False``; decided
    2026-11-29 by the user, verification round 10: a save waiting for its
    project's lock froze every editor of the process). Safe with Django's
    connections: they're per thread, every call is a transaction of its
    own (or none), and ``database_sync_to_async`` closes what's broken or
    too old before and after it. A connection per pool thread, not one
    per websocket (``ThreadSensitiveContext`` would give each its own
    thread and connection)."""
    return database_sync_to_async(function, thread_sensitive=False)


# The server is busy (the doc's project is being changed): the editor
# connects again (WebSocket's "Try Again Later")
CLOSE_TRY_AGAIN = 1013
# Ours: whether the editor may type (a varuint, 1 or 0) after connecting
# and whenever it changes
MESSAGE_MODE = 100
# The editor asks (the message alone) whether the server has what it typed;
# the answer is the server's state vector as the Yjs clients and their
# clocks (specs/connection.md): the editor clears the copy it keeps in the
# browser once the vector covers its own
MESSAGE_HAVE = 101
QUERY_AWARENESS = 3
EMPTY_UPDATE = b"\x00\x00"
# The doc doesn't exist for the person, or not anymore: like the pages'
# 404; the editor doesn't reconnect (4400-4499)
CLOSE_NOT_FOUND = 4404

# Doc.content follows this long after the last update from the editor, at
# least this often while somebody keeps typing (seconds)
SAVE_AFTER = 3
SAVE_AT_LEAST_EVERY = 30
# Typing not stored because its rows were busy is tried again after this
# long (seconds; decided 2026-11-29 by the user)
RETRY_AFTER = 1
# Checks whether the person may still see and edit the doc this often
# besides the changes telling the editors (live.check_access()), and
# renews the editing marker (well within ``editing.TTL``)
CHECK_EVERY = 60
# ... and before passing on what others typed or where their cursors are,
# when the last check is older than this (seconds): losing access doesn't
# depend on the one message telling the editors (lost when Redis evicts
# it, or never sent when something changed in the database directly).
# Not before every update: a few queries for every keystroke of everybody.
RECHECK_AFTER = 5

# Limits per connection (**?** values the spec didn't fix): at most the
# first number of messages at once, then the second per second; more are
# dropped. Awareness: every cursor move (typing fast, about 10 a second);
# asking for the others' awareness makes every editor answer; syncing
# loads the whole doc. Updates (typing) aren't limited.
AWARENESS_RATE = (20, 10)
QUERY_AWARENESS_RATE = (2, 0.1)
SYNC_RATE = (3, 0.1)
HAVE_RATE = (2, 1)
# Bytes of an awareness message, of the cursor's JSON in it, and of the
# state vector of a sync (a few bytes per Yjs client that ever edited the
# doc); bigger ones are dropped
MAX_AWARENESS = 4096
MAX_CURSOR = 1024
MAX_STATE_VECTOR = 16384

# The colors of the others' cursors, by person
COLORS = [
    "#d63384",
    "#0d6efd",
    "#198754",
    "#fd7e14",
    "#6f42c1",
    "#20c997",
    "#dc3545",
    "#0dcaf0",
]


def decode_awareness(update):
    """[(client ID, clock, state JSON)] of an awareness update"""
    decoder = Decoder(update)
    return [
        (decoder.read_var_uint(), decoder.read_var_uint(), decoder.read_var_string())
        for _ in range(decoder.read_var_uint())
    ]


def encode_awareness(entries):
    encoder = Encoder()
    encoder.write_var_uint(len(entries))
    for client, clock, state in entries:
        encoder.write_var_uint(client)
        encoder.write_var_uint(clock)
        encoder.write_var_string(state)
    return encoder.to_bytes()


class Bucket:
    """At most ``burst`` at once, then ``rate`` per second (a token
    bucket)"""

    def __init__(self, burst, rate):
        self.burst = self.tokens = burst
        self.rate = rate
        self.at = time.monotonic()

    def take(self):
        now = time.monotonic()
        self.tokens = min(self.burst, self.tokens + (now - self.at) * self.rate)
        self.at = now
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True


class DocConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.pk = self.scope["url_route"]["kwargs"]["pk"]
        self.user = self.scope["user"]
        session = self.scope.get("session")
        self.session_key = session.session_key if session else None
        self.mode = None
        self.groups_joined = []
        # The ID of the editor's Yjs client (the first it announces), and
        # the one the server gives it for the others: nobody can change or
        # remove the state of somebody else's editor
        self.client = None
        self.public_client = secrets.randbits(32)
        self.clock = 0
        self.save_task = self.check_task = self.retry_task = self.leaving = None
        self.dirty_since = None
        # Not saved before this (busy): saved then, not at every keystroke
        self.retry_at = None
        # Typing not stored yet (its rows were busy), in order
        self.unstored = []
        self.storing = asyncio.Lock()
        # One access check at a time: the periodic one runs beside the
        # messages (found 2026-11-29, verification round 11: two at once
        # after a move broke ``follow()``)
        self.checking = asyncio.Lock()
        self.left = False
        self.checked_at = 0
        self.limits = {
            YMessageType.AWARENESS: Bucket(*AWARENESS_RATE),
            QUERY_AWARENESS: Bucket(*QUERY_AWARENESS_RATE),
            YMessageType.SYNC: Bucket(*SYNC_RATE),
            MESSAGE_HAVE: Bucket(*HAVE_RATE),
        }
        self.dropped = set()
        self.marked = False
        await self.accept()
        try:
            found = await db(briefly)(self._found)
        except Busy:
            # A new doc's state can't be made now: connecting again
            await self.close(code=CLOSE_TRY_AGAIN)
            return
        if found is None:
            await self.refuse()
            return
        self.mode, self.project_id = found
        self.user_state = {
            "name": self.user.get_short_name(),
            "color": COLORS[self.user.pk % len(COLORS)],
            # The short name, as in "name": the others in a doc see that.
            # No away note: one message for everybody in the doc, clients
            # too, who may not know the person (specs/quiet-hours.md; found
            # 2026-12-14 in verification round 30, decided by the user)
            "avatar": {
                key: value
                for key, value in self.user.avatar_data.items()
                if key != "away"
            }
            | {"name": self.user.get_short_name()},
        }
        for group in [
            live.doc_group(self.pk),
            live.project_group(self.project_id),
            live.user_group(self.user.pk),
        ]:
            await self.channel_layer.group_add(group, self.channel_name)
            self.groups_joined.append(group)
        # Once more: a change before joining told nobody (again after
        # joining another project's group: the doc moved meanwhile)
        async with self.checking:
            while True:
                self.mode, project_id = await db(self._access)()
                if self.mode is None:
                    await self.refuse()
                    return
                if not await self.follow(project_id):
                    break
            await self.send_mode()
            await self.mark()
        self.check_task = asyncio.create_task(self.check_periodically())

    def _found(self):
        """The mode and the doc's project, or None"""
        if not self.user.is_authenticated:
            return None
        mode = live.access(self.user, self.pk, session_key=self.session_key)
        if mode is None:
            return None
        return mode, live.prepare(self.pk)

    async def disconnect(self, code):
        self.left = True
        for task in [self.save_task, self.check_task]:
            if task is not None:
                task.cancel()
        # What's kept, stored first (waiting for a retry storing it now);
        # busy, stored and saved after pauses for a while
        if not await self.store():
            self.leave_saving(self.unstored)
            self.unstored = []
        elif self.dirty_since is not None:
            # Busy, ``save()`` tries again after pauses for a while (the
            # typing is stored: the doc's page, ``save_left()`` and
            # ``save_pending()`` save it too)
            await self.save(again=False)
        if self.marked:
            await self.unmark()
            # The person's other tabs on the doc set it again
            await self.group_send("doc.left", user=self.user.pk)
        if self.client is not None:
            await self.group_send(
                "doc.awareness",
                update=encode_awareness([(self.public_client, self.clock + 1, "null")]),
            )
        for group in self.groups_joined:
            await self.channel_layer.group_discard(group, self.channel_name)

    # From the editor ---------------------------------------------------

    async def receive(self, text_data=None, bytes_data=None):
        if not bytes_data or self.mode is None:
            return
        try:
            await self.handle(bytes_data)
        except (
            AssertionError,
            IndexError,
            RuntimeError,
            UnicodeDecodeError,
            ValueError,
        ):
            logger.warning(
                "Broken message from user %s for doc %s", self.user.pk, self.pk
            )

    async def handle(self, data):
        kind = data[0]
        if kind == YMessageType.SYNC:
            await self.receive_sync(data[1:])
        elif kind == YMessageType.AWARENESS:
            if len(data) > MAX_AWARENESS:
                self.drop("an awareness message too big")
            elif self.allowed(kind):
                await self.receive_awareness(read_message(data[1:]))
        elif kind == MESSAGE_HAVE and self.allowed(kind):
            await self.send_have()
        elif kind == QUERY_AWARENESS and self.allowed(kind):
            await self.group_send("doc.query_awareness")

    def allowed(self, kind):
        """Within the limits of this kind of message"""
        if self.limits[kind].take():
            return True
        self.drop(f"too many messages of kind {kind}")
        return False

    def drop(self, why):
        """Logs dropping something, once per connection and reason"""
        if why not in self.dropped:
            self.dropped.add(why)
            logger.warning(
                "Dropped %s from user %s for doc %s", why, self.user.pk, self.pk
            )

    async def receive_sync(self, data):
        if data[0] == YSyncMessageType.SYNC_STEP1:
            # What we have that the editor doesn't, then what we have, so
            # that it sends what we don't (typed offline); to who may still
            # see it. It loads the whole doc: limited.
            if len(read_message(data[1:])) > MAX_STATE_VECTOR:
                self.drop("a state vector too big")
                return
            if not self.allowed(YMessageType.SYNC):
                return
            await self.access_check()
            if self.mode is None:
                return
            doc = await db(live.load)(self.pk)
            await self.send(bytes_data=handle_sync_message(data, doc))
            await self.send(bytes_data=create_sync_message(doc))
            return
        # Typing checks again too (at most every RECHECK_AFTER seconds),
        # not only what's passed on: a lost access check would otherwise let
        # an open editor type into a doc made read-only
        if not await self.recheck() or self.mode != live.WRITE:
            return
        update = read_message(data[1:])
        if update == EMPTY_UPDATE or not ytext.is_valid(update):
            return
        self.unstored.append(update)
        await self.store()

    async def store(self):
        """Stores the typing kept, in order, and passes it on to the others;
        never waiting (``live.store_typing()``): busy, it's kept and tried
        again after ``RETRY_AFTER`` (the editor isn't told: it keeps what
        the server doesn't have, ``MESSAGE_HAVE``). Returns whether all of
        it is stored."""
        async with self.storing:
            if not (updates := list(self.unstored)):
                return True
            try:
                await db(live.store_typing)(self.pk, updates, self.user)
            except Busy:
                if not self.left and (
                    self.retry_task is None or self.retry_task.done()
                ):
                    self.retry_task = asyncio.create_task(self.store_later())
                return False
            del self.unstored[: len(updates)]
            for update in updates:
                await self.group_send("doc.update", update=update)
        if not self.left:
            self.schedule_save()
        elif self.dirty_since is None:
            # Saved by ``disconnect()``
            self.dirty_since = asyncio.get_running_loop().time()
        return True

    async def store_later(self):
        await asyncio.sleep(RETRY_AFTER)
        # Busy again: tried again by another one
        self.retry_task = None
        if not self.left:
            await self.store()

    async def receive_awareness(self, update):
        """Only the editor's own state (the first it announces) under the
        ID the server gave it, only the cursor, with the name and color of
        the person: nobody passes for somebody else"""
        entries = []
        for client, clock, state in decode_awareness(update):
            if self.client is None:
                self.client = client
            if client != self.client:
                continue
            if state != "null":
                data = json.loads(state)
                if not isinstance(data, dict):
                    continue
                if len(json.dumps(data.get("cursor"))) > MAX_CURSOR:
                    self.drop("a cursor too big")
                    continue
                state = json.dumps(  # noqa: PLW2901
                    {"cursor": data.get("cursor"), "user": self.user_state}
                )
            self.clock = clock
            entries.append((self.public_client, clock, state))
        if entries:
            await self.group_send("doc.awareness", update=encode_awareness(entries))

    # From the channel layer --------------------------------------------

    async def group_send(self, kind, **data):
        await self.channel_layer.group_send(
            live.doc_group(self.pk),
            {
                "type": kind,
                "sender": self.channel_name,
                **data,
            },
        )

    async def recheck(self):
        """Checks access again when the last check is older than
        ``RECHECK_AFTER``; returns whether the session is still open"""
        if asyncio.get_running_loop().time() - self.checked_at >= RECHECK_AFTER:
            await self.access_check()
        return self.mode is not None

    async def doc_update(self, event):
        if event.get("sender") != self.channel_name and await self.recheck():
            await self.send(bytes_data=create_update_message(event["update"]))

    async def doc_awareness(self, event):
        if not await self.recheck():
            return
        # To the sender too: y-websocket reconnects when it hears nothing
        # for 30 seconds, not even its own awareness. Its own state under
        # its own ID: the editor doesn't show itself among the others.
        update = event["update"]
        if event["sender"] == self.channel_name:
            update = encode_awareness([
                (self.client, clock, state)
                for _client, clock, state in decode_awareness(update)
            ])
        await self.send(bytes_data=create_awareness_message(update))

    async def doc_left(self, event):
        if event["sender"] != self.channel_name and event["user"] == self.user.pk:
            await self.mark()

    async def doc_query_awareness(self, event):
        if event["sender"] != self.channel_name and await self.recheck():
            await self.send(bytes_data=bytes([QUERY_AWARENESS]))

    async def access_check(self, event=None):
        """Closes the session when the person can't see the doc anymore,
        tells the editor when it may type or not anymore"""
        if event and event.get("session") and event["session"] == self.session_key:
            # Logged out (the session may not be deleted yet)
            await self.refuse()
            return
        async with self.checking:
            if self.mode is None:
                # Closed meanwhile
                return
            while True:
                self.checked_at = asyncio.get_running_loop().time()
                mode, project_id = await db(self._access)()
                if mode is None:
                    await self.refuse()
                    return
                # Moved: once more, a change in the new project before
                # joining its group told nobody
                if not await self.follow(project_id):
                    break
            if mode != self.mode:
                self.mode = mode
                await self.send_mode()
            await self.mark()

    async def follow(self, project_id):
        """Joins the group of the doc's project after it moved, leaving the
        old one: the changes there concern it now (found 2026-11-28,
        verification of the risks: hidden in its new project, the open
        editors weren't told). Returns whether it moved."""
        if project_id == self.project_id:
            return False
        old = live.project_group(self.project_id)
        new = live.project_group(project_id)
        await self.channel_layer.group_add(new, self.channel_name)
        self.groups_joined.append(new)
        await self.channel_layer.group_discard(old, self.channel_name)
        self.groups_joined.remove(old)
        self.project_id = project_id
        return True

    async def refuse(self):
        """Closes the session: nothing goes out anymore, the editor doesn't
        reconnect"""
        self.mode = None
        await self.unmark()
        for group in self.groups_joined:
            await self.channel_layer.group_discard(group, self.channel_name)
        self.groups_joined = []
        if self.check_task not in {None, asyncio.current_task()}:
            self.check_task.cancel()
        await self.close(code=CLOSE_NOT_FOUND)

    async def send(self, text_data=None, bytes_data=None, close=False):  # noqa: FBT002, Channels' signature
        if self.mode is None and not close:
            # Closed, or closing
            return
        await super().send(text_data=text_data, bytes_data=bytes_data, close=close)

    def _access(self):
        """The mode and the doc's project (None, None when the doc is gone
        for the person)"""
        # The person as they are now: deactivated, a client now
        self.user.refresh_from_db()
        mode = live.access(self.user, self.pk, session_key=self.session_key)
        project_id = (
            Item.objects.filter(pk=self.pk).values_list("project_id", flat=True).first()
        )
        if mode is None or project_id is None:
            return None, None
        return mode, project_id

    async def send_have(self):
        """The state vector of the doc as the server has it now"""
        doc = await db(live.load)(self.pk)
        clocks = ytext.clocks(doc)
        encoder = Encoder()
        encoder.write_var_uint(MESSAGE_HAVE)
        encoder.write_var_uint(len(clocks))
        for client, clock in clocks.items():
            encoder.write_var_uint(client)
            encoder.write_var_uint(clock)
        await self.send(bytes_data=encoder.to_bytes())

    async def send_mode(self):
        await self.send(
            bytes_data=bytes([MESSAGE_MODE, 1 if self.mode == live.WRITE else 0])
        )

    async def mark(self):
        """Sets or renews the editing marker while the person may type,
        removes it when they may not anymore (specs/editor.md, "Ticking
        while someone edits")"""
        if self.mode == live.WRITE:
            try:
                await db(briefly)(self._start)
            except Busy:
                # The item's or the person's row held (a move, an access
                # change): set at the next check, the marker counts for a
                # while (``editing.TTL``)
                return
            self.marked = True
        else:
            await self.unmark()

    def _start(self):
        editing.start(Item.objects.get(pk=self.pk), self.user)

    async def unmark(self):
        if self.marked:
            self.marked = False
            try:
                await db(briefly)(editing.stop, self.pk, self.user)
            except Busy:
                # Gone by itself after ``editing.TTL``
                pass

    async def check_periodically(self):
        while True:
            await asyncio.sleep(CHECK_EVERY)
            await self.access_check()

    # Saving ------------------------------------------------------------

    def schedule_save(self):
        now = asyncio.get_running_loop().time()
        if self.dirty_since is None:
            self.dirty_since = now
        delay = min(SAVE_AFTER, max(0, self.dirty_since + SAVE_AT_LEAST_EVERY - now))
        if self.retry_at is not None:
            # Not at every keystroke while the project is busy, but at the
            # retry however much is typed: "at least every 30 seconds"
            # holds (found 2026-11-29, verification round 11: postponed by
            # every keystroke, steady typing wasn't saved until a pause)
            delay = max(delay, self.retry_at - now)
        if self.save_task is not None:
            self.save_task.cancel()
        self.save_task = asyncio.create_task(self.save_later(delay))

    async def save_later(self, delay):
        await asyncio.sleep(delay)
        # Not cancelled anymore once saving
        self.save_task = None
        await self.save()

    async def save(self, *, again=True):
        """Saves what was typed if nobody holds the doc's project
        (``save_live(wait=False)``: never waiting, decided 2026-11-29 by the
        user, verification round 10); busy or failed, it's still to be
        saved since then, tried again after the next pause (``again``)
        instead of at the next update only. Returns whether it saved."""
        since, self.dirty_since = self.dirty_since, None
        saved = await save_now(self.pk)
        self.retry_at = None
        if not saved:
            self.retry_at = asyncio.get_running_loop().time() + SAVE_AFTER
            self.dirty_since = min(
                (when for when in [since, self.dirty_since] if when is not None),
                default=None,
            )
            if self.left:
                # Left meanwhile (a save in flight) or now: tried again for
                # a while (found 2026-11-29, verification round 11: in
                # flight, it was tried every ``SAVE_AFTER`` for as long as
                # the process ran)
                self.leave_saving()
            elif again and self.save_task is None:
                self.schedule_save()
        return saved

    def leave_saving(self, unstored=()):
        """After leaving: stores what's kept and saves, after pauses for a
        while (``save_after_leaving()``), once per connection"""
        if self.leaving is None or self.leaving.done() or unstored:
            self.leaving = asyncio.create_task(
                save_after_leaving(self.pk, list(unstored), self.user)
            )
            _leaving.add(self.leaving)
            self.leaving.add_done_callback(_leaving.discard)


# Saves tried again after an editor left (``save_after_leaving()``), kept
# until they end (the event loop keeps only weak references)
_leaving = set()


async def save_now(pk):
    """Whether ``save_live()`` saved (False when busy or failed)"""
    from biwak.files import operations

    try:
        return await db(briefly)(operations.save_live, pk, wait=False) is not None
    except Busy:
        # A row the save needs held (an access change, say)
        return False
    except Exception:
        logger.exception("Saving doc %s failed", pk)
        return False


async def save_after_leaving(pk, unstored=(), user=None):
    """An editor's last save (and the typing it had to keep, ``unstored``),
    busy when it left: tried again after every ``SAVE_AFTER`` for
    ``SAVE_AT_LEAST_EVERY`` seconds. Busy all that time, what's stored is
    saved by ``save_left()`` (``send_mails``); what isn't, the editor still
    has and sends when it opens the doc again."""
    for _ in range(max(1, int(SAVE_AT_LEAST_EVERY // SAVE_AFTER))):
        await asyncio.sleep(SAVE_AFTER)
        if unstored:
            try:
                await db(live.store_typing)(pk, unstored, user)
            except Busy:
                continue
            unstored = []
        if await save_now(pk):
            return
