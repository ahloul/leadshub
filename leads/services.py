"""Lead intake, routing and the broker's pipeline (SRS §3.3, §4.3, §6.1; ROADMAP M5, M7).

Intake and routing (no person acting; the network or a job calls them):

1. ``record_meta_webhook`` / ``record_google_webhook`` store each lead as an
   ``InboundLead`` first, as received, and ignore a lead id seen before. The
   webhook views queue ``leads.tasks.process`` for each new one.
2. ``process`` fetches Meta's details when the webhook didn't carry them
   (``client_for("meta").fetch_lead``), finds the campaigns behind the
   routing ID (``campaigns.selectors.routing_candidates``), draws one by
   daily budget (``leads.routing``), and in one transaction creates the
   ``Lead`` in the winner's office, its first history entry and the
   ``RoutingDrawLog`` (FR-7.8, FR-7.9). With no campaign the lead waits as
   ``unmapped`` (FR-7.6). Safe to run twice.
3. ``route_waiting`` runs again for waiting leads once a media buyer records
   the campaign with their routing ID (``campaigns.services``).

Deducting a fee on delivery (§4.3 step 4) waits for ROADMAP Q4.

The pipeline (a broker acting): each function takes the person and refuses
what they may not do. ``work_leads`` opens leads; a lead of another office is
``PermissionDenied``. ROADMAP Q14 (CONFIRM): people with ``assign_leads``
(the owner) see and assign every lead of the office; others see their own.

Organic batches (``import_batch``, ROADMAP Q15): a media buyer with
``upload_lead_batches`` uploads a CSV to a campaign or a pool. Every row is
checked first; one bad row saves nothing.
"""

import csv
import io
import logging
import re

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts import selectors as account_selectors
from campaigns import selectors as campaign_selectors
from campaigns.integrations import client_for
from campaigns.integrations.base import IntegrationError

from . import parsers, routing
from .models import (
    EventKind,
    InboundLead,
    InboundStatus,
    Lead,
    LeadBatch,
    LeadEvent,
    RoutingDrawLog,
    Source,
    Stage,
)

logger = logging.getLogger(__name__)

PORTAL = "accounts.access_client_portal"
WORK_LEADS = "accounts.work_leads"
ASSIGN_LEADS = "accounts.assign_leads"
BACK_OFFICE = "accounts.access_back_office"
UPLOAD_BATCHES = "accounts.upload_lead_batches"
ROUTE_AGAIN = "accounts.manage_master_data"

NOTE_LENGTH = 2000
DELIVERY_TARGET_SECONDS = 60  # FR-7.12

# Organic uploads (ROADMAP Q15).
MAX_BATCH_ROWS = 5000
MAX_BATCH_BYTES = 2 * 1024 * 1024
_PHONE = re.compile(r"\+?[\d\s\-().]{6,30}")


# Intake


def record_meta_webhook(payload, *, received_at=None):
    """Store each leadgen change of a Meta webhook (§6.1). Returns the ids of new ``InboundLead`` rows."""
    received_at = received_at or timezone.now()
    created = []
    for change in parsers.meta_leadgen_changes(payload):
        inbound = _store(Source.META, str(change["leadgen_id"])[:128], change, None, received_at)
        if inbound is not None:
            created.append(inbound.pk)
    return created


def record_google_webhook(payload, *, received_at=None):
    """Store a Google Ads lead form submission. It carries the details, so nothing is fetched."""
    received_at = received_at or timezone.now()
    lead_id = str(payload.get("lead_id") or "").strip()[:128]
    if not lead_id:
        return []
    details = {key: value for key, value in payload.items() if key != "google_key"}
    inbound = _store(
        Source.GOOGLE, lead_id, details, details, received_at, is_test=bool(payload.get("is_test"))
    )
    return [inbound.pk] if inbound is not None else []


def _store(source, external_id, payload, details, received_at, is_test=False):
    """The new ``InboundLead``, or None when this lead id was stored before (a repeated webhook)."""
    try:
        with transaction.atomic():
            return InboundLead.objects.create(
                source=source,
                external_id=external_id,
                payload=payload,
                details=details,
                is_test=is_test,
                received_at=received_at,
            )
    except IntegrityError:
        return None


def queue_processing(inbound_ids):
    """Process the stored leads in the background once the transaction commits."""
    from leadshub.jobs import enqueue

    for inbound_id in inbound_ids:
        # robust: with Q_SYNC (DEBUG) the task runs right here, inside the
        # webhook's request. Its failure is already on the InboundLead and
        # retried; it must not turn the webhook's answer into a 500.
        transaction.on_commit(lambda inbound_id=inbound_id: enqueue("leads.tasks.process", inbound_id), robust=True)


# Routing


def _details(inbound):
    if inbound.source == Source.GOOGLE:
        return parsers.google_details(inbound.details or {})
    return parsers.meta_details(inbound.details or {})


def process(inbound_id, now=None):
    """Deliver one stored lead, or leave it waiting for its campaign. Returns the ``Lead`` or None.

    The Graph API call happens outside the transaction, so a slow network
    holds no lock. A failure is recorded and raised again, so the job is
    retried; the lead stays stored either way.
    """
    inbound = InboundLead.objects.filter(pk=inbound_id).first()
    if inbound is None or inbound.status == InboundStatus.DELIVERED:
        return None
    if inbound.details is None:
        try:
            details = client_for(inbound.source).fetch_lead(inbound.external_id)
        except IntegrationError as error:
            InboundLead.objects.filter(pk=inbound.pk).update(
                status=InboundStatus.FAILED, error=str(error)[:2000], attempts=inbound.attempts + 1
            )
            raise
        InboundLead.objects.filter(pk=inbound.pk, details__isnull=True).update(details=details)
    return _route(inbound_id, now=now)


@transaction.atomic
def _route(inbound_id, now=None):
    inbound = InboundLead.objects.select_for_update().get(pk=inbound_id)
    if inbound.status == InboundStatus.DELIVERED:
        return None
    now = now or timezone.now()
    details = _details(inbound)
    inbound.routing_id = details.routing_id
    inbound.attempts += 1
    inbound.processed_at = now
    inbound.error = ""
    channel = inbound.source
    if inbound.is_test:
        # Decided 2026-12-13 (ROADMAP M7): test data stops here, with the
        # routing ID it carried, and never reaches a broker.
        inbound.status = InboundStatus.TEST
        inbound.save(update_fields=["routing_id", "attempts", "processed_at", "error", "status"])
        logger.info("Test lead %s %s kept in staging (routing ID %r)", channel, inbound.external_id, details.routing_id)
        return None
    pool, records = campaign_selectors.routing_candidates(channel, details.routing_id) if details.routing_id else (None, [])
    if not records:
        inbound.status = InboundStatus.UNMAPPED
        inbound.save(update_fields=["routing_id", "attempts", "processed_at", "error", "status"])
        logger.info("Lead %s %s waits: no campaign for %r", channel, inbound.external_id, details.routing_id)
        return None
    lead = _deliver(
        records,
        pool=pool,
        routing_id=details.routing_id,
        now=now,
        source=inbound.source,
        external_id=inbound.external_id,
        details=details,
        received_at=inbound.received_at,
    )
    inbound.status = InboundStatus.DELIVERED
    inbound.save(update_fields=["routing_id", "attempts", "processed_at", "error", "status"])
    seconds = lead.delivery_seconds
    if seconds is not None and seconds > DELIVERY_TARGET_SECONDS:
        logger.warning("Lead %s took %.0f s to deliver (target %d s, FR-7.12)", lead.code, seconds, DELIVERY_TARGET_SECONDS)
    return lead


def _deliver(records, *, pool, routing_id, now, source, details, external_id="", received_at=None, batch=None):
    """Draw the office among ``records`` and create the lead, its history entry and the draw log."""
    candidates = [
        routing.Candidate(
            office_id=record.request.office_id,
            request_id=record.request_id,
            daily_budget_usd=record.request.daily_budget_usd,
        )
        for record in records
    ]
    result = routing.draw(candidates)
    lead = Lead.objects.create(
        office_id=result.winner["office"],
        request_id=result.winner["request"],
        source=source,
        external_id=external_id,
        routing_id=routing_id,
        batch=batch,
        full_name=details.full_name,
        phone_number=details.phone_number,
        email=details.email,
        answers=details.answers,
        is_organic=details.is_organic or source == Source.ORGANIC,
        signed_up_at=details.signed_up_at,
        received_at=received_at,
        created_at=now,
    )
    LeadEvent.objects.create(lead=lead, kind=EventKind.CREATED, to_stage=Stage.NEW, created_at=now)
    RoutingDrawLog.objects.create(
        lead=lead,
        routing_id=routing_id,
        pool=pool,
        seed=result.seed,
        weights=result.weights,
        drawn_office_id=result.winner["office"],
        drawn_weight=result.drawn_weight,
        executed_at=now,
    )
    office_id = lead.office_id
    transaction.on_commit(lambda: _announce(office_id, lead.pk))
    return lead


def _announce(office_id, lead_id):
    """Refresh the office's open pipeline pages (djust server push). Never fails the delivery."""
    try:
        from djust import push_to_view

        push_to_view(
            "leads.views.LeadListView",
            handler="handle_lead_arrived",
            payload={"lead_id": lead_id},
            scope=f"office-{office_id}",
            tenant=str(office_id),
        )
    except Exception:  # the lead is saved; a page that misses this push shows it on reload
        logger.warning("Couldn't push lead %s to office %s's pages", lead_id, office_id, exc_info=True)


def route_waiting(channel, routing_id):
    """Route again the leads that waited for ``routing_id`` (a campaign was just recorded). Returns how many were delivered."""
    waiting = InboundLead.objects.filter(
        source=channel, routing_id=routing_id, status__in=[InboundStatus.UNMAPPED, InboundStatus.RECEIVED]
    ).order_by("received_at", "pk").values_list("pk", flat=True)
    delivered = 0
    for inbound_id in list(waiting):
        if _route(inbound_id) is not None:
            delivered += 1
    return delivered


def route_again(actor, inbound_ids):
    """Staff ask to try waiting or failed leads again (the staging admin). Queues each; returns how many."""
    if not (actor.has_perm(BACK_OFFICE) and actor.has_perm(ROUTE_AGAIN)):
        raise PermissionDenied
    ids = list(
        InboundLead.objects.filter(pk__in=inbound_ids)
        .exclude(status__in=[InboundStatus.DELIVERED, InboundStatus.TEST])
        .values_list("pk", flat=True)
    )
    queue_processing(ids)
    return len(ids)


# The pipeline (§3.3)


def _office_of(actor):
    office_id = account_selectors.office_id_of(actor)
    if office_id is None or not (actor.has_perm(PORTAL) and actor.has_perm(WORK_LEADS)):
        raise PermissionDenied
    return office_id


def sees_all_leads(actor):
    """ROADMAP Q14 (CONFIRM): whoever may assign leads sees every lead of the office."""
    return actor.has_perm(ASSIGN_LEADS)


def visible_leads(actor):
    """The leads ``actor`` may open: their office's, and only their own without ``assign_leads``."""
    office_id = _office_of(actor)
    leads = Lead.objects.filter(office_id=office_id)
    if not sees_all_leads(actor):
        leads = leads.filter(assigned_to=actor)
    return leads


def _lead_for(actor, lead_id, *, lock=False):
    leads = visible_leads(actor)
    if lock:
        leads = leads.select_for_update()
    lead = leads.filter(pk=lead_id).first()
    if lead is None:
        raise PermissionDenied
    return lead


@transaction.atomic
def change_stage(actor, lead_id, stage):
    """Move a lead to another pipeline stage, recorded in its history."""
    if stage not in Stage.values:
        raise ValidationError({"stage": _("Choose a stage from the list.")})
    lead = _lead_for(actor, lead_id, lock=True)
    if lead.stage == stage:
        return lead
    LeadEvent.objects.create(lead=lead, kind=EventKind.STAGE, actor=actor, from_stage=lead.stage, to_stage=stage)
    lead.stage = stage
    lead.save(update_fields=["stage", "updated_at"])
    return lead


@transaction.atomic
def add_note(actor, lead_id, note):
    """Add a note to a lead's history."""
    note = (note or "").strip()
    if not note:
        raise ValidationError({"note": _("Write the note first.")})
    if len(note) > NOTE_LENGTH:
        raise ValidationError({"note": _("Keep the note under %(count)d characters.") % {"count": NOTE_LENGTH}})
    lead = _lead_for(actor, lead_id, lock=True)
    LeadEvent.objects.create(lead=lead, kind=EventKind.NOTE, actor=actor, note=note)
    lead.save(update_fields=["updated_at"])
    return lead


@transaction.atomic
def assign(actor, lead_id, assignee_id):
    """Give a lead to a person of the office who works leads, or to no one. Needs ``assign_leads``."""
    if not actor.has_perm(ASSIGN_LEADS):
        raise PermissionDenied
    lead = _lead_for(actor, lead_id, lock=True)
    assignee = None
    if assignee_id:
        assignee = account_selectors.office_lead_workers(lead.office_id).filter(pk=assignee_id).first()
        if assignee is None:
            raise ValidationError({"assignee": _("Choose someone in your office who works leads.")})
    if lead.assigned_to_id == (assignee.pk if assignee else None):
        return lead
    LeadEvent.objects.create(lead=lead, kind=EventKind.ASSIGNED, actor=actor, assignee=assignee)
    lead.assigned_to = assignee
    lead.save(update_fields=["assigned_to", "updated_at"])
    return lead


# Organic batches (ROADMAP Q15)


def _batch_target(target):
    """``("campaign", record)`` or ``("pool", pool)`` from "campaign:<id>" / "pool:<id>"."""
    kind, _sep, raw_id = str(target or "").partition(":")
    if not raw_id.isdigit():
        return None, None
    if kind == "campaign":
        record = campaign_selectors.batch_campaigns().filter(pk=int(raw_id)).first()
        return ("campaign", record) if record else (None, None)
    if kind == "pool":
        pool = campaign_selectors.batch_pools().filter(pk=int(raw_id)).first()
        return ("pool", pool) if pool else (None, None)
    return None, None


def _read_rows(upload):
    if upload.size > MAX_BATCH_BYTES:
        raise ValidationError({"file": _("The file is larger than 2 MB. Split it into smaller batches.")})
    raw = upload.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValidationError({"file": _("Save the file as CSV in UTF-8 and upload it again.")})
    reader = csv.DictReader(io.StringIO(text))
    headers = [(name or "").strip().lower() for name in (reader.fieldnames or [])]
    if not ({"full_name", "name"} & set(headers)) or not ({"phone_number", "phone"} & set(headers)):
        raise ValidationError(
            {"file": _("The first row must name the columns, with at least full_name and phone_number.")}
        )
    reader.fieldnames = headers
    rows = list(reader)
    if not rows:
        raise ValidationError({"file": _("The file has no leads.")})
    if len(rows) > MAX_BATCH_ROWS:
        raise ValidationError(
            {"file": _("A batch can have at most %(count)d leads.") % {"count": MAX_BATCH_ROWS}}
        )
    return rows


def _row_details(row, routing_id):
    details = parsers.LeadDetails(routing_id=routing_id, is_organic=True)
    person = parsers.person_fields((key, value) for key, value in row.items() if key)
    details.full_name = person["full_name"]
    details.phone_number = person["phone_number"]
    details.email = person["email"]
    details.answers = {key: value for key, value in person["answers"].items() if value}
    errors = []
    if not details.full_name:
        errors.append(_("the name is empty"))
    if not _PHONE.fullmatch(details.phone_number):
        errors.append(_("the phone number is missing or not a number"))
    if details.email:
        try:
            validate_email(details.email)
        except ValidationError:
            errors.append(_("the email address isn't valid"))
    return details, errors


@transaction.atomic
def import_batch(actor, upload, target, now=None):
    """Upload organic leads to a campaign or a pool. All rows or none (ROADMAP M5, Q15).

    A batch for a campaign goes to its office; a batch for a pool runs the
    weighted draw for each lead, like the pool's own leads.
    """
    if not (actor.has_perm(BACK_OFFICE) and actor.has_perm(UPLOAD_BATCHES)):
        raise PermissionDenied
    now = now or timezone.now()
    kind, chosen = _batch_target(target)
    if chosen is None:
        raise ValidationError({"target": _("Choose the campaign or pool the leads came from.")})
    rows = _read_rows(upload)
    routing_id = chosen.external_id
    parsed, problems = [], []
    for number, row in enumerate(rows, start=2):  # row 1 is the header
        details, errors = _row_details(row, routing_id)
        if errors:
            problems.append(_("Row %(row)d: %(errors)s.") % {"row": number, "errors": "; ".join(errors)})
        parsed.append(details)
    if problems:
        shown = problems[:10]
        if len(problems) > 10:
            shown.append(_("…and %(count)d more rows.") % {"count": len(problems) - 10})
        raise ValidationError({"file": shown})
    if kind == "campaign":
        pool, records = None, [chosen]
    else:
        pool, records = campaign_selectors.routing_candidates(chosen.channel, routing_id)
        if not records:
            raise ValidationError({"target": _("This pool has no campaigns to give leads to.")})
    batch = LeadBatch.objects.create(
        file_name=getattr(upload, "name", "")[:255] or "batch.csv",
        row_count=len(parsed),
        platform_campaign=chosen if kind == "campaign" else None,
        pool=chosen if kind == "pool" else None,
        uploaded_by=actor,
        uploaded_at=now,
    )
    for details in parsed:
        _deliver(records, pool=pool, routing_id=routing_id, now=now, source=Source.ORGANIC, details=details, batch=batch)
    return batch


def webhook_settings():
    """The secrets the webhooks check; empty values refuse every request."""
    return {
        "meta_secret": getattr(settings, "META_APP_SECRET", None) or "",
        "meta_verify_token": getattr(settings, "META_WEBHOOK_VERIFY_TOKEN", ""),
        "google_key": getattr(settings, "GOOGLE_LEAD_FORM_KEY", ""),
    }
