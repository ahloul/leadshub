"""Lead pages (SRS §3.3; ROADMAP M5, M7).

- ``LeadListView`` /portal/leads/: the office's pipeline, with the stage
  counts, filters in the URL (?stage=&source=&assignee=&q=&page=) and new
  leads appearing without a reload (djust server push to ``office-<id>``,
  from ``leads.services``).
- ``LeadDetailView`` /portal/leads/<id>/: the lead, its answers and history;
  change the stage, add a note, and (with ``assign_leads``) assign it.
- ``LeadUploadView`` /back-office/leads/upload/: a media buyer uploads an
  organic batch (CSV) to a campaign or a pool. A plain Django form: the file
  goes up in one POST.

Guards (AGENTS.md, "Permission setup"): the broker pages need the client
portal and ``work_leads``; the upload page needs the back office and
``upload_lead_batches``. ``leads.services`` checks again on every change and
keeps each person inside their office and, under ROADMAP Q14, their own
leads.
"""

from urllib.parse import urlencode

from django import forms
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import redirect
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.generic import FormView
from djust import LiveView
from djust import decorators as live
from djust.auth import LoginRequiredLiveViewMixin
from djust.tenants import TenantMixin

from accounts import selectors as account_selectors
from campaigns import selectors as campaign_selectors
from leadshub.live import PageLanguageMixin

from . import selectors, services
from .models import EventKind, Source, Stage

PORTAL = services.PORTAL
WORK_LEADS = services.WORK_LEADS
ASSIGN_LEADS = services.ASSIGN_LEADS
BACK_OFFICE = services.BACK_OFFICE
UPLOAD_BATCHES = services.UPLOAD_BATCHES

def _param(params, key):
    value = params.get(key, "")
    if isinstance(value, (list, tuple)):
        value = value[-1] if value else ""
    return str(value).strip()


def _positive_int(text, default=0):
    return int(text) if text.isdigit() and int(text) > 0 else default


def _field_messages(error):
    if hasattr(error, "error_dict"):
        return {field: " ".join(errors[0].messages) for field, errors in error.error_dict.items()}
    return {"": " ".join(error.messages)}


def _decorate(lead):
    """What the rows need besides the model: where the lead came from."""
    lead.request_label = lead.request.target_label if lead.request_id else ""
    lead.request_code = lead.request.code if lead.request_id else ""
    return lead


class _LeadPage(
    LoginRequiredLiveViewMixin,
    PermissionRequiredMixin,
    TenantMixin,
    PageLanguageMixin,
    LiveView,
):
    permission_required = [PORTAL, WORK_LEADS]
    tenant_required = True
    abstract = True

    def mount(self, request, **kwargs):
        super().mount(request, **kwargs)
        # New leads for this office refresh the page (services._announce).
        if self._tenant is not None:
            self.push_scope = f"office-{self._tenant.id}"


class LeadListView(_LeadPage):
    """The office's pipeline (§3.3), newest first. Owners see every lead; members their own (Q14)."""

    template_name = "leads/list.html"
    abstract = False
    page_size = 25
    search_length = 100

    def mount(self, request, **kwargs):
        super().mount(request, **kwargs)
        self.arrived = 0
        self._apply(request.GET)

    def handle_params(self, params, uri):
        self._apply(params)

    def _apply(self, params):
        self.q = _param(params, "q")[: self.search_length]
        stage = _param(params, "stage")
        self.stage = stage if stage in Stage.values else ""
        source = _param(params, "source")
        self.source = source if source in Source.values else ""
        assignee = _param(params, "assignee")
        self.assignee = assignee if assignee == "none" or assignee.isdigit() else ""
        self.page = _positive_int(_param(params, "page"), default=1)
        self._load()

    def _load(self):
        self._visible = services.visible_leads(self.request.user)
        leads = selectors.pipeline(
            self._visible, stage=self.stage, source=self.source, assignee=self.assignee, search=self.q
        )
        self._page = Paginator(leads, self.page_size).get_page(self.page)
        self.page = self._page.number

    def _params(self, **changes):
        params = {
            "q": self.q,
            "stage": self.stage,
            "source": self.source,
            "assignee": self.assignee,
            "page": self.page if self.page > 1 else "",
        }
        params.update(changes)
        if str(params["page"]) == "1":
            params["page"] = ""
        return {key: str(value) for key, value in params.items() if value}

    def _page_query(self, number):
        return urlencode({**self._params(), "page": str(number)})

    def get_context_data(self, **kwargs):
        user = self.request.user
        sees_all = services.sees_all_leads(user)
        self.leads = [_decorate(lead) for lead in self._page.object_list]
        counts = selectors.stage_counts(self._visible)
        context = super().get_context_data(**kwargs)
        page = self._page
        context.update(
            {
                "stages": [
                    {"value": value, "label": label, "count": counts[value]}
                    for value, label in Stage.choices
                ],
                "total_leads": sum(counts.values()),
                "source_choices": Source.choices,
                "sees_all": sees_all,
                "people": list(account_selectors.office_lead_workers(self._tenant.id)) if sees_all else [],
                "filtered": bool(self.q or self.stage or self.source or self.assignee),
                "total": page.paginator.count,
                "page_count": page.paginator.num_pages,
                "previous_query": self._page_query(page.previous_page_number()) if page.has_previous() else "",
                "next_query": self._page_query(page.next_page_number()) if page.has_next() else "",
            }
        )
        return context

    _FILTERS = ("stage", "source", "assignee")

    @live.permission_required(WORK_LEADS)
    @live.event_handler()
    def set_filter(self, field: str = "", value: str = "", **kwargs):
        if field not in self._FILTERS:
            return
        self._apply(self._params(**{field: value, "page": ""}))
        self.live_patch(params=self._params())

    @live.permission_required(WORK_LEADS)
    @live.event_handler()
    def search(self, value: str = "", **kwargs):
        self._apply(self._params(q=str(value).strip(), page=""))
        self.live_patch(params=self._params())

    @live.permission_required(WORK_LEADS)
    @live.event_handler()
    def clear_filters(self, **kwargs):
        self._apply({})
        self.live_patch(params={})

    def handle_lead_arrived(self, lead_id=None, **kwargs):
        """A lead was delivered to the office (server push): read the list again."""
        self.arrived += 1
        self._load()


class LeadDetailView(_LeadPage):
    """One lead: who, what they answered, where they came from, and its history (§3.3)."""

    template_name = "leads/detail.html"
    abstract = False

    def mount(self, request, pk=0, **kwargs):
        super().mount(request, **kwargs)
        self.lead_id = int(pk)
        self.notice = ""
        self.field_errors = {}
        self.note = ""
        self._load()

    def _load(self):
        lead = selectors.lead_detail(services.visible_leads(self.request.user), self.lead_id)
        if lead is None:
            # Another office's lead, or (Q14) a colleague's: as if it didn't exist.
            raise Http404
        self._lead = _decorate(lead)

    def get_context_data(self, **kwargs):
        lead = self._lead
        self.lead = lead
        sees_all = services.sees_all_leads(self.request.user)
        events = list(selectors.history(lead))
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "stage_choices": Stage.choices,
                "answers": sorted((str(key).replace("_", " "), value) for key, value in (lead.answers or {}).items()),
                "events": events,
                "event_kinds": EventKind,
                "can_assign": sees_all,
                "people": list(account_selectors.office_lead_workers(lead.office_id)) if sees_all else [],
                "phone_digits": "".join(ch for ch in lead.phone_number if ch.isdigit() or ch == "+"),
            }
        )
        return context

    def _run(self, action, success, **kwargs):
        self.notice, self.field_errors = "", {}
        try:
            action(self.request.user, self.lead_id, **kwargs)
        except ValidationError as error:
            self.field_errors = _field_messages(error)
            return False
        except PermissionDenied:
            self.field_errors = {"": _("You can't change this lead.")}
            return False
        finally:
            self._load()
        self.notice = success
        return True

    @live.permission_required(WORK_LEADS)
    @live.event_handler()
    def set_stage(self, value: str = "", **kwargs):
        self._run(services.change_stage, _("Stage saved."), stage=str(value))

    @live.permission_required(WORK_LEADS)
    @live.event_handler()
    def add_note(self, note: str = "", **kwargs):
        self.note = str(note)[: services.NOTE_LENGTH + 100]
        if self._run(services.add_note, _("Note added."), note=self.note):
            self.note = ""

    @live.permission_required(ASSIGN_LEADS)
    @live.event_handler()
    def assign(self, value: str = "", **kwargs):
        assignee = int(value) if str(value).isdigit() else None
        self._run(services.assign, _("Assignment saved."), assignee_id=assignee)

    def handle_lead_arrived(self, lead_id=None, **kwargs):
        """Another lead arrived: nothing on this page changes."""
        self._skip_render = True


class BatchForm(forms.Form):
    target = forms.ChoiceField(label=gettext_lazy("Campaign or pool"))
    file = forms.FileField(
        label=gettext_lazy("CSV file"),
        help_text=gettext_lazy(
            "UTF-8 CSV. The first row names the columns: full_name and phone_number, then "
            "email and any other answers. Up to 5,000 leads."
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [("", gettext_lazy("Choose…"))]
        for record in campaign_selectors.batch_campaigns()[:500]:
            request = record.request
            choices.append(
                (
                    f"campaign:{record.pk}",
                    f"{request.code} · {request.target_label} · {request.office.company_name} ({record.external_id})",
                )
            )
        for pool in campaign_selectors.batch_pools()[:200]:
            label = _("%(code)s · %(project)s · %(count)d campaigns (%(adset)s)") % {
                "code": pool.code,
                "project": pool.target_label,
                "count": pool.member_count,
                "adset": pool.external_id,
            }
            choices.append((f"pool:{pool.pk}", label))
        self.fields["target"].choices = choices


class LeadUploadView(LoginRequiredMixin, PermissionRequiredMixin, FormView):
    """A media buyer uploads an organic batch (ROADMAP M5, Q15). All rows or none."""

    template_name = "leads/upload.html"
    form_class = BatchForm
    permission_required = [BACK_OFFICE, UPLOAD_BATCHES]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        form = context["form"]
        context["targets"] = form.fields["target"].choices
        context["chosen"] = form["target"].value() or ""
        context["target_errors"] = [str(e) for e in form["target"].errors]
        context["file_errors"] = [str(e) for e in form["file"].errors]
        context["file_help"] = str(form.fields["file"].help_text)
        context["done"] = self.request.GET.get("done", "")
        return context

    def form_valid(self, form):
        try:
            batch = services.import_batch(self.request.user, form.cleaned_data["file"], form.cleaned_data["target"])
        except ValidationError as error:
            for field, messages in getattr(error, "message_dict", {"file": error.messages}).items():
                for message in messages:
                    form.add_error(field if field in form.fields else None, message)
            return self.form_invalid(form)
        return redirect(f"{self.request.path}?{urlencode({'done': batch.row_count})}")
