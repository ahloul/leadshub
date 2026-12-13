"""The networks' lead webhooks (SRS §6.1; docs/INTEGRATIONS.md).

Public URLs, without sign-in or CSRF: each checks the network's own secret
instead, and refuses everything while that secret is not set.

- ``POST /api/v1/webhooks/meta/leadgen``: Meta signs the raw body with the
  app secret (``X-Hub-Signature-256: sha256=<hex>``). ``GET`` answers Meta's
  subscription check (``hub.mode=subscribe``, ``hub.verify_token``,
  ``hub.challenge``).
- ``POST /api/v1/webhooks/google/leadform``: the body carries the key set on
  the Google Ads lead form (``google_key``).

Both store each lead and answer at once; routing runs in the background
(``leads.tasks.process``), and a repeated lead id creates nothing.
"""

import hashlib
import hmac
import json
import logging

from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseForbidden, JsonResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from . import services

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 1024 * 1024


def _json(request):
    if len(request.body) > MAX_BODY_BYTES:
        return None
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def meta_signature_ok(body, header, secret):
    """Whether ``header`` is Meta's HMAC-SHA256 of ``body`` with the app secret."""
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


@method_decorator(csrf_exempt, name="dispatch")
class MetaLeadgenWebhook(View):
    http_method_names = ["get", "post"]

    def get(self, request):
        """Meta's subscription check: echo the challenge when the verify token matches."""
        token = services.webhook_settings()["meta_verify_token"]
        if (
            token
            and request.GET.get("hub.mode") == "subscribe"
            and hmac.compare_digest(request.GET.get("hub.verify_token", ""), token)
        ):
            return HttpResponse(request.GET.get("hub.challenge", ""), content_type="text/plain")
        return HttpResponseForbidden()

    def post(self, request):
        secret = services.webhook_settings()["meta_secret"]
        if not meta_signature_ok(request.body, request.headers.get("X-Hub-Signature-256", ""), secret):
            logger.warning("Meta leadgen webhook refused: bad or missing signature")
            return HttpResponseForbidden()
        payload = _json(request)
        if payload is None:
            return HttpResponseBadRequest()
        created = services.record_meta_webhook(payload)
        services.queue_processing(created)
        return JsonResponse({"received": len(created)})


@method_decorator(csrf_exempt, name="dispatch")
class GoogleLeadFormWebhook(View):
    http_method_names = ["post"]

    def post(self, request):
        key = services.webhook_settings()["google_key"]
        payload = _json(request)
        if payload is None:
            return HttpResponseBadRequest()
        if not key or not hmac.compare_digest(str(payload.get("google_key", "")), key):
            logger.warning("Google lead form webhook refused: bad or missing key")
            return HttpResponseForbidden()
        created = services.record_google_webhook(payload)
        services.queue_processing(created)
        return JsonResponse({"received": len(created)})
