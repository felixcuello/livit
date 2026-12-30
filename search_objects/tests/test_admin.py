import re

import pytest

from app.extensions import db
from app.models import ApiKey, ObjectReplacement, Store, User
from app.services.auth import MAX_FAILED_LOGINS, save_livit_admin
from app.services.stores import StoreDataError, parse_origins
from tests.conftest import ADMIN, csrf_from

STORE_FORM = {
    "name": "Casa Nueva", "slug": "casa-nueva", "allowed_origins": "https://casa.test/\n",
    "requests_per_minute": 5, "requests_per_month": 50, "replacements_per_month": 7,
}


@pytest.mark.parametrize("path", ["/admin/", "/admin/stores/new", "/panel/", "/analytics", "/analytics/data"])
def test_pages_need_a_login(client, path):
    response = client.get(path)
    assert (response.status_code, response.location) == (302, "/login")


def test_closed_without_secret_key(app, client, monkeypatch):
    monkeypatch.setitem(app.config, "SECRET_KEY", None)
    assert client.get("/login").status_code == 503
    assert client.get("/analytics").status_code == 503


def test_analytics_opens_for_an_admin(admin_client):
    assert admin_client.get("/analytics").status_code == 200


@pytest.mark.parametrize("path", ["/login", "/admin/", "/analytics"])
def test_livit_pages_offer_the_theme(client, admin_client, path):
    page = (client if path == "/login" else admin_client).get(path).text
    assert "js/theme.js" in page.split("</head>")[0]
    assert "data-theme-select" in page
    assert admin_client.get("/analytics/data").json["totals"]["photos"] == 0


def test_posts_need_the_form_token(admin_client):
    assert admin_client.post("/admin/stores/new", data=STORE_FORM).status_code == 400
    assert db.session.query(Store).count() == 0


def test_login_locks_after_many_failures(client):
    save_livit_admin(*ADMIN)
    token = csrf_from(client.get("/login"))
    form = {"csrf": token, "email": ADMIN[0], "password": "incorrecta"}
    for _ in range(MAX_FAILED_LOGINS):
        assert client.post("/login", data=form).status_code == 401
    assert client.post("/login", data={**form, "password": ADMIN[1]}).status_code == 401
    assert db.session.query(User).one().locked_until is not None


def test_changing_the_password_closes_sessions(admin_client):
    save_livit_admin(ADMIN[0], "otra-clave-de-prueba")
    assert admin_client.get("/admin/").status_code == 302


def test_store_and_key_life_cycle(admin_client):
    token = {"csrf": admin_client.csrf}
    page = admin_client.post("/admin/stores/new", data={**STORE_FORM, **token}, follow_redirects=True)
    assert page.status_code == 200
    store = db.session.query(Store).one()
    assert (store.allowed_origins, store.replacements_per_month) == (["https://casa.test"], 7)
    base = f"/admin/stores/{store.uuid}"

    page = admin_client.post(f"{base}/keys", data={**token, "kind": "secret", "slot": "primary"})
    key = re.search(r"lvt_sec_[\w-]{40,}", page.text).group()
    assert key not in admin_client.get(base).text
    api_key = db.session.query(ApiKey).one()
    assert key not in (api_key.key_hash, api_key.hint)
    assert api_key.issued_by == ADMIN[0]

    headers = {"Authorization": f"Bearer {key}"}
    assert admin_client.get("/v1/products?label=x", headers=headers).status_code == 200
    assert "<strong>1</strong> de 50" in admin_client.get("/admin/").text

    admin_client.post(f"{base}/status", data={**token, "status": "suspended"})
    assert admin_client.get("/v1/products?label=x", headers=headers).status_code == 403
    admin_client.post(f"{base}/status", data={**token, "status": "active"})
    admin_client.post(f"{base}/keys/revoke", data={**token, "kind": "secret", "slot": "primary"})
    assert admin_client.get("/v1/products?label=x", headers=headers).status_code == 401

    page = admin_client.post(base, data={**STORE_FORM, **token, "requests_per_month": "-1"})
    assert page.status_code == 400
    page = admin_client.post("/admin/stores/new", data={**STORE_FORM, **token})
    assert (page.status_code, db.session.query(Store).count()) == (400, 1)


def test_cost_estimate(admin_client, make_store):
    store = make_store("uno")
    row = {"store_id": store.id, "label": "espejo", "product_name": "Espejo"}
    db.session.add(
        ObjectReplacement(
            **row, image_model="gpt-image-2.5-sunburst",
            text_input_tokens=1_000_000, image_input_tokens=1_000_000, output_tokens=100_000,
        )
    )
    db.session.commit()
    assert "USD 16,00" in admin_client.get("/admin/").text
    db.session.add(ObjectReplacement(**row, image_model="unknown", output_tokens=1))
    db.session.commit()
    assert "Sin datos" in admin_client.get("/admin/").text


@pytest.mark.parametrize("text", ["http://casa.test", "casa.test", "https://casa.test/x", "https://a:b", "*"])
def test_invalid_origins(text):
    with pytest.raises(StoreDataError):
        parse_origins(text)


def test_origins_match_what_browsers_send():
    text = "https://WWW.Casa.test:443/ http://localhost:5555 https://www.casa.test"
    assert parse_origins(text) == ["https://www.casa.test", "http://localhost:5555"]
