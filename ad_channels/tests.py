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
