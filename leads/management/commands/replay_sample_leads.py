"""Run sample Meta leads through the whole chain, without Meta (ROADMAP M7).

    manage.py replay_sample_leads --adset 6001_7721 --count 20

Each lead is a §6.1 webhook stored as Meta would send it, with the details
``GET /{leadgen_id}`` would return, then routed: a draw, a lead in the
winner's CRM and a draw log row. An ad set no campaign uses leaves the leads
waiting in staging, as real ones would. Never run it against production.
"""

import uuid

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from campaigns.integrations.fake import sample_lead, sample_webhook
from leads import services
from leads.models import InboundLead


class Command(BaseCommand):
    help = "Route sample Meta leads (SRS §6.1) for an ad set, without calling Meta."

    def add_arguments(self, parser):
        parser.add_argument("--adset", default="6001_7721", help="The Meta ad set ID the leads come from.")
        parser.add_argument("--count", type=int, default=1, help="How many leads (1 to 500).")

    def handle(self, *args, adset, count, **options):
        if not settings.DEBUG and not getattr(settings, "TESTING", False):
            raise CommandError("Sample leads are for development only (DEBUG is off).")
        if not 1 <= count <= 500:
            raise CommandError("--count must be between 1 and 500.")
        delivered = waiting = 0
        for number in range(1, count + 1):
            leadgen_id = f"sample_{uuid.uuid4().hex[:12]}"
            [inbound_id] = services.record_meta_webhook(sample_webhook(leadgen_id))
            InboundLead.objects.filter(pk=inbound_id).update(
                details=sample_lead(leadgen_id, adset, full_name=f"Sample Lead {number}")
            )
            lead = services.process(inbound_id)
            if lead is None:
                waiting += 1
            else:
                delivered += 1
                self.stdout.write(f"{lead.code} → {lead.office.company_name}")
        self.stdout.write(self.style.SUCCESS(f"{delivered} delivered, {waiting} waiting for their campaign."))
