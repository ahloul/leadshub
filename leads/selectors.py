"""Reads for the pipeline pages and the back office (SRS §3.3; ROADMAP M5, M7).

Broker reads start from ``services.visible_leads(actor)``, which keeps them
inside the actor's office and, under ROADMAP Q14, to their own leads.
"""

from dataclasses import dataclass
from datetime import datetime

from django.db.models import Count, Q

from campaigns.selectors import Destination

from .models import InboundLead, InboundStatus, Lead, LeadEvent, Source, Stage  # noqa: F401

PAGE_SIZE = 25


def pipeline(leads, *, stage="", source="", assignee="", search=""):
    """``leads`` narrowed by the list's filters, newest first, with what the rows show."""
    if stage in Stage.values:
        leads = leads.filter(stage=stage)
    if source in Source.values:
        leads = leads.filter(source=source)
    if assignee == "none":
        leads = leads.filter(assigned_to__isnull=True)
    elif assignee.isdigit():
        leads = leads.filter(assigned_to_id=int(assignee))
    search = search.strip()
    if search:
        query = Q(full_name__icontains=search) | Q(phone_number__icontains=search) | Q(email__icontains=search)
        digits = search.upper().removeprefix("LD-").lstrip("0")
        if digits.isdigit():
            query |= Q(pk=int(digits))
        leads = leads.filter(query)
    return leads.select_related(
        "assigned_to", "request__project", "request__area", "request__developer", "request__unit_type"
    ).order_by("-created_at", "-pk")


def stage_counts(leads):
    """Stage value → how many of ``leads`` are in it."""
    counts = dict(leads.values_list("stage").annotate(n=Count("pk")).values_list("stage", "n"))
    return {stage: counts.get(stage, 0) for stage in Stage.values}


def lead_detail(leads, lead_id):
    return (
        leads.select_related(
            "assigned_to", "request__project", "request__area", "request__developer", "request__unit_type"
        )
        .filter(pk=lead_id)
        .first()
    )


def history(lead):
    return LeadEvent.objects.filter(lead=lead).select_related("actor", "assignee").order_by("-created_at", "-pk")


def waiting_count():
    """Leads waiting for their campaign or failed: the back office's staging badge (FR-7.6)."""
    return InboundLead.objects.filter(status__in=[InboundStatus.UNMAPPED, InboundStatus.FAILED]).count()


def project_lead_channels(project_ids, *, since):
    """Leads delivered since ``since`` per project, by channel (ROADMAP Q31, the projects view).

    ``{project_id: {"organic": n, "own_page": n, "platform": n}}``: organic
    uploads; leads from requests that ran on the broker's own page or account;
    the rest came through the platform's pages. Counts only, never the leads.
    """
    organic = Q(is_organic=True) | Q(source=Source.ORGANIC)
    own_page = Q(request__destination=Destination.OWN_ACCOUNT, is_organic=False) & ~Q(source=Source.ORGANIC)
    rows = (
        Lead.objects.filter(request__project_id__in=project_ids, created_at__gte=since)
        .values("request__project_id")
        .annotate(total=Count("pk"), organic=Count("pk", filter=organic), own_page=Count("pk", filter=own_page))
    )
    return {
        row["request__project_id"]: {
            "organic": row["organic"],
            "own_page": row["own_page"],
            "platform": row["total"] - row["organic"] - row["own_page"],
        }
        for row in rows
    }


@dataclass(frozen=True)
class PageLeads:
    """What the latest Meta lead of a Page says about it (the Business Manager's "Next steps").

    ``state``: ``arriving`` (Meta let LeadsHub read it), ``blocked`` (refused:
    Leads access), ``failing`` (another error), ``pending`` (not read yet).
    """

    state: str
    at: datetime


def meta_page_leads(page_ids):
    """The latest Meta lead of each Page in ``page_ids``, keyed by Page ID, from the webhooks' ``page_id`` (§6.1)."""
    from campaigns.integrations.meta import LEADS_ACCESS_HINT

    wanted = {str(page_id) for page_id in page_ids}
    found = {}
    if not wanted:
        return found
    rows = (
        InboundLead.objects.filter(source=Source.META, payload__page_id__in=sorted(wanted))
        .order_by("-received_at", "-pk")
        .values("payload__page_id", "status", "error", "received_at")
    )
    for row in rows.iterator():
        page_id = str(row["payload__page_id"])
        if page_id in found:
            continue
        status = row["status"]
        if status == InboundStatus.FAILED:
            state = "blocked" if LEADS_ACCESS_HINT in (row["error"] or "") else "failing"
        elif status == InboundStatus.RECEIVED:
            state = "pending"
        else:  # delivered, waiting for its campaign or a test lead: Meta let us read it
            state = "arriving"
        found[page_id] = PageLeads(state=state, at=row["received_at"])
        if len(found) == len(wanted):
            break
    return found
