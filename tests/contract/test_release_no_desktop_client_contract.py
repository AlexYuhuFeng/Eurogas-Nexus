"""Contract tests: the release publishes no desktop client.

The Tauri desktop client was retired on 2026-12-09 (06a0f5a8). The release workflow builds
the web client, the server package, the small-desk bundle and SBOMs; it must not build a
desktop client or try to publish desktop installers, which no step produces any more (an
unmatched ``release-assets/*.exe`` glob makes ``gh release create`` fail).
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RELEASE_WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"


def test_release_builds_and_publishes_no_desktop_client() -> None:
    workflow_text = RELEASE_WORKFLOW.read_text(encoding="utf-8-sig")
    for retired in [
        "Build desktop client",
        "build_desktop:",
        "tauri",
        "release-assets/*.exe",
        "release-assets/*.deb",
        "release-assets/*.msi",
    ]:
        assert retired not in workflow_text, f"release.yml still mentions {retired!r}"


def test_release_publishes_the_assets_it_builds() -> None:
    workflow_text = RELEASE_WORKFLOW.read_text(encoding="utf-8-sig")
    for produced in ["release-assets/*.zip", "release-assets/*.tar.gz", "SHA256SUMS"]:
        assert produced in workflow_text
