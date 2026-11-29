"""Signing in names the person for the audit log and clears an invitation's
personal message; signing out ends pushes on that browser
(specs/web-push.md)"""

from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver


@receiver(user_logged_in)
def logged_in(sender, request, user, **kwargs):
    """The request was anonymous so far (``user_middleware``): what follows
    signing in is the person's change (specs/auditing.md, found 2026-11-28,
    verification)"""
    from biwak.accounts.middleware import set_user_name

    set_user_name(user)
    if user.invitation_message:
        # The invitation ends: its personal message isn't needed any more
        # (specs/activation.md, "Personal message")
        type(user).objects.filter(pk=user.pk).update(invitation_message="")
        user.invitation_message = ""


@receiver(user_logged_out)
def logged_out(sender, request, user, **kwargs):
    from biwak.accounts.views import signed_out

    if request is not None:
        signed_out(request, user)
