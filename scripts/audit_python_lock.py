"""Audit the frozen runtime dependencies locally and in GitHub Actions."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

# https://github.com/advisories/GHSA-rr9w-vmjp-9cg9
# A change to either the pinned Pillow version or the advisory needs review.
PILLOW_IDS = {"CVE-2026-137940", "GHSA-rr9w-vmjp-9cg9"}


def audit_status(returncode: int, output: str) -> int:
    """Only downgrade a findings exit backed by the specific Pillow report."""
    if returncode not in (0, 1):
        return returncode
    try:
        dependencies = json.loads(output)["dependencies"]
        if not isinstance(dependencies, list) or not dependencies:
            raise ValueError("empty dependency list")
        warned = blocked = False
        for package in dependencies:
            name, version = package["name"], package["version"]
            findings = package["vulns"]
            if not isinstance(findings, list):
                raise ValueError("missing vulnerability list")
            for finding in findings:
                advisory = finding["id"]
                if name.lower() == "pillow" and version == "13.0.0" and advisory in PILLOW_IDS:
                    print("::warning title=Pillow 13.0.0::CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9)")
                    warned = True
                else:
                    fixes = ", ".join(finding["fix_versions"]) or "none listed"
                    print(f"{name} {version} {advisory} (fix versions: {fixes})", file=sys.stderr)
                    blocked = True
    except (ValueError, KeyError, TypeError):
        print("Invalid or incomplete pip-audit report", file=sys.stderr)
        return 1
    # An unexplained nonzero exit is an audit failure even without findings.
    return int(blocked or (returncode != 0 and not warned))


def main() -> int:
    with TemporaryDirectory() as directory:
        requirements = str(Path(directory) / "runtime.txt")
        subprocess.run(
            [
                "uv",
                "export",
                "--frozen",
                "--no-dev",
                "--no-emit-project",
                "--no-hashes",
                "--format",
                "requirements-txt",
                "--output-file",
                requirements,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        result = subprocess.run(
            [
                "uvx",
                "--from",
                "pip-audit==2.10.1",
                "pip-audit",
                "--disable-pip",
                "--no-deps",
                "--format",
                "json",
                "--desc",
                "off",
                "-r",
                requirements,
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
    return audit_status(result.returncode, result.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
