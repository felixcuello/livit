import pytest

from app.extensions import db
from app.models import Store
from app.models.analytics import DetectedObject, ObjectReplacement, PhotoSubmission


def add_activity(store, label, photos):
    """Add photos with one detected object each, and one replacement."""
    for _ in range(photos):
        photo = PhotoSubmission(store_id=store.id, provider=store.slug, source="upload")
        db.session.add(photo)
        db.session.flush()
        db.session.add(DetectedObject(photo_submission_id=photo.id, label=label, provider=store.slug))
    db.session.add(ObjectReplacement(store_id=store.id, label=label, product_name=f"Producto {store.slug}"))
    db.session.commit()


@pytest.fixture
def two_stores(make_store):
    one, two = make_store("uno", analytics_enabled=True), make_store("dos")
    add_activity(one, "espejo", 2)
    add_activity(two, "piso", 3)
    return one, two


def assert_only(data, label, product, photos):
    """Every number of the answer comes from one store."""
    assert data["totals"] == {
        "photos": photos, "uploads": photos, "samples": 0, "detected_objects": photos, "replacements": 1,
    }
    assert data["top_detected"] == [{"name": label, "total": photos}]
    assert data["top_replaced"] == [{"name": label, "total": 1}]
    assert data["top_products"] == [{"name": product, "total": 1}]
    assert (sum(data["timeline"]["photos"]), sum(data["timeline"]["replacements"])) == (photos, 1)


def test_livit_sees_every_store_or_one(admin_client, two_stores):
    totals = admin_client.get("/analytics/data").json["totals"]
    assert (totals["photos"], totals["replacements"]) == (5, 2)
    data = admin_client.get(f"/analytics/data?store={two_stores[1].uuid}").json
    assert_only(data, "piso", "Producto dos", 3)
    page = admin_client.get(f"/analytics?store={two_stores[1].uuid}").text
    assert f'value="{two_stores[1].uuid}" selected' in page
    assert admin_client.get("/analytics?store=otro").status_code == 404
    assert admin_client.get("/analytics/data?store=otro").status_code == 404


def test_store_with_the_service_sees_only_its_own_data(client_of, two_stores):
    one, two = two_stores
    browser = client_of(one)
    page = browser.get("/panel/analytics").text
    assert "Uno" in page and "Dos" not in page and "data-store-select" not in page
    data = browser.get(f"/panel/analytics/data?store={two.uuid}&store_id={two.id}").json
    assert_only(data, "espejo", "Producto uno", 2)
    assert browser.get("/analytics").status_code == 302
    assert browser.get("/panel/analytics/data?range=x").status_code == 400


def test_store_without_the_service_sees_nothing(client_of, two_stores):
    browser = client_of(two_stores[1])
    for path in ("/panel/analytics", "/panel/analytics/data"):
        response = browser.get(path)
        assert (response.status_code, response.location) == (302, "/panel/")
    assert "/panel/analytics" not in browser.get("/panel/").text


def test_livit_turns_the_service_on_and_off(admin_client, client_of, make_store):
    store = make_store("uno")
    browser = client_of(store)
    form = {
        "csrf": admin_client.csrf, "name": "Uno", "allowed_origins": "",
        "requests_per_minute": 1, "requests_per_month": 2, "replacements_per_month": 3,
    }
    path = f"/admin/stores/{store.uuid}"
    admin_client.post(path, data={**form, "analytics_enabled": "1"})
    assert browser.get("/panel/analytics").status_code == 200
    assert "/panel/analytics" in browser.get("/panel/").text
    assert browser.post(path, data={**form, "csrf": browser.csrf}).status_code == 403
    admin_client.post(path, data=form)
    assert db.session.query(Store).one().analytics_enabled is False
    assert browser.get("/panel/analytics/data").status_code == 302


def test_analytics_need_a_login(client):
    for path in ("/panel/analytics", "/panel/analytics/data"):
        assert client.get(path).location == "/login"
