"""Background tasks for leads (``leadshub.jobs.enqueue``). Each takes ids and is safe to run twice."""

from . import services


def process(inbound_id):
    """Deliver one stored lead (FR-7.12: queued as soon as the webhook is stored)."""
    lead = services.process(inbound_id)
    return lead.pk if lead else None


def route_waiting(channel, routing_id):
    """Deliver the leads that waited for a campaign just recorded with ``routing_id`` (FR-7.6)."""
    return services.route_waiting(channel, routing_id)
