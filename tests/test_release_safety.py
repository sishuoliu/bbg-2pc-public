from __future__ import annotations

import shutil

from scripts import verify_release_safety


def finding_codes(text: str) -> set[str]:
    return {finding.code for finding in verify_release_safety.scan_text(text, "sample.env")}


def test_release_safety_allows_documented_token_placeholders():
    text = "\n".join(
        [
            "BBG_API_TOKEN=replace-with-a-strong-random-token",
            "BBG_API_TOKEN=<same-token-as-server>",
            "BBG_API_TOKEN=secret-token",
        ]
    )

    assert finding_codes(text) == set()


def test_release_safety_flags_likely_real_bbg_token():
    text = "BBG_API_" + "TOKEN=abc123abc123abc123abc123abc123"

    assert "POSSIBLE_REAL_BBG_TOKEN" in finding_codes(text)


def test_release_safety_flags_json_style_bbg_token():
    text = '{"BBG_API_' + 'TOKEN": "abc123abc123abc123abc123abc123"}'

    assert "POSSIBLE_REAL_BBG_TOKEN" in finding_codes(text)


def test_release_safety_flags_private_key_and_home_paths():
    text = "\n".join(
        [
            "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
            "local path: C:\\Users\\" + r"realperson\.ssh\id_ed25519",
            "/" + "home/" + "realperson/.config/bbg-2pc/client.env",
        ]
    )

    codes = finding_codes(text)

    assert "PRIVATE_KEY_MATERIAL" in codes
    assert "PRIVATE_HOME_PATH" in codes


def test_release_safety_ignores_placeholder_home_paths():
    text = "\n".join(
        [
            "C:\\Users\\" + r"example\.ssh\id_ed25519",
            "/home/example/.config/bbg-2pc/client.env",
        ]
    )

    assert finding_codes(text) == set()


def test_available_history_scanners_reports_installed_tools(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}" if name == "gitleaks" else None)

    assert verify_release_safety.available_history_scanners() == ["gitleaks"]
