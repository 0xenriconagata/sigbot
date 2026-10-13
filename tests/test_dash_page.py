import importlib.util
import re
import time
from pathlib import Path

from sigbot.config import load_settings
from sigbot.dash import server, views
from sigbot.store import Store, connect_read_only

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "sigbot" / "dash" / "static"
NAMES = ("index.html", "app.js", "app.css")


def text(name):
    return (STATIC / name).read_text(encoding="utf-8")


def test_the_server_serves_the_packaged_page():
    assert server.STATIC == STATIC and {n for n, _ in server.FILES.values()} == set(NAMES)
    for name in NAMES:
        assert (STATIC / name).is_file(), name
    html = text("index.html")
    assert '<script src="/static/app.js" defer></script>' in html and 'href="/static/app.css"' in html
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '[tool.setuptools.package-data]\nsigbot = ["dash/static/*"]' in pyproject


def test_the_page_loads_nothing_from_other_sites():
    for name in NAMES:
        assert not re.search(r"(https?:)?//[a-z0-9-]+(\.[a-z0-9-]+)+", text(name), re.I), name
        assert "@import" not in text(name), name


def test_the_page_has_nothing_its_content_security_policy_would_block():
    html, js = text("index.html"), text("app.js")
    assert "<script>" not in html and "<style" not in html and "style=" not in html
    assert not re.search(r"\son[a-z]+\s*=", html)  # no inline event handlers
    assert 'style="' not in js and "style='" not in js and not re.search(r"\son[a-z]+=", js)
    assert "eval(" not in js and "new Function" not in js


def load_demo():
    spec = importlib.util.spec_from_file_location("dash_demo", ROOT / "tests" / "dash_demo.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    return demo


def test_the_demo_database_builds_and_every_view_answers(tmp_path):
    now = time.time()
    load_demo().build(tmp_path, now)
    cfg = load_settings({"SIG_API_KEY": "demo", "TOURNAMENT_SLUG": "demo", "STAGE": "live10"})
    store = Store.read_only(tmp_path / "sigbot.db")
    for mode in ("paper", "live"):
        o = views.overview(store, cfg, mode, now)
        assert not [k for k, v in o.items() if isinstance(v, dict) and "error" in v], (mode, o)
        assert o["positions"] and o["recent"] and len(o["equity"]) > 100
        r = views.results_view(store, cfg, mode, now)
        assert r["days"] and r["round_trips"]["count"] and r["baskets"]
        assert views.trades_view(store, cfg, mode, now)["total"] > 5
    assert views.status(store, cfg, now)["state"] == "running"
    assert views.feed_status(connect_read_only(tmp_path / "feed.db"), now)["state"] == "recording"
