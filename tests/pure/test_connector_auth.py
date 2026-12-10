"""Pure tests for XiaomiCloud email-2FA trust and passToken session refresh."""
from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

import pytest
import requests

from cloud.connector import XiaomiCloud


def test_finish_email_2fa_sends_trust_true() -> None:
    """verifyEmail must pass trust=true so Xiaomi issues a renewable session."""
    cloud = XiaomiCloud("user@example.com", "secret", device_id="dev123")
    cloud._2fa_ctx = "ctx-1"

    verify_resp = MagicMock(
        status_code=200,
        text='{"location": "https://account.xiaomi.com/identity/result/check?x=1"}',
    )
    verify_resp.json.return_value = {
        "location": "https://account.xiaomi.com/identity/result/check?x=1"
    }
    check_resp = MagicMock(
        status_code=302,
        headers={"Location": "https://account.xiaomi.com/pass/serviceLoginAuth2/end?x=1"},
        text="",
    )
    end_resp = MagicMock(
        status_code=302,
        headers={
            "extension-pragma": '{"ssecurity": "ssec-1"}',
            "Location": "https://sts.api.io.mi.com/sts?x=1",
        },
        text="",
    )
    sts_resp = MagicMock(status_code=200, text="ok")

    def fake_get(url, **kwargs):
        if "identity/result/check" in url:
            return check_resp
        if "serviceLoginAuth2/end" in url:
            return end_resp
        cloud._s.cookies.set("serviceToken", "svc-1", domain=".sts.api.io.mi.com")
        cloud._s.cookies.set("userId", "uid-1", domain=".xiaomi.com")
        cloud._s.cookies.set("passToken", "pass-1", domain=".xiaomi.com")
        return sts_resp

    with (
        patch.object(cloud._s, "post", return_value=verify_resp) as mock_post,
        patch.object(cloud._s, "get", side_effect=fake_get),
    ):
        ok = cloud._finish_email_2fa("123456")

    assert ok is True
    assert cloud.pass_token == "pass-1"
    assert cloud.service_token == "svc-1"
    assert mock_post.call_args.kwargs["data"]["trust"] == "true"


def test_refresh_sets_auth_cookies_and_reuses_restored_device_id() -> None:
    """refresh() must send sdkVersion and the restored deviceId alongside passToken."""
    cloud = XiaomiCloud("user@example.com")
    cloud.restore_session("uid-1", "old-ssec", "old-svc", "pass-1", device_id="dev123")

    login_resp = MagicMock(
        text='&&&START&&&{"ssecurity":"new-ssec","location":"https://sts.api.io.mi.com/sts?ok=1","passToken":"pass-2"}'
    )
    sts_resp = MagicMock()
    sts_resp.cookies = {"serviceToken": "new-svc"}

    with patch.object(cloud._s, "get", side_effect=[login_resp, sts_resp]):
        ok = cloud.refresh()

    assert ok is True
    assert cloud.device_id == "dev123"
    assert cloud.ssecurity == "new-ssec"
    assert cloud.service_token == "new-svc"
    assert cloud.pass_token == "pass-2"
    assert cloud._s.cookies.get("deviceId", domain="xiaomi.com") == "dev123"
    assert cloud._s.cookies.get("sdkVersion", domain="xiaomi.com") == "accountsdk-18.8.15"
    assert cloud._s.cookies.get("passToken", domain="xiaomi.com") == "pass-1"


def test_refresh_logs_warning_when_pass_token_missing(caplog) -> None:
    cloud = XiaomiCloud("user@example.com")
    cloud.restore_session("uid-1", "old-ssec", "old-svc", "")

    with caplog.at_level(logging.WARNING):
        ok = cloud.refresh()

    assert ok is False
    assert "missing pass_token" in caplog.text


def test_refresh_logs_warning_when_xiaomi_rejects_refresh(caplog) -> None:
    cloud = XiaomiCloud("user@example.com")
    cloud.restore_session("uid-1", "old-ssec", "old-svc", "pass-1", device_id="dev123")

    login_resp = MagicMock(
        text='&&&START&&&{"code":0,"notificationUrl":"https://account.xiaomi.com/identity/authStart"}'
    )
    with (
        caplog.at_level(logging.WARNING),
        patch.object(cloud._s, "get", return_value=login_resp),
    ):
        ok = cloud.refresh()

    assert ok is False
    assert "has_notification=True" in caplog.text


def test_refresh_reraises_network_errors(caplog) -> None:
    cloud = XiaomiCloud("user@example.com")
    cloud.restore_session("uid-1", "old-ssec", "old-svc", "pass-1", device_id="dev123")

    with (
        caplog.at_level(logging.WARNING),
        patch.object(
            cloud._s,
            "get",
            side_effect=requests.exceptions.ConnectionError("NameResolutionError"),
        ),
        pytest.raises(requests.exceptions.ConnectionError),
    ):
        cloud.refresh()

    assert "network error" in caplog.text


def test_refresh_reraises_http_5xx() -> None:
    cloud = XiaomiCloud("user@example.com")
    cloud.restore_session("uid-1", "old-ssec", "old-svc", "pass-1", device_id="dev123")

    resp = MagicMock(status_code=502)
    resp.raise_for_status.side_effect = requests.exceptions.HTTPError("502 Bad Gateway")
    with (
        patch.object(cloud._s, "get", return_value=resp),
        pytest.raises(requests.exceptions.HTTPError),
    ):
        cloud.refresh()
