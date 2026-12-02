from pathlib import Path
import json
import re

REPO_ROOT = Path(__file__).resolve().parents[2]
ARCH_DIR = REPO_ROOT / "docs" / "architecture"
HTML_FILE = ARCH_DIR / "la-casa-del-jean-v2-infra.html"
PNG_LIGHT = ARCH_DIR / "la-casa-del-jean-v2-infra.png"
PNG_DARK = ARCH_DIR / "la-casa-del-jean-v2-infra-dark.png"
README_FILE = ARCH_DIR / "README.md"
MANIFEST_FILE = ARCH_DIR / "src" / "icons" / "manifest.json"


def test_diagram_deliverables_exist_and_valid():
    assert HTML_FILE.is_file(), "Missing self-contained HTML diagram"
    assert PNG_LIGHT.is_file(), "Missing light theme PNG diagram"
    assert PNG_DARK.is_file(), "Missing dark theme PNG diagram"
    assert README_FILE.is_file(), "Missing docs/architecture/README.md"
    assert MANIFEST_FILE.is_file(), "Missing icon manifest.json"

    for png in (PNG_LIGHT, PNG_DARK):
        header = png.read_bytes()[:8]
        assert header == b"\x89PNG\r\n\x1a\n", f"{png.name} is not a valid PNG"


def test_diagram_html_self_contained_and_no_unresolved_tokens():
    html = HTML_FILE.read_text(encoding="utf-8")
    leftover = re.findall(r"%%[A-Za-z0-9_-]+%%", html)
    assert not leftover, f"Unresolved template tokens in HTML: {leftover}"
    assert "data:font/woff2;base64," in html
    assert "data:image/svg+xml;base64," in html


def test_diagram_reflects_real_dev_vs_prod_and_no_secrets():
    html = HTML_FILE.read_text(encoding="utf-8")
    # Key factual elements
    for expected in (
        "192.168.50.142",
        "4201",
        "127.0.0.1:8001",
        "app_edge",
        "db_internal",
        "v0.23.4",
        "long polling HTTPS",
        "CI pruebas (sin CD)",
        "deploy manual SSH",
        "PR futuro a main (revisor)",
        "no enruta DEV",
        "No desplegado",
    ):
        assert expected in html, f"Expected '{expected}' in diagram HTML"

    # Guard against accidental secrets or personal IDs
    for forbidden in ("TELEGRAM_BOT_TOKEN=", "OPENAI_API_KEY=", "sk-", "CHANGE_ME_"):
        assert forbidden not in html, f"Forbidden secret-like string '{forbidden}' found"

    manifest = json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
    assert len(manifest) >= 10
