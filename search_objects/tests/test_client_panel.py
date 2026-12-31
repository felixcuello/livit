import re

import pytest

from app.extensions import db
from app.models import Store, User
from app.services.auth import UserDataError, save_livit_admin
from app.services.usage import count_request
from tests.conftest import ADMIN, csrf_from

PASSWORD = "una-clave-del-cliente"


def works(client, key):
    headers = {"Authorization": f"Bearer {key}"}
    return client.get("/v1/products?label=x", headers=headers).status_code == 200


def issue(browser, kind, slot):
    page = browser.post("/panel/keys", data={"csrf": browser.csrf, "kind": kind, "slot": slot})
    assert page.status_code == 200
    return re.search(r"lvt_(?:pub|sec)_[\w-]{40,}", page.text).group()


def test_client_rotates_keys_without_an_outage(client, client_of, make_store):
    store = make_store("uno")
    browser = client_of(store)
    old_primary = store.secret_key
    secondary = issue(browser, "secret", "secondary")
    assert works(client, old_primary) and works(client, secondary)

    new_primary = issue(browser, "secret", "primary")
    assert not works(client, old_primary)
    assert works(client, secondary) and works(client, new_primary)

    form = {"csrf": browser.csrf, "kind": "secret", "slot": "secondary"}
    assert browser.post("/panel/keys/revoke", data=form).status_code == 302
    assert not works(client, secondary)
    assert works(client, new_primary)


def test_client_only_touches_its_own_store(client, client_of, make_store):
    one, two = make_store("uno"), make_store("dos")
    browser = client_of(one)
    form = {"kind": "secret", "slot": "primary", "store_id": two.id, "uuid": two.uuid}
    browser.post("/panel/keys", data={"csrf": browser.csrf, **form})
    assert not works(client, one.secret_key)
    assert works(client, two.secret_key)


def test_client_sees_usage_and_limits_but_not_the_cost(client_of, make_store):
    store = make_store("uno", requests_per_month=77)
    count_request(store)
    page = client_of(store).get("/panel/").text
    assert "<strong>1</strong> de 77" in page
    assert "USD" not in page and "Costo" not in page
    assert "requests_per_month" not in page


def test_client_cannot_use_the_livit_admin(client_of, make_store):
    store = make_store("uno", requests_per_month=77)
    browser = client_of(store)
    for path in ("/admin/", f"/admin/stores/{store.uuid}", "/analytics", "/analytics/data"):
        response = browser.get(path)
        assert (response.status_code, response.location) == (302, "/panel/")
    user = db.session.query(User).one()
    base = f"/admin/stores/{store.uuid}"
    for path in (
        "/admin/stores/new", base, f"{base}/status", f"{base}/keys", f"{base}/keys/revoke",
        f"{base}/users", f"{base}/users/{user.uuid}/link", f"{base}/users/{user.uuid}/delete",
    ):
        form = {"csrf": browser.csrf, "name": "x", "requests_per_month": 999, "status": "active"}
        assert browser.post(path, data=form).status_code == 403
    assert db.session.query(Store).one().requests_per_month == 77


def test_bad_key_requests(client_of, make_store):
    browser = client_of(make_store("uno"))
    assert browser.post("/panel/keys", data={"kind": "secret", "slot": "primary"}).status_code == 400
    form = {"csrf": browser.csrf, "kind": "secret", "slot": "third"}
    assert browser.post("/panel/keys", data=form).status_code == 400


def test_livit_invites_a_client_with_a_link_that_works_once(app, admin_client, make_store):
    store = make_store("uno")
    token = {"csrf": admin_client.csrf}
    base = f"/admin/stores/{store.uuid}/users"
    page = admin_client.post(base, data={**token, "email": "Ana@uno.test"})
    link = re.search(r"http://localhost(/password/[^\"]+)", page.text).group(1)
    assert admin_client.post(base, data={**token, "email": "ana@uno.test"}).status_code == 400

    browser = app.test_client()
    form = {"csrf": csrf_from(browser.get(link)), "password": PASSWORD, "repeated": "otra"}
    assert browser.post(link, data=form).status_code == 400
    assert browser.post(link, data={**form, "password": "corta", "repeated": "corta"}).status_code == 400
    response = browser.post(link, data={**form, "repeated": PASSWORD})
    assert (response.status_code, response.location) == (302, "/panel/")
    assert browser.get("/panel/").status_code == 200
    assert app.test_client().get(link).status_code == 400

    user = db.session.query(User).filter_by(email="ana@uno.test").one()
    admin_client.post(f"{base}/{user.uuid}/delete", data=token)
    assert browser.get("/panel/").status_code == 302


def test_user_without_a_password_cannot_log_in(client, admin_client, make_store):
    store = make_store("uno")
    form = {"csrf": admin_client.csrf, "email": "ana@uno.test"}
    admin_client.post(f"/admin/stores/{store.uuid}/users", data=form)
    token = csrf_from(client.get("/login"))
    form = {"csrf": token, "email": "ana@uno.test", "password": ""}
    assert client.post("/login", data=form).status_code == 401


def test_command_does_not_turn_a_client_into_an_admin(client_of, make_store):
    client_of(make_store("uno"))
    with pytest.raises(UserDataError):
        save_livit_admin("user@uno.test", ADMIN[1])
