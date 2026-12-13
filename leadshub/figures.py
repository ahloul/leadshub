"""Figures per project for the projects view (ROADMAP Q31, M10; SRS §2.2 Q25).

They combine three apps' reads (catalog, campaigns, leads), so they live
here rather than in any one of them. Totals only: no broker, customer or
spend detail ever leaves this module.
"""

from datetime import timedelta

from django.utils import timezone

from campaigns import selectors as campaign_selectors
from catalog import selectors as catalog_selectors
from leads import selectors as lead_selectors

WINDOW_DAYS = 30
# Fewer active brokers than this is shown as "fewer than 3", so a developer
# can't tell which broker runs their project (ROADMAP Q31).
MIN_BROKERS_SHOWN = 3


def project_figures(*, developer_id=None, hide_small=True, now=None):
    """One dict per active project (of ``developer_id``, or every developer).

    Keys: ``id``, ``name``, ``developer``, ``area``, ``brokers`` (None when
    hidden), ``few_brokers``, ``live``, ``organic``, ``own_page``,
    ``platform`` and ``leads``. Counts cover the last ``WINDOW_DAYS`` days,
    except ``live`` (now). With ``hide_small``, 1 or 2 brokers become
    ``brokers=None, few_brokers=True``.
    """
    since = (now or timezone.now()) - timedelta(days=WINDOW_DAYS)
    projects = list(catalog_selectors.projects(developer_id=developer_id))
    ids = [project.pk for project in projects]
    activity = campaign_selectors.project_activity(ids, since=since)
    channels = lead_selectors.project_lead_channels(ids, since=since)
    figures = []
    for project in projects:
        active = activity.get(project.pk, {})
        leads = channels.get(project.pk, {})
        brokers = active.get("brokers", 0)
        few = hide_small and 0 < brokers < MIN_BROKERS_SHOWN
        organic, own_page, platform = (leads.get(key, 0) for key in ("organic", "own_page", "platform"))
        figures.append(
            {
                "id": project.pk,
                "name": project.display_name,
                "developer": project.developer.display_name,
                "area": project.area.display_name,
                "brokers": None if few else brokers,
                "few_brokers": few,
                "live": active.get("live", 0),
                "organic": organic,
                "own_page": own_page,
                "platform": platform,
                "leads": organic + own_page + platform,
            }
        )
    return figures


def totals(figures):
    """The sums the page's summary cards show (brokers aren't summed: one may run several projects)."""
    return {
        key: sum(row[key] for row in figures)
        for key in ("live", "organic", "own_page", "platform", "leads")
    }
