import json

import pytest

from scripts.audit_python_lock import audit_status


def _package(name="pillow", version="13.0.0", *advisories):
    return {
        "name": name,
        "version": version,
        "vulns": [{"id": advisory, "fix_versions": []} for advisory in advisories],
    }


@pytest.mark.parametrize("advisory", ["CVE-2026-137940", "GHSA-rr9w-vmjp-9cg9"])
def test_pillow_advisory_is_visible_as_a_warning(advisory, capsys):
    report = {"dependencies": [_package("Pillow", "13.0.0", advisory), _package("rdkit")]}
    assert audit_status(1, json.dumps(report)) == 0
    assert "::warning title=Pillow 13.0.0::CVE-2026-137940" in capsys.readouterr().out


@pytest.mark.parametrize(
    "packages",
    [
        [_package("pillow", "13.0.0", "CVE-2026-137940", "CVE-OTHER")],
        [_package("pillow", "13.0.0", "CVE-2026-137940"), _package("other", "1", "CVE-OTHER")],
        [_package("pillow", "13.0.1", "CVE-2026-137940")],
        [_package("other", "13.0.0", "CVE-2026-137940")],
    ],
)
def test_other_findings_still_block(packages, capsys):
    assert audit_status(1, json.dumps({"dependencies": packages})) == 1
    assert "CVE-" in capsys.readouterr().err


def test_clean_audit_is_quiet_and_tool_errors_fail_closed(capsys):
    clean = json.dumps({"dependencies": [_package()]})
    assert audit_status(0, clean) == 0
    assert not capsys.readouterr().out
    assert audit_status(1, clean) != 0
    assert audit_status(1, "") != 0
    assert audit_status(1, '{"dependencies": []}') != 0
    warning = _package("pillow", "13.0.0", "CVE-2026-137940")
    assert audit_status(2, json.dumps({"dependencies": [warning]})) != 0
    assert audit_status(1, json.dumps({"dependencies": [warning, {}]})) != 0
