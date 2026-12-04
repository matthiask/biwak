"""Quiet hours and out of office (specs/quiet-hours.md): when somebody's
notification mails and digests wait, and how being away is shown. One time
zone, the installation's (``TIME_ZONE``, decided 2026-11-22)."""

import datetime as dt

from django.utils import timezone
from django.utils.translation import gettext as _

from biwak.formats import format_date


NOTE_LENGTH = 200


def is_away(user, today=None):
    """Away on ``today`` (the installation's date): up to and including
    ``away_until``"""
    today = today or timezone.localdate()
    return user.away_until is not None and user.away_until >= today


def in_working_time(user, local):
    """Whether the local time ``local`` is in the person's working days and
    hours (quiet hours on); from inclusive, until exclusive"""
    return (
        local.weekday() in (user.working_days or ())
        and user.working_from <= local.time() < user.working_until
    )


def last_working_start(user, now):
    """The start of the person's last working time up to ``now`` (aware),
    within the last week; None without working days"""
    local = timezone.localtime(now)
    for days in range(8):
        day = local.date() - dt.timedelta(days=days)
        if day.weekday() not in (user.working_days or ()):
            continue
        start = timezone.make_aware(dt.datetime.combine(day, user.working_from))
        if start <= now:
            return start
    return None


def next_release(user, now):
    """When the person's mails stop waiting (``mails_held()``): ``now`` if
    they don't wait, else the next start of their working time or the
    first day after their return, however far (found 2026-12-04,
    verification round 17: it looked a year ahead, and a mail held for
    somebody away longer was given up). Without a working day (quiet
    hours on, which the settings refuse) a day later, looked at again
    then."""
    if not mails_held(user, now):
        return now
    first = timezone.localdate(now)
    if is_away(user, first):
        first = user.away_until + dt.timedelta(days=1)
    for days in range(8):
        day = first + dt.timedelta(days=days)
        starts = [dt.time(0)]
        if user.quiet_hours and day.weekday() in (user.working_days or ()):
            starts.append(user.working_from)
        for start in starts:
            at = timezone.make_aware(dt.datetime.combine(day, start))
            if at > now and not mails_held(user, at):
                return at
    return now + dt.timedelta(days=1)


def mails_held(user, now=None):
    """Whether the person's notification mails and digests wait now: while
    away, and with quiet hours outside their working time"""
    local = timezone.localtime(now or timezone.now())
    if is_away(user, local.date()):
        return True
    return user.quiet_hours and not in_working_time(user, local)


def short_date(day):
    """ "3 Dec", with the year when it isn't this one"""
    return format_date(day, "MONTH_DAY_FORMAT")


def away_text(user):
    """The mark's title: "Away until 3 Dec: back on the 4th", "" when not
    away"""
    if not is_away(user):
        return ""
    day = short_date(user.away_until)
    if user.away_note:
        return _("Away until %(date)s: %(note)s") % {
            "date": day,
            "note": user.away_note,
        }
    return _("Away until %(date)s") % {"date": day}


def away_detail(user):
    """In pickers, the ``@`` list and teams: "away until 3 Dec" """
    if not is_away(user):
        return ""
    return _("away until %(date)s") % {"date": short_date(user.away_until)}


def away_notice(user, name=None):
    """Shown once in a form assigning or mentioning them: "Ada is away until
    3 Dec: back on the 4th, ask Bob meanwhile" """
    if not is_away(user):
        return ""
    context = {
        "name": name or user.get_short_name(),
        "date": short_date(user.away_until),
        "note": user.away_note,
    }
    if user.away_note:
        return _("%(name)s is away until %(date)s: %(note)s") % context
    return _("%(name)s is away until %(date)s.") % context


def option_attrs(user):
    """``data-away`` and ``data-away-note`` for an option of the people
    picker (frontend/people-picker.js), nothing when not away"""
    if not is_away(user):
        return {}
    from biwak.activity.mentions import reader
    from biwak.organizations.names import display_name

    return {
        "data-away": away_detail(user),
        "data-away-note": away_notice(user, display_name(user, reader())),
    }
