import pytest

from app import site
from app.extensions import db
from app.models import DemoRequest
from tests.conftest import csrf_from

FORM = {"name": "Ana", "email": "ana@tienda.test", "company": "Tienda <b>", "website": "", "message": "Pisos"}


def send(client, **changes):
    token = csrf_from(client.get("/demo"))
    return client.post("/demo", data={"csrf": token, **FORM, **changes})


def test_home_is_public_and_only_about_livit(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "bercomat" not in page.text.lower()


def test_demo_request_reaches_the_livit_admin(client, admin_client):
    assert send(client).location == "/demo?sent=1"
    request = db.session.query(DemoRequest).one()
    assert (request.email, request.website) == ("ana@tienda.test", None)
    page = admin_client.get("/admin/demos").text
    assert "Tienda &lt;b&gt;" in page and "Pisos" in page


@pytest.mark.parametrize("changes", [{"name": " "}, {"email": "ana"}, {"company": ""}])
def test_incomplete_requests(client, changes):
    response = send(client, **changes)
    assert response.status_code == 400
    assert db.session.query(DemoRequest).count() == 0


def test_programs_and_floods_are_not_stored(client, monkeypatch):
    assert send(client, phone="123").status_code == 302
    assert db.session.query(DemoRequest).count() == 0
    monkeypatch.setattr(site, "MAX_REQUESTS_PER_DAY", 1)
    assert [send(client).status_code for _ in range(2)] == [302, 429]
    assert client.post("/demo", data=FORM).status_code == 400


def test_only_livit_sees_the_requests(client, client_of, make_store):
    assert client.get("/admin/demos").location == "/login"
    assert client_of(make_store("uno")).get("/admin/demos").location == "/panel/"
