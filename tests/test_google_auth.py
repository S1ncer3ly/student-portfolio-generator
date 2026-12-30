import json
import os
import pickle
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from core.utils.google_drive import (
    CLOUD_OAUTH_ERROR,
    get_drive_service,
    is_service_account_config,
    is_storage_quota_error,
    resolve_google_auth_config,
)


SERVICE_ACCOUNT = {
    "type": "service_account",
    "project_id": "templates-519316",
    "client_email": "portfolio@templates-519316.iam.gserviceaccount.com",
    "private_key": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n",
    "token_uri": "https://oauth2.googleapis.com/token",
}

OAUTH_CLIENT = {
    "installed": {
        "client_id": "abc.apps.googleusercontent.com",
        "client_secret": "secret",
        "redirect_uris": ["http://localhost"],
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
}


class ResolveGoogleAuthConfigTests(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self._tmpdir = tempfile.TemporaryDirectory()
        os.chdir(self._tmpdir.name)

    def tearDown(self):
        os.chdir(self._cwd)
        self._tmpdir.cleanup()

    def test_prefers_streamlit_secrets_over_credentials_file(self):
        Path("credentials.json").write_text(json.dumps(OAUTH_CLIENT), encoding="utf-8")
        secrets = {"google_auth": SERVICE_ACCOUNT}

        with patch("core.utils.google_drive.st") as streamlit:
            streamlit.secrets = secrets
            resolved = resolve_google_auth_config()

        self.assertEqual(resolved["client_email"], SERVICE_ACCOUNT["client_email"])
        self.assertEqual(resolved["type"], "service_account")

    def test_falls_back_to_local_credentials_json(self):
        Path("credentials.json").write_text(json.dumps(SERVICE_ACCOUNT), encoding="utf-8")

        with patch("core.utils.google_drive.st") as streamlit:
            streamlit.secrets = {}
            resolved = resolve_google_auth_config()

        self.assertEqual(resolved["type"], "service_account")
        self.assertTrue(is_service_account_config(resolved))

    def test_detects_service_account_from_type_or_client_email(self):
        self.assertTrue(is_service_account_config({"type": "service_account"}))
        self.assertTrue(
            is_service_account_config(
                {"client_email": "a@b.iam.gserviceaccount.com", "private_key": "key"}
            )
        )
        self.assertFalse(is_service_account_config(OAUTH_CLIENT))

    def test_service_account_never_reads_stale_oauth_token(self):
        Path("credentials.json").write_text(json.dumps(SERVICE_ACCOUNT), encoding="utf-8")
        Path("token.pickle").write_bytes(pickle.dumps({"stale": True}))

        fake_creds = object()
        fake_service = object()
        with patch("core.utils.google_drive.st") as streamlit, patch(
            "core.utils.google_drive.service_account.Credentials.from_service_account_info",
            return_value=fake_creds,
        ) as from_info, patch(
            "core.utils.google_drive.build", return_value=fake_service
        ) as build, patch(
            "core.utils.google_drive.pickle.load",
            side_effect=AssertionError("token.pickle must not be read for service accounts"),
        ):
            streamlit.secrets = {}
            service = get_drive_service()

        self.assertIs(service, fake_service)
        from_info.assert_called_once()
        build.assert_called_once_with("drive", "v3", credentials=fake_creds)

    def test_oauth_config_can_reuse_token_pickle(self):
        Path("credentials.json").write_text(json.dumps(OAUTH_CLIENT), encoding="utf-8")
        token_creds = MagicMock()
        token_creds.valid = True
        Path("token.pickle").write_bytes(b"unused")

        with patch("core.utils.google_drive.st") as streamlit, patch(
            "core.utils.google_drive.pickle.load", return_value=token_creds
        ) as load_token, patch(
            "core.utils.google_drive.build", return_value="drive-service"
        ) as build, patch(
            "core.utils.google_drive.InstalledAppFlow.from_client_config"
        ) as oauth_flow:
            streamlit.secrets = {}
            service = get_drive_service()

        self.assertEqual(service, "drive-service")
        load_token.assert_called_once()
        oauth_flow.assert_not_called()
        build.assert_called_once_with("drive", "v3", credentials=token_creds)

    def test_cloud_oauth_login_raises_clear_error(self):
        Path("credentials.json").write_text(json.dumps(OAUTH_CLIENT), encoding="utf-8")

        with patch("core.utils.google_drive.st") as streamlit, patch(
            "core.utils.google_drive.running_on_streamlit_cloud", return_value=True
        ), patch(
            "core.utils.google_drive.InstalledAppFlow.from_client_config"
        ) as oauth_flow:
            streamlit.secrets = {}
            with self.assertRaises(RuntimeError) as raised:
                get_drive_service()

        self.assertEqual(str(raised.exception), CLOUD_OAUTH_ERROR)
        oauth_flow.assert_not_called()

    def test_storage_quota_errors_are_detected(self):
        self.assertTrue(is_storage_quota_error("storageQuotaExceeded: The user's Drive storage quota has been exceeded."))
        self.assertFalse(is_storage_quota_error("file not found"))


if __name__ == "__main__":
    unittest.main()
