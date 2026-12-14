"""Workstation-layout, personal-path and secret scanners: OpenClaw machine paths,
token and phone-number detection, placeholders and scan-time bounds."""
from __future__ import annotations

import time

import pytest

from repo_hygiene_testlib import load_repo_hygiene


def test_scan_openclaw_workstation_layout_blocks_machine_path(tmp_path):
    """Reports a machine-specific OpenClaw workspace path in a markdown file."""
    repo_hygiene = load_repo_hygiene()
    docs = tmp_path / "docs"
    docs.mkdir()
    md = docs / "setup.md"
    md.write_text(
        'Clone at ${HOME}/Documents/Terminal xCode/claude/OpenClaw/orama-system\n',
        encoding="utf-8",
    )

    errors = repo_hygiene.scan_openclaw_workstation_layout(tmp_path, ["docs/setup.md"])

    assert len(errors) == 1
    assert "machine-specific OpenClaw path" in errors[0]
    assert "docs/setup.md" in errors[0]


def test_scan_tracked_secrets_blocks_google_and_telegram_tokens(tmp_path):
    """Reports a Google API key and a Telegram token but accepts env placeholders."""
    repo_hygiene = load_repo_hygiene()
    cfg = tmp_path / "config"
    cfg.mkdir()
    bad = cfg / "bad.json"
    bad.write_text(
        "\n".join(
            [
                '{"apiKey": "AIzaSy0123456789012345678901234567890"}',
                '{"botToken": "1234567890:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef"}',
            ]
        ),
        encoding="utf-8",
    )
    good = cfg / "good.json"
    good.write_text(
        '{"apiKey": "${env:OPENCLAW_GEMINI_APIKEY}", "botToken": "${env:OPENCLAW_TELEGRAM_BOT_TOKEN}"}',
        encoding="utf-8",
    )

    errors = repo_hygiene.scan_tracked_secrets(
        tmp_path,
        ["config/bad.json", "config/good.json"],
    )

    assert len(errors) == 1
    assert "config/bad.json" in errors[0]
    assert "google_api_key" in errors[0]


@pytest.mark.unit


def test_scan_personal_paths_blocks_user_home(tmp_path):
    """Reports a personal absolute home path in a markdown file."""
    repo_hygiene = load_repo_hygiene()
    docs = tmp_path / "docs"
    docs.mkdir()
    md = docs / "README.md"
    md.write_text(
        "Config path: /Users/janedoe/projects/orama-system/README.md\n",
        encoding="utf-8",
    )

    errors = repo_hygiene.scan_personal_paths(tmp_path, ["docs/README.md"])

    assert len(errors) == 1
    assert "personal absolute path" in errors[0]
    assert ":1" in errors[0]
    assert "/Users/janedoe/" not in errors[0]


def test_placeholder_does_not_hide_another_value_on_the_line(tmp_path):
    """An env placeholder on a line does not hide a phone number that follows it."""
    hygiene = load_repo_hygiene()
    placeholder = '{"apiKey":"${env:PROVIDER_KEY}"}'
    path = tmp_path / "settings.json"
    path.write_text(placeholder, encoding="utf-8")
    assert hygiene.scan_tracked_secrets(tmp_path, [path.name]) == []
    phone = "44" + "7700" + "900123"
    path.write_text(placeholder[:-1] + ',"allowFrom":["+' + phone + '"]}', encoding="utf-8")
    errors = hygiene.scan_tracked_secrets(tmp_path, [path.name])
    assert len(errors) == 1 and "phone_number" in errors[0]


def test_scan_tracked_secrets_blocks_real_looking_phone_numbers(tmp_path):
    """Numbers are assembled here so that this file never holds a literal one."""
    repo_hygiene = load_repo_hygiene()
    digits = "44" + "7700" + "900123"
    blocked = {
        "channel.json": '{"allowFrom": ["whatsapp:+' + digits + '"]}',
        "bare_channel.md": "owner is tel:" + digits,
        "plus.md": "Your number (+" + digits + ") is the owner.",
        "spaced.md": "Call +" + " ".join(["44", "770", "090", "0123"]) + " today.",
        "grouped.md": "Call +" + " ".join(["44", "7700", "900123"]) + " today.",
        "pairs.md": "tel +" + " ".join(["33", "1", "99", "00", "12", "34"]),
        "trunk.md": "+" + "44 (0)" + " ".join(["7700", "900123"]),
        "channel_spaced.md": "whatsapp:+" + "-".join(["44", "7700", "900123"]),
        "joined.md": "Call +" + "447700" + " " + "900123",
        "channel_joined.md": "whatsapp:+" + "447700" + " " + "900123",
        "paren.md": "Call +" + "44(7700)" + " " + "900123",
        "channel_paren.md": "whatsapp:+" + "44(7700)" + " " + "900123",
        # A number stays a number when more digits follow it on the line.
        "listed.md": "tel:" + digits + " " + digits,
        "trailing.md": "+" + digits + " 2026",
        "double.md": "Call +" + "44" + "  (7700)  " + "900123",
        # A year or a short suffix written after a grouped number does not hide it.
        "then_year.md": "+" + " ".join(["44", "7700", "900123", "2026"]),
        "channel_then_year.md": "whatsapp:+" + " ".join(["44", "7700", "900123", "2026"]),
        "then_suffix.md": "+" + " ".join(["44", "7700", "900123", "12", "345"]),
        # A date-shaped prefix must not exempt a longer digit run.
        "date_prefix.md": "tel:+" + "2011-12-31" + "1234",
        # The fictional range excuses only itself, never a number written after it.
        "fiction_then_number.md": "whatsapp:+" + "1202" + "555" + "0143" + " " + digits,
        "fiction_then_split_number.md": "whatsapp:+" + "1202" + "555" + "0143" + " " + " ".join(["44", "770", "090", "012", "3"]),
    }
    allowed = {
        "fiction_split.md": "+" + " ".join(["1", "202", "555", "01", "43"]),
        "fiction_year.md": "+" + "1202" + "555" + "0143" + " 2026",
        "env.json": '{"allowFrom": ["${env:OPENCLAW_OWNER_ID}"]}',
        "placeholder.md": "whatsapp:<YOUR_NUMBER_E164>",
        "fiction.md": "whatsapp:+" + "1202" + "555" + "0143",
        "math.py": "total = base+" + "1700000000" + "\nwhen = (a)+" + "1700000000",
        "telegram.md": "telegram:123456789",
        "fiction_spaced.md": "+" + " ".join(["1", "(202)", "555-0143"]),
        "dated.diff": "+" + "2026-11-28 notes",
        "stamped.diff": "+" + "2026-11-28 10:00 started",
        "sizes.md": "up +100 200 more, then +1 000 000 rows",
        "overlong.md": "+" + " ".join(["12", "3456", "7890", "1234", "5678"]),
    }
    for name, text in {**blocked, **allowed}.items():
        (tmp_path / name).write_text(text + "\n", encoding="utf-8")

    errors = repo_hygiene.scan_tracked_secrets(tmp_path, sorted([*blocked, *allowed]))

    assert sorted(error.split(": ")[1].split(":")[0] for error in errors) == sorted(blocked)
    assert all("phone_number" in error and digits not in error for error in errors)


def test_scanning_a_long_run_of_short_groups_takes_linear_time(tmp_path):
    """Scanning a very long run of short digit groups finishes in under two seconds."""
    repo_hygiene = load_repo_hygiene()
    (tmp_path / "long.md").write_text("+" + "12" + " 3" * 60000 + "\n", encoding="utf-8")
    started = time.monotonic()
    repo_hygiene.scan_tracked_secrets(tmp_path, ["long.md"])
    assert time.monotonic() - started < 2.0
