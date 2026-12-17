"""Pages of check-ins (specs/checkins.md)"""

import datetime as dt

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.db.models.functions import Lower
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from biwak.accounts.models import User
from biwak.activity.notify import people_who_see
from biwak.activity.operations import is_subscribed
from biwak.checkins import operations as ops
from biwak.checkins.models import Answer, Mode, Occurrence, mail_mode
from biwak.forms import DateInput, Form, PeopleField, PeopleSelect, TimeInput
from biwak.items import editing, operations as item_ops
from biwak.items.models import Comment, Item, Kind
from biwak.items.views import CommentForm, item_for, restored_note
from biwak.projects.models import knows_people_of
from biwak.projects.views import project_for
from biwak.reactions.operations import prefetch
from biwak.schedules.forms import KEEP, RuleField, RuleFormMixin


# How many occurrences a page shows (older ones: "Show more")
OCCURRENCES_PER_PAGE = 5


def question_for(request, pk):
    """The question's item if the person sees it, else 404"""
    return item_for(request, pk, Kind.QUESTION)


def staff_only(request):
    if request.user.is_client:
        raise PermissionDenied


# Forms -----------------------------------------------------------------------


class QuestionForm(RuleFormMixin, Form):
    title = forms.CharField(label=_("Question"), max_length=500)
    rule = RuleField(label=_("Asked"), allow_empty=False, default_frequency="weekly")
    starts_on = forms.DateField(
        label=_("First asked on"),
        widget=DateInput(),
        help_text=_("Schedules every two weeks and more count from this date."),
    )
    time_of_day = forms.TimeField(label=_("Time of day"), widget=TimeInput())
    # The people picker with teams (decided 2026-11-22, specs/checkins.md)
    people = PeopleField(
        label=_("People asked"),
        queryset=User.objects.none(),
        widget=PeopleSelect(attrs={"data-placeholder": _("Add people…")}),
    )
    visible = forms.BooleanField(label=_("Visible to clients"), required=False)
    field_order = [
        "title",
        "rule",
        "starts_on",
        "time_of_day",
        "visible",
        "people",
    ]

    def clean_starts_on(self):
        starts_on = self.cleaned_data["starts_on"]
        try:
            ops.check_starts_on(
                starts_on, was=self.item.question.starts_on if self.item else None
            )
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from exc
        return starts_on

    def __init__(self, *args, project, actor, item=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.item = item
        self.fields["rule"].widget.anchor = self.initial.get("starts_on")
        # Who sees a visible question: clients only on visible ones, checked
        # by ``clean()`` and ``operations.set_people()``; clients offer
        # members (specs/access.md). Those already asked stay, also when
        # they were deactivated or left (decided 2026-11-28)
        # Never integrations (decided 2026-12-17 by the user, issue #15)
        people = people_who_see(project, visible=True).exclude(is_integration=True)
        asked = item.question.people.all() if item else User.objects.none()
        if not knows_people_of(actor, project):
            people = people.filter(memberships__project=project)
        # Not those the actor may not know (a member removed from a limited
        # project): ``operations.set_people()`` keeps them (found
        # 2026-11-28, verification round 2)
        asked = asked.exclude(
            pk__in=[u.pk for u in item_ops.unknown_to(actor, project, asked)]
        )
        people = User.objects.filter(
            Q(pk__in=people.values("pk")) | Q(pk__in=asked.values("pk"))
        )
        field = self.fields["people"]
        if item is None and not project.offers_client_switch():
            # No clients, no switch (decided 2026-11-23, specs/access.md)
            del self.fields["visible"]
            visible = False
        elif item is None:
            # Clients are offered while "Visible to clients" is ticked
            # (frontend/told.js, like "Also tell…"); the teams add them then
            field.widget.attrs["data-clients-follow"] = "#id_visible"
            field.widget.clients_shown = bool(self.is_bound and self["visible"].data)
            visible = True
        else:
            # The switch is in the page's "More" menu; clients only while
            # the question is visible, those asked already stay in the list
            del self.fields["visible"]
            visible = item.is_client_visible
            if not visible:
                people = people.filter(
                    Q(is_client=False) | Q(pk__in=asked.values("pk"))
                ).distinct()
        field.queryset = people.order_by(Lower("full_name"), "email")
        field.offer_teams(project=project, visible=visible)

    def clean(self):
        data = super().clean()
        if data.get("rule") is KEEP:
            data["rule"] = self.initial.get("rule", "")
        visible = (
            self.item.is_client_visible
            if self.item is not None
            else data.get("visible", False)
        )
        # Clients already in the list stay when the question turned internal
        kept = set(self.item.question.people.all()) if self.item else set()
        if not visible and any(
            u.is_client and u not in kept for u in data.get("people", [])
        ):
            self.add_error(
                "people", _("Clients can only be asked about check-ins they can see.")
            )
        return data


class AnswerForm(Form):
    content = forms.CharField(
        label=_("Your answer"), widget=forms.Textarea(attrs={"rows": 6})
    )


# The project's check-ins -----------------------------------------------------


def project_checkins(request, pk):
    project = project_for(request, pk)
    questions = (
        Item.objects
        .visible_to(request.user)
        .filter(project=project, kind=Kind.QUESTION)
        .select_related("question")
        .order_by("title", "pk")
    )
    due = {o.question_id for o in ops.due(request.user, project=project)}
    return render(
        request,
        "checkins/project_checkins.html",
        {
            "project": project,
            "questions": [(q, q.pk in due) for q in questions],
            "can_manage": not request.user.is_client,
            # Nothing new in an archived project (specs/archiving.md)
            "can_create": not request.user.is_client and item_ops.takes_new(project),
            "any_paused": any(q.question.is_paused for q in questions),
        },
    )


@require_POST
def project_checkins_resume(request, pk):
    """Asks all the project's paused check-ins again (staff)"""
    project = project_for(request, pk)
    staff_only(request)
    ops.resume_all(project, actor=request.user)
    return redirect("project_checkins", project.pk)


def _form_initial(item):
    question = item.question
    return {
        "title": item.title,
        "rule": question.rule,
        "starts_on": question.starts_on,
        "time_of_day": question.time_of_day,
        "people": list(question.people.all()),
    }


def question_new(request, pk):
    staff_only(request)
    project = project_for(request, pk)
    form = QuestionForm(
        request.POST or None,
        project=project,
        actor=request.user,
        initial={"starts_on": dt.date.today(), "people": [request.user]},
    )
    if form.is_valid():
        data = form.cleaned_data
        try:
            item = ops.create_question(
                project=project,
                title=data["title"],
                creator=request.user,
                rule=data["rule"],
                starts_on=data["starts_on"],
                time_of_day=data["time_of_day"],
                people=list(data["people"]),
                visible=data.get("visible", False),
            )
        except item_ops.ArchivedProject as exc:
            form.add_error(None, str(exc))
        else:
            return redirect(item)
    return render(
        request,
        "checkins/question_form.html",
        {"form": form, "project": project, "item": None},
    )


def question_edit(request, pk):
    staff_only(request)
    item = question_for(request, pk)
    form = QuestionForm(
        request.POST or None,
        project=item.project,
        actor=request.user,
        item=item,
        initial=_form_initial(item),
    )
    if form.is_valid():
        data = form.cleaned_data
        ops.update_question(
            item,
            actor=request.user,
            title=data["title"],
            rule=data["rule"],
            starts_on=data["starts_on"],
            time_of_day=data["time_of_day"],
            people=list(data["people"]),
        )
        return redirect(item)
    return render(
        request,
        "checkins/question_form.html",
        {"form": form, "project": item.project, "item": item},
    )


@require_POST
def question_pause(request, pk):
    """Pauses the question, or (``resume``) asks again from the next date"""
    staff_only(request)
    item = question_for(request, pk)
    if request.POST.get("resume"):
        ops.resume(item, actor=request.user)
    else:
        ops.pause(item, actor=request.user)
    return redirect(item)


@require_POST
def question_mail(request, pk):
    item = question_for(request, pk)
    try:
        ops.set_mail_mode(item, user=request.user, mode=request.POST.get("mode"))
    except ValueError:
        raise Http404("Unknown mode") from None
    return redirect(item)


# The question's page ---------------------------------------------------------


def _comment_form(answer):
    """The comment form under an answer: own field IDs, and the people to
    mention come from the answer"""
    form = CommentForm(auto_id=f"id_answer_{answer.pk}_%s")
    form.mentions(answer, "content")
    return form


def _answers(request, occurrences):
    """The occurrences' answers (the person's visible ones), newest first,
    with their comments and a comment form, as ``{occurrence ID: [(answer,
    comments, form)]}``"""
    visible = Item.objects.visible_to(request.user)
    answers = (
        Answer.objects
        .filter(occurrence__in=occurrences, item__in=visible)
        .select_related("item__creator", "occurrence", "author")
        .order_by("-item__created_at", "-pk")
    )
    comments = {}
    for comment in Comment.objects.filter(
        item__in=[a.item_id for a in answers]
    ).select_related("author"):
        comments.setdefault(comment.item_id, []).append(comment)
    prefetch(*[answer.item for answer in answers])
    result = {o.pk: [] for o in occurrences}
    for answer in answers:
        result[answer.occurrence_id].append((
            answer,
            comments.get(answer.pk, []),
            _comment_form(answer),
        ))
    return result


def _occurrence_page(item, request):
    """The occurrences to show: the newest first; from ``?before=`` (a date)
    on, or from ``?occurrence=`` on; and where the next page starts"""
    occurrences = Occurrence.objects.filter(question__item=item)
    if before := request.GET.get("before"):
        try:
            occurrences = occurrences.filter(date__lt=dt.date.fromisoformat(before))
        except ValueError as error:
            raise Http404("Bad date") from error
    elif pk := request.GET.get("occurrence"):
        try:
            chosen = get_object_or_404(occurrences, pk=int(pk))
        except ValueError as error:
            raise Http404("Bad occurrence") from error
        occurrences = occurrences.filter(date__lte=chosen.date)
    found = list(occurrences.order_by("-date", "-pk")[: OCCURRENCES_PER_PAGE + 1])
    more = len(found) > OCCURRENCES_PER_PAGE
    found = found[:OCCURRENCES_PER_PAGE]
    return found, found[-1].date.isoformat() if more else None


def question(request, pk):
    item = question_for(request, pk)
    question = item.question
    user = request.user
    occurrences, more = _occurrence_page(item, request)
    answers = _answers(request, occurrences)
    latest = ops.latest_occurrence(item)
    # Not always the first row: an imported occurrence may be newer (found
    # 2026-11-29, verification round 7)
    is_latest_page = latest is not None and latest in occurrences
    rows = [(o, answers[o.pk]) for o in occurrences]
    people = sorted(
        item.project.people_known_to(user, question.people.all()),
        key=lambda u: (u.full_name or u.email or "").lower(),
    )
    missing = ops.missing(latest) if is_latest_page and latest else []
    # Authors linked only where the viewer can open their answers
    # (``question_person()``: clients only the members'; decided 2026-11-28
    # by the user, verification round 2)
    authors = {
        answer.author_id for found in answers.values() for answer, *_rest in found
    }
    known = item.project.known_ids(user)
    # Who hears about the answers, a list of its own (specs/checkins.md,
    # decided 2026-11-21); clients only learn about the members
    subscribers = item.project.people_known_to(
        user, [s.user for s in item.subscriptions.select_related("user")]
    )
    return render(
        request,
        "checkins/question.html",
        {
            "item": item,
            "question": question,
            "rows": rows,
            "more": more,
            "latest": latest,
            "missing": item.project.people_known_to(user, missing),
            "can_answer": ops.can_answer(user, item),
            # The header's "Answer", not for the latest asked before the
            # question was resumed (decided 2026-12-13 by the user,
            # verification round 28)
            "offer_latest": latest is not None and question.is_due(latest),
            # The header's button changes the person's answer to the latest
            # (decided 2026-12-13 by the user, verification round 27)
            "answered_latest": latest is not None
            and ops.active_answer(latest, user) is not None,
            "answered": {
                o.pk
                for o in occurrences
                if any(a.author_id == user.pk for a, _c, _f in answers[o.pk])
            },
            "people": people,
            "linked": authors if known is None else authors & known,
            # Who isn't asked is marked (decided 2026-11-28)
            "asked": ops.asked_ids(question),
            "mode": mail_mode(user, item),
            "modes": Mode.choices,
            "is_subscribed": is_subscribed(user, item),
            "subscribers": subscribers,
            # Listed once when they're the same (decided 2026-12-13 by the
            # user, UI review)
            "same_as_asked": bool(people)
            and {p.pk for p in subscribers} == {p.pk for p in people},
            "can_manage": not user.is_client,
            "is_paused": question.is_paused,
        },
    )


def question_person(request, pk, user_pk):
    """One person's answers over time, newest first, ``?before=`` a date;
    clients only of the project's members"""
    item = question_for(request, pk)
    person = get_object_or_404(User, pk=user_pk)
    if not item.project.people_known_to(request.user, [person]):
        raise Http404("Not a member")
    asked = item.question.people.filter(pk=person.pk).exists()
    visible = Item.objects.visible_to(request.user)
    answers = Answer.objects.filter(
        occurrence__question__item=item, author=person, item__in=visible
    ).select_related("item", "occurrence")
    if not asked and not answers.exists():
        raise Http404("Not asked")
    if before := request.GET.get("before"):
        try:
            answers = answers.filter(occurrence__date__lt=dt.date.fromisoformat(before))
        except ValueError as error:
            raise Http404("Bad date") from error
    # Paged by date, so a date's two answers (staff restored the older one
    # next to the newer) show together (decided 2026-11-29 by the user,
    # verification round 5)
    dates = list(
        answers
        .order_by("-occurrence__date")
        .values_list("occurrence__date", flat=True)
        .distinct()[: OCCURRENCES_PER_PAGE + 1]
    )
    more = len(dates) > OCCURRENCES_PER_PAGE
    dates = dates[:OCCURRENCES_PER_PAGE]
    found = answers.filter(occurrence__date__in=dates).order_by(
        "-occurrence__date", "-item__created_at", "-pk"
    )
    return render(
        request,
        "checkins/person.html",
        {
            "item": item,
            "person": person,
            "answers": found,
            "more": dates[-1].isoformat() if more else None,
        },
    )


# Answering -------------------------------------------------------------------


def _chosen_occurrence(request, item):
    """``?occurrence=``, else the latest; 404 for none or one of another
    question"""
    if pk := request.GET.get("occurrence") or request.POST.get("occurrence"):
        try:
            return get_object_or_404(
                Occurrence.objects.filter(question__item=item), pk=int(pk)
            )
        except ValueError as error:
            raise Http404("Bad occurrence") from error
    if (latest := ops.latest_occurrence(item)) is None:
        raise Http404("Not asked yet")
    return latest


def question_answer(request, pk):
    """The answer form of the latest occurrence, or ``?occurrence=``;
    shows the person's answer if they gave one, to change it"""
    item = question_for(request, pk)
    if not ops.can_answer(request.user, item):
        raise PermissionDenied
    # ``?answer=``: one of the person's active answers, each with its own
    # "Edit" (decided 2026-11-29 by the user, verification round 5); the
    # form posts the answer it shows, also without it (found 2026-11-29,
    # verification round 6: with another one active meanwhile, the post
    # edited the newest and the stale edit check blamed the person)
    if chosen := request.GET.get("answer") or request.POST.get("answer"):
        try:
            existing = ops.chosen_answer(item, request.user, int(chosen))
        except ValueError as error:
            raise Http404("Bad answer") from error
        if existing is not None:
            occurrence = existing.occurrence
        else:
            # Trashed meanwhile (another tab): the form answers its
            # occurrence, a client anew, staff restoring theirs (decided
            # 2026-11-29 by the user, verification round 6: a 404, the text
            # lost)
            trashed = (
                Answer.objects
                .filter(item=int(chosen), occurrence__question__item=item)
                .filter(author=request.user)
                .select_related("occurrence")
                .first()
            )
            if trashed is None:
                raise Http404("Not an answer of yours")
            occurrence = trashed.occurrence
            existing = ops.active_answer(occurrence, request.user)
            chosen = None
    else:
        occurrence = _chosen_occurrence(request, item)
        existing = ops.active_answer(occurrence, request.user)
    form = AnswerForm(
        request.POST or None,
        initial={"content": existing.content if existing else ""},
    )
    form.mentions(item, "content")
    base = request.POST.get("base") or (
        editing.version(existing.item) if existing else ops.NO_ANSWER
    )
    # Staff's answering again restores the answer from the trash: the form
    # says what that shows clients first, a post from before asks (decided
    # 2026-11-28, specs/access.md); clients answer anew
    trashed = ops.restorable_answer(occurrence, request.user)
    shows = restored_note(trashed) if trashed else ""
    if form.is_valid():
        try:
            answer = ops.answer(
                item,
                user=request.user,
                content=form.cleaned_data["content"],
                occurrence=occurrence,
                base=request.POST.get("base"),
                show_to_clients=bool(request.POST.get("show_to_clients")),
                answer=existing.item if chosen else None,
            )
        except editing.StaleEdit as exc:
            form.add_error(
                None,
                editing.stale_message(request.user, item.project, exc.who, exc.when),
            )
        except ops.RestoringShows:
            pass
        except ops.NotAllowed as exc:
            # Access lost since the check above (found 2026-11-29,
            # verification round 7): as the check answers, 404 for what the
            # person can't see anymore
            question_for(request, pk)
            raise PermissionDenied from exc
        except item_ops.Gone as exc:
            # The question trashed meanwhile (``ops.answer()``): the text
            # stays in the form
            form.add_error(None, str(exc))
        except ValueError as exc:
            # The answer the form shows trashed after the page read it
            # (verification round 8, 2026-11-29: a 500): the text stays,
            # sending it again answers as the plain form
            form.add_error(None, str(exc))
        else:
            return redirect(answer)
    if existing:
        editing.start(existing.item, request.user)
    return render(
        request,
        "checkins/answer.html",
        {
            "item": item,
            "occurrence": occurrence,
            "existing": existing,
            "region": f"answer-{existing.pk}-text" if existing else "",
            "form": form,
            "base": base,
            "shows": shows,
        },
    )


@require_POST
def answer_comment(request, pk):
    """A comment on an answer, from the question's page"""
    answer_item = item_for(request, pk, Kind.ANSWER)
    form = CommentForm(request.POST)
    if form.is_valid():
        try:
            comment = item_ops.add_comment(
                answer_item, author=request.user, content=form.cleaned_data["content"]
            )
        except item_ops.Gone as exc:
            # Trashed or out of sight meanwhile (verification round 9,
            # 2026-11-29)
            messages.error(request, str(exc))
        else:
            # At the comment (GitHub issue #12)
            return redirect(comment.get_absolute_url())
    return redirect(answer_item)
