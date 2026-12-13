"""A stand-in for the Graph API, for tests and demos (ROADMAP M7). Never for production.

``FakeClient.leads`` maps a leadgen id to the JSON ``GET /{leadgen_id}``
would return (SRS §6.1). A lead id that isn't there fails like a network
error, so the retry path can be tested too. ``FakeClient.health`` maps an
ad account's id to what the network reports about it (ROADMAP M9). Use it with
``AD_PLATFORM_CLIENTS = {"meta": "campaigns.integrations.fake.FakeClient"}``.
"""

from .base import AdPlatformClient, IntegrationError


class FakeClient(AdPlatformClient):
    leads = {}
    # Account external id → "healthy" or "disabled" (adops.services.check_health).
    health = {}

    def account_health(self, account):
        return self.health.get(account.external_id)

    def fetch_lead(self, lead_id):
        try:
            return dict(self.leads[lead_id])
        except KeyError:
            raise IntegrationError(f"The fake network has no lead {lead_id}.") from None


def sample_lead(leadgen_id, adset_id, *, full_name="Customer Name", phone="+201000000000", created_time=None):
    """A lead's details shaped like the §6.1 example."""
    return {
        "id": leadgen_id,
        "created_time": created_time or "2026-11-03T10:42:00+02:00",
        "ad_id": "238991_0012",
        "adset_id": adset_id,
        "campaign_id": "120330_7721",
        "form_id": "771200_55",
        "is_organic": False,
        "field_data": [
            {"name": "full_name", "values": [full_name]},
            {"name": "phone_number", "values": [phone]},
            {"name": "preferred_unit_type", "values": ["Townhouse"]},
        ],
    }


def sample_webhook(*leadgen_ids, page_id="109823471029", created_time=1762595518):
    """A leadgen webhook body like the §6.1 example, one change per id."""
    return {
        "object": "page",
        "entry": [
            {
                "id": page_id,
                "time": created_time + 2,
                "changes": [
                    {
                        "field": "leadgen",
                        "value": {
                            "ad_id": "238991_0012",
                            "form_id": "771200_55",
                            "leadgen_id": leadgen_id,
                            "created_time": created_time,
                        },
                    }
                    for leadgen_id in leadgen_ids
                ],
            }
        ],
    }
