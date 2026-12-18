"""The Meta SDK client's error handling and the Facebook Login code exchange (US-META-01).

Meta is never called. Connecting Business Managers is tested in
``adops/tests_meta.py``.
"""

import json
from unittest import mock

from django.test import TestCase, override_settings
from facebook_business.exceptions import FacebookRequestError

from .meta_ads import client as meta_client
from .meta_ads.client import MetaError, _TranslateErrors
from .test_utils import TOKEN


class MetaErrorTests(TestCase):
    """Criterion 7: Meta's errors are stored and shown without the token."""

    def sdk_error(self, message, code):
        body = json.dumps({"error": {"message": message, "code": code, "type": "OAuthException"}})
        return FacebookRequestError("boom", {"method": "GET", "path": "/me"}, 400, {}, body)

    def test_token_is_scrubbed_and_auth_errors_are_flagged(self):
        with self.assertRaises(MetaError) as caught, _TranslateErrors(TOKEN):
            raise self.sdk_error(f"Invalid token {TOKEN}", 190)
        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertIn("Meta error 190", str(caught.exception))
        self.assertTrue(caught.exception.token_rejected)
        self.assertIsNone(caught.exception.__cause__)


@override_settings(META_APP_ID="1", META_APP_SECRET="app-secret-xyz", META_API_VERSION="v27.0")
class ExchangeCodeTests(TestCase):
    """The code-for-token call and the business lookup, with HTTP mocked."""

    def response(self, status, body):
        r = mock.Mock(status_code=status, ok=status < 400)
        r.json.return_value = body
        return r

    def test_returns_access_token_and_sends_params(self):
        with mock.patch.object(meta_client.requests, "post", return_value=self.response(200, {"access_token": TOKEN})) as post:
            self.assertEqual(meta_client.exchange_code("the-code", "https://x/cb/"), TOKEN)
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://graph.facebook.com/v27.0/oauth/access_token")
        self.assertNotIn("params", kwargs)  # The secret stays out of the URL and its logs.
        self.assertEqual(
            kwargs["data"],
            {"client_id": "1", "client_secret": "app-secret-xyz", "redirect_uri": "https://x/cb/", "code": "the-code"},
        )
        self.assertTrue(kwargs["timeout"])

    def test_graph_error_is_scrubbed(self):
        body = {"error": {"message": "Bad code the-code for secret app-secret-xyz", "code": 100}}
        with mock.patch.object(meta_client.requests, "post", return_value=self.response(400, body)):
            with self.assertRaises(MetaError) as caught:
                meta_client.exchange_code("the-code", "u")
        text = str(caught.exception)
        self.assertNotIn("the-code", text)
        self.assertNotIn("app-secret-xyz", text)
        self.assertIn("Meta error 100", text)
        self.assertIsNone(caught.exception.__cause__)

    def test_graph_error_keeps_metas_full_explanation(self):
        body = {"error": {"message": "Invalid redirect_uri", "code": 191, "type": "OAuthException",
                          "error_user_msg": "The redirect URL isn't allowed in the app's settings.",
                          "fbtrace_id": "AbC123"}}
        with mock.patch.object(meta_client.requests, "post", return_value=self.response(400, body)):
            with self.assertRaises(MetaError) as caught:
                meta_client.exchange_code("the-code", "u")
        self.assertEqual(
            str(caught.exception),
            "Invalid redirect_uri: The redirect URL isn't allowed in the app's settings. "
            "(OAuthException, Meta error 191, trace AbC123)",
        )

    def test_exchange_network_error_is_scrubbed(self):
        import requests

        with mock.patch.object(meta_client.requests, "post", side_effect=requests.ConnectionError("x?code=the-code")):
            with self.assertRaisesMessage(MetaError, "Couldn't reach Meta; try again later."):
                meta_client.exchange_code("the-code", "u")

    def test_unexpected_error_body_is_a_meta_error(self):
        with mock.patch.object(meta_client.requests, "post", return_value=self.response(400, {"error": "string"})):
            with self.assertRaisesMessage(MetaError, "Meta refused the login code."):
                meta_client.exchange_code("the-code", "u")

    def test_exchange_hides_all_locals_from_error_reports(self):
        with mock.patch.object(meta_client.requests, "post", return_value=self.response(200, {"access_token": TOKEN})):
            meta_client.exchange_code("the-code", "u")
        # Django sets this on the wrapper when it runs; "__ALL__" hides the app secret too.
        self.assertEqual(meta_client.exchange_code.sensitive_variables, "__ALL__")

    def test_business_for_token_reads_id_and_name(self):
        with mock.patch.object(meta_client.User, "api_get", return_value={"client_business_id": "111"}), \
                mock.patch.object(meta_client.Business, "api_get", return_value={"id": "111", "name": "BM One"}):
            self.assertEqual(meta_client.MetaClient(TOKEN).business_for_token(), ("111", "BM One"))

    def test_missing_client_business_id_refused(self):
        with mock.patch.object(meta_client.User, "api_get", return_value={"id": "me"}):
            with self.assertRaisesMessage(MetaError, "system-user token") as caught:
                meta_client.MetaClient(TOKEN).business_for_token()
        self.assertTrue(caught.exception.token_rejected)


class TokenInvalidFlagTests(TestCase):
    """Only an expired or revoked token (190, 102) is invalid; a permission error (10, 200) isn't."""

    def error(self, code):
        body = json.dumps({"error": {"message": "x", "code": code, "type": "OAuthException"}})
        return FacebookRequestError("boom", {"method": "GET", "path": "/x"}, 400, {}, body)

    def test_flags(self):
        for code, invalid in ((190, True), (102, True), (10, False), (200, False), (100, False)):
            with self.subTest(code=code):
                with self.assertRaises(MetaError) as caught, _TranslateErrors(TOKEN):
                    raise self.error(code)
                self.assertEqual(caught.exception.token_invalid, invalid)


class ErrorDetailTests(TestCase):
    """Meta's own explanation reaches staff, not just "Invalid parameter (Meta error 100)"."""

    def translate(self, error):
        body = json.dumps({"error": error})
        with self.assertRaises(MetaError) as caught, _TranslateErrors(TOKEN):
            raise FacebookRequestError("boom", {"method": "POST", "path": "/x"}, 400, {}, body)
        return str(caught.exception)

    def test_code_and_subcode_are_kept_on_the_error(self):
        """Callers tell "no access" apart from other failures by Meta's codes (Leads access hint)."""
        body = json.dumps({"error": {"message": "Unsupported get request.", "code": 100, "error_subcode": 33}})
        with self.assertRaises(MetaError) as caught, _TranslateErrors(TOKEN):
            raise FacebookRequestError("boom", {"method": "GET", "path": "/x"}, 400, {}, body)
        self.assertEqual((caught.exception.code, caught.exception.subcode), (100, 33))

    def test_user_title_message_subcode_and_field_are_kept(self):
        text = self.translate({
            "message": "Invalid parameter", "code": 100, "error_subcode": 1885272,
            "error_user_title": "Budget Too Low",
            "error_user_msg": "The daily budget for this ad set must be at least $5.00.",
            "error_data": {"blame_field_specs": [["daily_budget"]]},
        })
        self.assertEqual(
            text,
            "Invalid parameter: Budget Too Low. The daily budget for this ad set must be at least $5.00. "
            "Field: daily_budget. (Meta error 100, subcode 1885272)",
        )

    def test_type_and_trace_id_are_kept_for_meta_support(self):
        text = self.translate({"message": "Invalid parameter", "code": 100, "type": "OAuthException",
                               "error_subcode": 33, "fbtrace_id": "AxYz"})
        self.assertEqual(text, "Invalid parameter (OAuthException, Meta error 100, subcode 33, trace AxYz)")

    def test_error_data_sent_as_a_json_string_is_read(self):
        """Meta sends ``error_data`` JSON-encoded; the SDK decodes it."""
        text = self.translate({"message": "Invalid parameter", "code": 100,
                               "error_data": json.dumps({"blame_field_specs": [["start_time"]]})})
        self.assertEqual(text, "Invalid parameter. Field: start_time. (Meta error 100)")

    def test_a_plain_error_stays_short(self):
        self.assertEqual(self.translate({"message": "Invalid parameter", "code": 100}),
                         "Invalid parameter (Meta error 100)")

    def test_the_detail_is_scrubbed_too(self):
        text = self.translate({"message": "x", "code": 100, "error_user_msg": f"token {TOKEN} is bad"})
        self.assertNotIn(TOKEN, text)


class ReadCallsTests(TestCase):
    """The SDK calls behind MetaClient.fetch_lead and account_health (FR-7.6, FR-6.12)."""

    def test_get_lead_asks_for_the_routing_id_and_returns_plain_json(self):
        data = {"id": "900183_441", "adset_id": "6001_7721", "field_data": [{"name": "email", "values": ["a@b.c"]}]}
        with mock.patch.object(meta_client.Lead, "api_get", autospec=True) as api_get, \
                mock.patch.object(meta_client.Lead, "export_all_data", return_value=data):
            result = meta_client.MetaClient(TOKEN).get_lead("900183_441")
        self.assertEqual(result, data)
        fields = api_get.call_args.kwargs["fields"]
        self.assertIn("adset_id", fields)
        self.assertIn("field_data", fields)

    def test_account_status_is_an_int(self):
        with mock.patch.object(meta_client.AdAccount, "api_get", autospec=True), \
                mock.patch.object(meta_client.AdAccount, "get", return_value="2"):
            self.assertEqual(meta_client.MetaClient(TOKEN).account_status("act_1"), 2)

    def test_adset_lookup_sends_no_filtering_to_the_campaign_edge(self):
        """Graph documents ``filtering`` on the ad account's edges, not a campaign's (review, 2026-12-16)."""
        items = [{"id": "s1", "name": "LH-C-0002 · old"}, {"id": "s2", "name": "LH-C-0002 · A · 3f9a2c"}]
        with mock.patch.object(meta_client.MetaClient, "_list", return_value=items) as listed:
            found = meta_client.MetaClient(TOKEN).find_by_name("120201", "adsets", "LH-C-0002 · A · 3f9a2c")
        self.assertEqual(found, "s2")
        self.assertNotIn("filtering", listed.call_args.kwargs["params"])

    def test_campaign_lookup_filters_on_the_ad_account(self):
        with mock.patch.object(meta_client.MetaClient, "_list", return_value=[]) as listed:
            meta_client.MetaClient(TOKEN).find_by_name("act_1", "campaigns", "LH-C-0002 · A · 3f9a2c")
        self.assertEqual(listed.call_args.kwargs["params"]["filtering"][0]["value"], "LH-C-0002 · A · 3f9a2c")

    def page_call(self, answer):
        """Mock ``_call``: the Page token lookup, then ``answer`` for the edge."""
        return mock.patch.object(
            meta_client.MetaClient, "_call", side_effect=[{"access_token": "PAGE"}, answer]
        )

    def subscribe(self, current_apps, answer):
        """Run subscribe_page with Meta answering: Page token, our current fields, then the POST."""
        calls = [{"access_token": "PAGE"}, {"data": current_apps}, answer]
        with mock.patch.object(meta_client.MetaClient, "_call", side_effect=calls) as call:
            meta_client.MetaClient(TOKEN).subscribe_page("p1")
        return call

    @override_settings(META_APP_ID="42", META_APP_SECRET="app-secret-xyz")
    def test_subscribe_page_posts_leadgen_with_the_page_token(self):
        """§4.3: Meta sends leadgen webhooks only for Pages subscribed to the app."""
        call = self.subscribe([], {"success": True})
        self.assertEqual(call.call_count, 3)  # the Page token is fetched once
        args, kwargs = call.call_args
        self.assertEqual(args, ("POST", "p1", "subscribed_apps"))
        self.assertEqual(kwargs["params"]["subscribed_fields"], "leadgen")
        self.assertEqual(kwargs["params"]["access_token"], "PAGE")
        self.assertIn("appsecret_proof", kwargs["params"])
        self.assertIn("PAGE", kwargs["secrets"])

    @override_settings(META_APP_ID="42", META_APP_SECRET="app-secret-xyz")
    def test_subscribe_page_keeps_the_apps_other_fields(self):
        """The POST sets the app's whole field list on the Page, so the fields it already has are sent again."""
        call = self.subscribe(
            [{"id": "42", "subscribed_fields": ["messages", "feed"]}, {"id": "7", "subscribed_fields": ["calls"]}],
            {"success": True},
        )
        self.assertEqual(call.call_args.kwargs["params"]["subscribed_fields"], "feed,leadgen,messages")

    @override_settings(META_APP_ID="42", META_APP_SECRET="app-secret-xyz")
    def test_subscribe_page_without_meta_confirming_is_an_error(self):
        with self.assertRaisesMessage(MetaError, "Meta didn't confirm"):
            self.subscribe([], {"success": False})

    @override_settings(META_APP_ID="42", META_APP_SECRET="app-secret-xyz")
    def test_page_subscribed_true_for_our_app_with_leadgen(self):
        with self.page_call({"data": [{"id": "42", "subscribed_fields": ["leadgen", "feed"]}]}):
            self.assertTrue(meta_client.MetaClient(TOKEN).page_subscribed("p1"))

    @override_settings(META_APP_ID="42", META_APP_SECRET="app-secret-xyz")
    def test_page_subscribed_false_without_leadgen(self):
        with self.page_call({"data": [{"id": "42", "subscribed_fields": ["feed"]}]}):
            self.assertFalse(meta_client.MetaClient(TOKEN).page_subscribed("p1"))

    @override_settings(META_APP_ID="42", META_APP_SECRET="app-secret-xyz")
    def test_page_subscribed_false_for_another_app(self):
        with self.page_call({"data": [{"id": "7", "subscribed_fields": ["leadgen"]}]}):
            self.assertFalse(meta_client.MetaClient(TOKEN).page_subscribed("p1"))

    @override_settings(META_APP_SECRET="app-secret-xyz")
    def test_lead_forms_still_read_with_the_page_token(self):
        forms = {"data": [{"id": "f1", "name": "A", "status": "ACTIVE"}, {"id": "f2", "status": "ARCHIVED"}]}
        with self.page_call(forms) as call:
            found = meta_client.MetaClient(TOKEN).list_lead_forms("p1")
        self.assertEqual([f.id for f in found], ["f1"])
        args, kwargs = call.call_args
        self.assertEqual(args, ("GET", "p1", "leadgen_forms"))
        self.assertEqual(kwargs["params"]["access_token"], "PAGE")

    def test_lead_errors_are_scrubbed(self):
        body = json.dumps({"error": {"message": f"bad {TOKEN}", "code": 100}})
        error = FacebookRequestError("boom", {"method": "GET", "path": "/x"}, 400, {}, body)
        with mock.patch.object(meta_client.Lead, "api_get", side_effect=error):
            with self.assertRaises(MetaError) as caught:
                meta_client.MetaClient(TOKEN).get_lead("1")
        self.assertNotIn(TOKEN, str(caught.exception))
