from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import src.main
from src.main import app

client = TestClient(app)


@pytest.fixture
def built_frontend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake React build, so the tests do not depend on running npm."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>react app</html>")
    (tmp_path / "assets" / "app.js").write_text("console.log('app')")
    (tmp_path.parent / "secret.txt").write_text("outside the build")
    monkeypatch.setattr(src.main, "FRONTEND_DIST", tmp_path)
    return tmp_path


def test_health_returns_ok() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_react_routes_get_index_html(built_frontend: Path) -> None:
    for path in ("/", "/ops", "/chat/some-long-token"):
        response = client.get(path)

        assert response.status_code == 200
        assert response.text == "<html>react app</html>"


def test_built_assets_are_served(built_frontend: Path) -> None:
    response = client.get("/assets/app.js")

    assert response.status_code == 200
    assert response.text == "console.log('app')"


def test_unknown_api_path_is_404_not_react(built_frontend: Path) -> None:
    response = client.get("/api/nothing-here")

    assert response.status_code == 404


def test_files_outside_the_build_are_not_served(built_frontend: Path) -> None:
    # Called directly: an HTTP client may tidy "../" away before the route ever sees it.
    response = src.main.react_app("../secret.txt")

    assert Path(response.path).name == "index.html"


def test_without_a_build_pages_are_404(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(src.main, "FRONTEND_DIST", tmp_path / "missing")

    assert client.get("/ops").status_code == 404
    assert client.get("/health").status_code == 200


def test_startup_names_every_missing_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(src.main, "load_dotenv", lambda path: None)  # the real .env must not fill them in
    for name in src.main.REQUIRED_SETTINGS:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL, KEY_ENCRYPTION_SECRET, TMS_BASE_URL, OPS_CONTACT, OPS_PASSWORD, SESSION_SECRET"):
        src.main.start_app()
