"""Review queue rules (SRS §4.1, FR-6.1, FR-6.2, FR-6.7; ROADMAP M4).

Every function takes the person acting and refuses what they may not do:

- Deciding, taking a task and creating the campaign need
  ``review_campaign_tasks`` (Media Buyer, Media Buying Lead, Platform Admin).
- Assigning needs ``assign_campaign_tasks`` (the lead and Platform Admin).
- A buyer decides tasks that are theirs or nobody's (deciding one that is
  nobody's makes it theirs). Someone who can assign tasks may decide any.
  ROADMAP Q13 (CONFIRM) lists this default.

The broker's campaign is a request (ROADMAP Q30). Once a task is approved,
the media buyer creates the real campaign on Meta or Google from the brief
and records it here (``create_campaign``); the request then goes Live.

Leads are told by email when a task comes within an hour of breaching
(``escalate_near_breach``, a django-q2 schedule every minute: ``leadshub/jobs.py``).

Relaunches (FR-6.12, ROADMAP M9): when an ad account is disabled,
``adops.services`` opens a relaunch task per halted ad set
(``open_relaunch_task``), with its brief written at once: there is nothing
to approve. The buyer recreates the campaign on a healthy account and
records it (``relaunch``), which closes the task.
"""

import logging
import re

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounts import selectors as account_selectors
from campaigns import services as campaign_services
from leadshub.emails import send_after_commit

from . import briefs
from .models import NEAR_BREACH, SLA, Brief, Kind, ReviewTask, TaskStatus

logger = logging.getLogger(__name__)

BACK_OFFICE = "accounts.access_back_office"
REVIEW = "accounts.review_campaign_tasks"
ASSIGN = "accounts.assign_campaign_tasks"
REASONS_LENGTH = 2000

# A Meta ad set or campaign ID, or a Google Ads campaign ID: digits only.
_NETWORK_ID = re.compile(r"\d{5,30}")


def _require(actor, perm):
    if not (actor.has_perm(BACK_OFFICE) and actor.has_perm(perm)):
        raise PermissionDenied


def _locked(task_id):
    task = ReviewTask.objects.select_for_update(of=("self",)).select_related("campaign").filter(
        pk=task_id
    ).first()
    if task is None:
        raise ValidationError(_("This task no longer exists."), code="missing")
    return task


def _open(task_id):
    task = _locked(task_id)
    if not task.is_open:
        raise ValidationError(_("This task was already decided."), code="decided")
    return task


def may_decide(actor, task):
    """Whether ``actor`` may decide ``task``, or create its campaign."""
    if not (actor.has_perm(BACK_OFFICE) and actor.has_perm(REVIEW)):
        return False
    return task.assigned_to_id in (None, actor.pk) or actor.has_perm(ASSIGN)


def _require_decider(actor, task):
    _require(actor, REVIEW)
    if not may_decide(actor, task):
        raise PermissionDenied


# Opening (from campaigns.services.run_campaign)


def open_campaign_task(campaign, now=None):
    """Run sent ``campaign`` to review: open its task, due in four hours (FR-6.1, FR-6.7)."""
    now = now or timezone.now()
    kind = (
        Kind.CAMPAIGN_RESENT
        if ReviewTask.objects.filter(campaign_id=campaign.pk).exists()
        else Kind.NEW_CAMPAIGN
    )
    try:
        with transaction.atomic():
            return ReviewTask.objects.create(
                campaign_id=campaign.pk, kind=kind, created_at=now, due_at=now + SLA
            )
    except IntegrityError:
        # One open task per campaign; Run can't reach here twice, so keep the first.
        return ReviewTask.objects.get(campaign_id=campaign.pk, status=TaskStatus.OPEN)


def open_relaunch_task(*, campaign_id, pool_id=None, from_account_id, now=None):
    """An ad account was disabled: open the task to relaunch one halted ad set, with its brief (FR-6.12).

    Due in four hours, like every task (FR-6.7). A pool's task is filed under
    one member (``pool_id`` set); the brief lists every member.
    """
    now = now or timezone.now()
    try:
        with transaction.atomic():
            task = ReviewTask.objects.create(
                campaign_id=campaign_id,
                kind=Kind.RELAUNCH,
                pool_id=pool_id,
                relaunch_from_id=from_account_id,
                created_at=now,
                due_at=now + SLA,
            )
    except IntegrityError:
        # The request already has an open task; the relaunch can't wait behind it unseen.
        logger.error("Campaign %s already has an open task; its relaunch task was not opened", campaign_id)
        raise ValidationError(
            _("A campaign on this account already has an open task. Close it, then try again."), code="open"
        ) from None
    Brief.objects.create(task=task, content=briefs.build_relaunch(task, now), generated_at=now)
    return task


# Assigning


@transaction.atomic
def assign(*, actor, task_id, assignee_id):
    """The lead gives the task to a media buyer, or takes it off them (``assignee_id`` None)."""
    _require(actor, ASSIGN)
    task = _open(task_id)
    assignee = None
    if assignee_id:
        assignee = account_selectors.staff_with(REVIEW).filter(pk=assignee_id).first()
        if assignee is None:
            raise ValidationError(_("Choose someone who can review tasks."), code="assignee")
    task.assigned_to = assignee
    task.assigned_at = timezone.now() if assignee else None
    task.save(update_fields=["assigned_to", "assigned_at"])
    return task


@transaction.atomic
def take(*, actor, task_id):
    """A media buyer takes a task nobody has yet."""
    _require(actor, REVIEW)
    task = _open(task_id)
    if task.assigned_to_id not in (None, actor.pk):
        raise ValidationError(_("Someone else already has this task."), code="taken")
    if task.assigned_to_id is None:
        task.assigned_to = actor
        task.assigned_at = timezone.now()
        task.save(update_fields=["assigned_to", "assigned_at"])
    return task


# Deciding


def _decide(task, actor, status, now):
    task.status = status
    task.decided_by = actor
    task.decided_at = now
    fields = ["status", "decided_by", "decided_at"]
    if task.assigned_to_id is None:
        task.assigned_to = actor
        task.assigned_at = now
        fields += ["assigned_to", "assigned_at"]
    return fields


def _not_relaunch(task):
    if task.is_relaunch:
        raise ValidationError(
            _("A relaunch has nothing to approve: record the new ad set to close it."), code="relaunch"
        )


@transaction.atomic
def approve(*, actor, task_id, now=None):
    """Approve: close the task and write its brief (FR-6.2). The campaign stays AI Building (ROADMAP Q12)."""
    now = now or timezone.now()
    task = _open(task_id)
    _require_decider(actor, task)
    _not_relaunch(task)
    if task.campaign.status != "ai_building":
        raise ValidationError(_("The campaign is no longer waiting for review."), code="campaign")
    task.save(update_fields=_decide(task, actor, TaskStatus.APPROVED, now))
    Brief.objects.create(task=task, content=briefs.build(task, now), generated_at=now)
    return task


@transaction.atomic
def reject(*, actor, task_id, reasons, now=None):
    """Ask for changes: the campaign goes back to the broker as Needs Changes, with the reasons."""
    now = now or timezone.now()
    task = _open(task_id)
    _require_decider(actor, task)
    _not_relaunch(task)
    reasons = (reasons or "").strip()
    if not reasons:
        raise ValidationError(_("Tell the broker what to change."), code="reasons")
    if len(reasons) > REASONS_LENGTH:
        raise ValidationError(
            _("Keep the reasons under %(count)d characters.") % {"count": REASONS_LENGTH},
            code="reasons",
        )
    fields = _decide(task, actor, TaskStatus.REJECTED, now)
    task.reasons = reasons
    task.save(update_fields=[*fields, "reasons"])
    campaign_services.send_back(task.campaign_id, reasons)
    return task


def _ids(channel, *, external_id, ad_account, network_campaign_id, need_account):
    """The IDs the buyer typed, checked; raises ``ValidationError`` keyed by field."""
    external_id = (external_id or "").strip()
    ad_account = str(ad_account or "").strip()
    network_campaign_id = (network_campaign_id or "").strip() if channel == "meta" else ""
    errors = {}
    if need_account:
        if not _NETWORK_ID.fullmatch(external_id):
            errors["external_id"] = _("Enter the ID the network gave, digits only.")
        if not ad_account.isdigit():
            errors["ad_account"] = _("Choose a healthy ad account from the list.")
    if network_campaign_id and not _NETWORK_ID.fullmatch(network_campaign_id):
        errors["network_campaign_id"] = _("Enter the ID the network gave, digits only.")
    if errors:
        raise ValidationError(errors)
    return external_id, ad_account, network_campaign_id


def _awaiting(actor, task_id):
    """The locked task, if ``actor`` may create its campaign and it is waiting for one."""
    task = _locked(task_id)
    _require_decider(actor, task)
    if not task.awaiting_deployment:
        raise ValidationError(
            _("Only an approved task waiting for its campaign can have one created."), code="state"
        )
    return task


def _network_build(campaign):
    """The request's build on Meta, if one was started (US-META-02)."""
    from ad_channels import build as meta_build

    return meta_build.existing_launch(campaign)


@transaction.atomic
def create_campaign(
    *, actor, task_id, external_id="", ad_account="", network_campaign_id="", pool="", now=None
):
    """The buyer created the approved request's campaign on the network: record it, and the request goes Live.

    ROADMAP Q30 and Q12. ``external_id`` is the routing key: the Meta ad set
    ID, or the Google Ads campaign ID. ``ad_account`` is the id of one of the
    platform's healthy ad accounts (``adops``; the page suggests one by the
    spreading rule, FR-6.11). ``network_campaign_id`` is the Meta campaign ID
    (Meta only, optional). ``pool`` is the id of a matching active pool to
    join (FR-7.1): the request then shares the pool's ad set and account, so
    neither is entered.
    """
    now = now or timezone.now()
    task = _awaiting(actor, task_id)
    if _network_build(task.campaign) is not None:
        raise ValidationError(
            _("This request has a build on Meta. Build it again there, or discard the build first."), code="meta"
        )
    pool_id = int(pool) if str(pool or "").strip().isdigit() else None
    external_id, ad_account, network_campaign_id = _ids(
        task.campaign.channel,
        external_id=external_id,
        ad_account=ad_account,
        network_campaign_id=network_campaign_id,
        need_account=pool_id is None,
    )
    campaign_services.record_platform_campaign(
        task.campaign_id,
        created_by=actor,
        ad_account_id=ad_account or None,
        external_id=external_id,
        network_campaign_id=network_campaign_id,
        pool_id=pool_id,
        now=now,
    )
    task.deployed_by = actor
    task.deployed_at = now
    task.save(update_fields=["deployed_by", "deployed_at"])
    return task


def build_on_network(*, actor, task_id, ad_account, page_id, lead_form_id, settings=None, now=None):
    """Build the approved request's campaign on Meta, record it, and the request goes Live (US-META-02, FR-6.10).

    The same rules as ``create_campaign``. The build runs outside any
    transaction: each Meta ID is committed as Meta returns it, so a failed
    build resumes (``ad_channels.build``). If recording then fails, the
    campaign is paused on Meta so nothing delivers that LeadsHub doesn't know
    about. Meta's refusals come out as ``ValidationError``.
    """
    from ad_channels import build as meta_build
    from campaigns.integrations import client_for
    from campaigns.integrations.base import IntegrationError

    now = now or timezone.now()
    with transaction.atomic():
        task = _awaiting(actor, task_id)
    campaign = task.campaign
    client = client_for(campaign.channel)
    if not client.builds_on_network:
        raise ValidationError(_("This network isn't built from LeadsHub. Create the campaign by hand."), code="manual")
    try:
        external_id = client.launch(
            campaign, ad_account=ad_account, page_id=page_id, lead_form_id=lead_form_id,
            settings=settings, launched_by=actor,
        )
    except IntegrationError as error:
        raise ValidationError(str(error), code="network") from None
    try:
        with transaction.atomic():
            task = _awaiting(actor, task_id)
            campaign_services.record_platform_campaign(
                campaign.pk,
                created_by=actor,
                ad_account_id=ad_account.pk,
                external_id=external_id,
                network_campaign_id=meta_build.existing_launch(campaign).meta_campaign_id,
                now=now,
            )
            task.deployed_by = actor
            task.deployed_at = now
            task.save(update_fields=["deployed_by", "deployed_at"])
    except Exception as error:
        # It runs on Meta but isn't recorded here: pause it, and leave the build
        # failed so the page offers "Build again" or "Discard build".
        try:
            client.pause(campaign)
        except IntegrationError:
            logger.exception("Couldn't pause campaign %s on Meta after recording failed", campaign.pk)
        reason = " ".join(getattr(error, "messages", None) or [str(error)])
        meta_build.mark_failed(
            campaign, _("Built on Meta and paused again, because LeadsHub couldn't record it: %(reason)s")
            % {"reason": reason},
        )
        raise
    return task


def discard_network_build(*, actor, task_id):
    """Delete a failed build from Meta, so the request can be built again or created by hand."""
    from ad_channels import build as meta_build

    with transaction.atomic():
        task = _awaiting(actor, task_id)
    try:
        meta_build.discard_build(task.campaign)
    except meta_build.LaunchError as error:
        raise ValidationError(str(error), code="network") from None


@transaction.atomic
def relaunch(*, actor, task_id, external_id="", ad_account="", network_campaign_id="", now=None):
    """The buyer recreated a halted campaign or pool on a healthy account: record it and close the task (FR-6.12).

    Same IDs as "Create campaign". The broker's request stays as it was; the
    leads that waited go to the relaunched campaign.
    """
    now = now or timezone.now()
    task = _open(task_id)
    _require_decider(actor, task)
    if not task.is_relaunch:
        raise ValidationError(_("Only a relaunch task records a relaunch."), code="state")
    external_id, ad_account, network_campaign_id = _ids(
        task.campaign.channel,
        external_id=external_id,
        ad_account=ad_account,
        network_campaign_id=network_campaign_id,
        need_account=True,
    )
    campaign_services.relaunch(
        created_by=actor,
        campaign_id=None if task.pool_id else task.campaign_id,
        pool_id=task.pool_id,
        ad_account_id=ad_account,
        external_id=external_id,
        network_campaign_id=network_campaign_id,
        now=now,
    )
    fields = _decide(task, actor, TaskStatus.RELAUNCHED, now)
    task.deployed_by = actor
    task.deployed_at = now
    task.save(update_fields=[*fields, "deployed_by", "deployed_at"])
    return task


# SLA escalation (FR-6.7; scheduled in leadshub.jobs)


def escalate_near_breach(now=None):
    """Tell the leads about open tasks with an hour or less left. Each task once; returns how many.

    ROADMAP Q13(b) and Q20 (CONFIRM): at one hour left, by email to everyone
    who can assign tasks (the Media Buying Lead by default).
    """
    now = now or timezone.now()
    due = ReviewTask.objects.filter(
        status=TaskStatus.OPEN, escalated_at__isnull=True, due_at__lte=now + NEAR_BREACH
    ).values_list("pk", flat=True)
    escalated = []
    for task_id in list(due):
        # The conditional update makes this safe if two runners overlap.
        if ReviewTask.objects.filter(pk=task_id, escalated_at__isnull=True).update(escalated_at=now):
            escalated.append(task_id)
    if not escalated:
        return 0
    tasks = list(
        ReviewTask.objects.filter(pk__in=escalated)
        .select_related("campaign__office", "assigned_to")
        .order_by("due_at")
    )
    recipients = list(
        account_selectors.staff_with(ASSIGN).exclude(email="").values_list("email", flat=True)
    )
    if not recipients:
        logger.warning("No one can be told that %d review tasks are near breach", len(tasks))
        return len(tasks)
    language = settings.LANGUAGE_CODE
    with translation.override(language):
        link = settings.SITE_BASE_URL + reverse("review_queue") + "?show=near_breach"
        rows = [_escalation_row(task, now) for task in tasks]
    send_after_commit(
        "reviews/email/near_breach",
        {"count": len(tasks), "rows": rows, "link": link},
        recipients,
        language=language,
    )
    return len(tasks)


def _escalation_row(task, now):
    left = task.due_at - now
    minutes = max(0, int(left.total_seconds() // 60))
    if left.total_seconds() <= 0:
        when = gettext_lazy("past due")
    else:
        when = _("%(minutes)d min left") % {"minutes": minutes}
    who = task.assigned_to.get_full_name() or task.assigned_to.get_username() if task.assigned_to else _("nobody")
    return (
        task.code,
        _("%(campaign)s for %(office)s · %(when)s · assigned to %(who)s")
        % {
            "campaign": task.campaign.code,
            "office": task.campaign.office.company_name,
            "when": when,
            "who": who,
        },
    )
