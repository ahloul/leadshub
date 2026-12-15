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


@override_settings(META_APP_ID="1", META_APP_SECRET="app-secret-xyz", META_API_VERSION="v25.0")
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
        self.assertEqual(args[0], "https://graph.facebook.com/v25.0/oauth/access_token")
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

    def test_lead_errors_are_scrubbed(self):
        body = json.dumps({"error": {"message": f"bad {TOKEN}", "code": 100}})
        error = FacebookRequestError("boom", {"method": "GET", "path": "/x"}, 400, {}, body)
        with mock.patch.object(meta_client.Lead, "api_get", side_effect=error):
            with self.assertRaises(MetaError) as caught:
                meta_client.MetaClient(TOKEN).get_lead("1")
        self.assertNotIn(TOKEN, str(caught.exception))
