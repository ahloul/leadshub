"""Create demo data for local/Docker testing: an office, one login per role,
a brokerage that signed itself up and waits for review, a small catalog, a
few creatives and two campaigns.

Safe to run repeatedly. Never run against production data.
"""

from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import BrokerOffice, Membership, OfficeRegistration, OfficeStatus, User
from accounts.roles import Role
from adops.demo import seed_ad_accounts
from campaigns.demo import seed_campaigns
from campaigns.models import Campaign
from catalog.demo import seed_catalog
from creatives.demo import seed_library
from reviews.demo import seed_reviews

DEMO_PASSWORD = "demo-pass-123"


class Command(BaseCommand):
    help = (
        "Create the demo office, logins for every role, a small catalog, a few creatives "
        "and two campaigns."
    )

    @transaction.atomic
    def handle(self, *args, **options):
        office, _ = BrokerOffice.objects.get_or_create(
            company_name="Nour Realty",
            defaults={
                "wallet_balance_egp": 250000,
                "wallet_balance_usd": 3180,
                "spend_tier": "gold",
                "feedback_score": 82,
            },
        )
        brokers = {}
        for username, first, last, roles in [
            ("demo", "Nour", "Hassan", [Role.BROKER_OWNER]),
            ("sara", "Sara", "Adel", [Role.BROKER_TEAM_MEMBER]),
        ]:
            user = self.demo_user(username, first, last, roles)
            Membership.objects.get_or_create(user=user, defaults={"office": office})
            brokers[username] = user

        # Internal staff (no office). "lead" is a Media Buyer promoted to team leader.
        staff = {}
        for username, first, last, roles in [
            ("platform", "Omar", "Fathy", [Role.PLATFORM_ADMIN]),
            ("lead", "Karim", "Saleh", [Role.MEDIA_BUYER, Role.MEDIA_BUYING_LEAD]),
            ("buyer", "Mona", "Zaki", [Role.MEDIA_BUYER]),
            ("content", "Laila", "Nabil", [Role.CONTENT_MANAGER]),
            ("finance", "Hany", "Mostafa", [Role.FINANCE_MANAGER]),
        ]:
            staff[username] = self.demo_user(username, first, last, roles)

        # A self-signed-up brokerage with its email confirmed, waiting for a
        # Platform Admin (admin > Broker offices > Sign-ups to review).
        applicant = self.demo_user("applicant", "Mona", "Said", [])
        if not hasattr(applicant, "office_registration"):
            pending = BrokerOffice.objects.create(
                company_name="Delta Brokers", status=OfficeStatus.PENDING
            )
            Membership.objects.create(user=applicant, office=pending)
            OfficeRegistration.objects.create(
                office=pending,
                applicant=applicant,
                phone_number="01012345678",
                language="en",
                email_confirmed_at=timezone.now(),
            )

        projects = seed_catalog()
        # A developer's own office (ROADMAP Q31): it runs campaigns like any
        # broker and also sees its projects' figures (/portal/projects/).
        developer_office, _ = BrokerOffice.objects.get_or_create(
            company_name="Orascom Sales",
            defaults={"developer": projects["o_west"].developer, "wallet_balance_egp": 100000},
        )
        developer = self.demo_user("developer", "Yasmin", "Farouk", [Role.BROKER_OWNER, Role.DEVELOPER])
        Membership.objects.get_or_create(user=developer, defaults={"office": developer_office})
        seed_library(projects)
        seed_campaigns(office, brokers["demo"], projects)
        # The platform's ad accounts (ROADMAP M9): 14 Meta accounts across 3 Business Managers.
        seed_ad_accounts()
        # The review queue (ROADMAP M4): the tasks behind each campaign's status.
        seed_reviews(Campaign.objects.filter(office=office), staff["buyer"])

        self.stdout.write(
            self.style.SUCCESS(
                "Demo ready. Password for every demo login: "
                f"{DEMO_PASSWORD}\n"
                "  brokers:  demo (owner), sara (team member)\n"
                "  developer office: developer (owner, sees its projects)\n"
                "  sign-up waiting for review: applicant\n"
                "  internal: platform, lead, buyer, content, finance"
            )
        )

    def demo_user(self, username, first, last, roles):
        user, created = User.objects.get_or_create(
            username=username,
            defaults={"email": f"{username}@example.com", "first_name": first, "last_name": last},
        )
        if created:
            user.set_password(DEMO_PASSWORD)
            user.save()
        user.groups.add(*Group.objects.filter(name__in=[r.value for r in roles]))
        return user

