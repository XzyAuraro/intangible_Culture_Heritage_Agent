import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_frontend_is_split_and_csp_safe():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert "<style>" not in html
    assert "<script>" not in html
    assert "/web/styles.css" in html
    assert "/web/app.js" in html
    assert not re.search(r"\son[a-z]+=", html, flags=re.IGNORECASE)


def test_frontend_local_references_exist():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    references = re.findall(r"(?:src|href)=\"(/[^\"?#]+)", html)
    for reference in references:
        assert (ROOT / reference.lstrip("/")).is_file(), reference


def test_service_worker_precaches_split_frontend():
    source = (ROOT / "sw.js").read_text(encoding="utf-8")
    assert "./web/styles.css" in source
    assert "./web/app.js" in source
    assert 'event.request.headers.has("range")' in source
    assert 'event.request.destination === "audio"' in source


def test_javascript_has_no_dynamic_inner_html():
    source = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "innerHTML" not in source
    assert "replaceChildren" in source


def test_referenced_character_assets_exist():
    frontend = "\n".join(
        (ROOT / path).read_text(encoding="utf-8")
        for path in ("index.html", "web/app.js", "web/styles.css", "sw.js")
    )
    references = set(re.findall(r"assets/characters/[A-Za-z0-9_.-]+", frontend))
    for reference in references:
        assert (ROOT / reference).is_file(), reference
