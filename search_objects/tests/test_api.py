from concurrent.futures import ThreadPoolExecutor

import pytest

from app.extensions import db
from app.models import ObjectReplacement, PhotoSubmission, ProductSearch, Store, Visit
from app.models.store import STORE_SUSPENDED
from app.services import tryon
from app.services.replacement import ReplacementError
from app.services.usage import LimitExceededError, count_request, month_totals


def secret(store, **headers):
    return {"Authorization": f"Bearer {store.secret_key}", **headers}


def public(store, origin):
    return {"Authorization": f"Bearer {store.public_key}", "Origin": origin}


def replace_form(photo, product_uuid):
    return {
        "image": photo(), "product_uuid": product_uuid, "label": "espejo",
        "xmin": 1, "ymin": 2, "xmax": 20, "ymax": 22,
    }


def error_code(response):
    return response.json["error"]["code"]


def used(store):
    return month_totals([store.id])[store.id]


@pytest.mark.parametrize("header", [None, "", "Bearer", "Bearer nope", "Basic abc"])
def test_a_working_key_is_required(client, make_store, header):
    make_store("uno")
    headers = {"Authorization": header} if header is not None else {}
    response = client.get("/v1/products?label=espejo", headers=headers)
    assert (response.status_code, error_code(response)) == (401, "invalid_key")


def test_public_key_only_works_from_the_store_sites(client, make_store):
    store = make_store("uno")
    allowed = client.get("/v1/products?label=espejo", headers=public(store, "https://uno.test"))
    assert allowed.status_code == 200
    assert allowed.headers["Access-Control-Allow-Origin"] == "https://uno.test"
    other = client.get("/v1/products?label=espejo", headers=public(store, "https://otro.test"))
    assert (other.status_code, error_code(other)) == (403, "origin_not_allowed")
    assert "Access-Control-Allow-Origin" not in other.headers
    no_origin = client.get(
        "/v1/products?label=espejo", headers={"Authorization": f"Bearer {store.public_key}"}
    )
    assert no_origin.status_code == 403


def test_secret_key_is_refused_in_a_browser(client, make_store):
    store = make_store("uno")
    response = client.get(
        "/v1/products?label=espejo", headers=secret(store, Origin="https://uno.test")
    )
    assert error_code(response) == "secret_key_in_browser"


def test_preflight_needs_no_key_and_is_not_counted(client, make_store):
    store = make_store("uno")
    response = client.options("/v1/detect", headers={"Origin": "https://uno.test"})
    assert response.status_code == 200
    assert "Authorization" in response.headers["Access-Control-Allow-Headers"]
    assert used(store)["requests"] == 0


def test_stores_never_see_each_other(client, make_store, photo):
    one, two = make_store("uno"), make_store("dos")
    products = client.get("/v1/products?label=espejo", headers=secret(one)).json["products"]
    assert [product["name"] for product in products] == ["Espejo uno"]
    assert products[0]["images"] == ["http://localhost/media/uno/100/1.jpg"]

    response = client.post(
        "/v1/replace", data=replace_form(photo, two.product_uuid), headers=secret(one)
    )
    assert (response.status_code, error_code(response)) == (404, "product_not_found")

    visit = client.post("/v1/visits", headers=secret(two)).json["visit_id"]
    response = client.get(
        "/v1/products?label=espejo", headers=secret(one, **{"X-Livit-Visit": visit})
    )
    assert error_code(response) == "invalid_visit"


def test_a_visit_ties_the_whole_try_on_together(client, make_store, photo):
    store = make_store("uno")
    detected = client.post("/v1/detect", data={"image": photo()}, headers=secret(store)).json
    assert detected["image"] == {"width": 40, "height": 30}
    assert detected["objects"][0]["label"] == "espejo"

    headers = secret(store, **{"X-Livit-Visit": detected["visit_id"]})
    assert client.get("/v1/products?label=termo", headers=headers).json["products"] == []
    response = client.post(
        "/v1/replace", data=replace_form(photo, store.product_uuid), headers=headers
    )
    assert (response.data, response.mimetype) == (b"png", "image/png")

    visit = db.session.query(Visit).one()
    assert db.session.query(PhotoSubmission).one().visit_id == visit.id
    search = db.session.query(ProductSearch).one()
    assert (search.visit_id, search.label, search.results) == (visit.id, "termo", 0)
    replacement = db.session.query(ObjectReplacement).one()
    assert (replacement.visit_id, replacement.output_tokens) == (visit.id, 10_000)
    assert used(store) == {"requests": 3, "replacements": 1}


def test_minute_limit(client, make_store):
    store = make_store("uno", requests_per_minute=2, requests_per_month=100)
    headers = public(store, "https://uno.test")
    codes = [client.get("/v1/products?label=x", headers=headers).status_code for _ in range(3)]
    # The clock may turn to a new minute in the middle, so the service is checked with it fixed below.
    assert codes[:2] == [200, 200] and codes[2] in (200, 429)


def test_limits_free_up_when_the_period_ends(monkeypatch, make_store):
    from datetime import datetime

    from app.services import usage

    store = make_store("uno", requests_per_minute=1, requests_per_month=2)
    moment = {"now": datetime(2026, 12, 31, 23, 58, 30)}
    monkeypatch.setattr(usage, "utc_now", lambda: moment["now"])
    count_request(store)
    with pytest.raises(LimitExceededError) as minute:
        count_request(store)
    assert (minute.value.period, minute.value.retry_after) == ("minute", 30)
    moment["now"] = datetime(2026, 12, 31, 23, 59, 0)
    count_request(store)
    moment["now"] = datetime(2026, 12, 31, 23, 59, 59)
    store.requests_per_minute = 10
    db.session.commit()
    with pytest.raises(LimitExceededError) as month:
        count_request(store)
    assert (month.value.period, month.value.retry_after) == ("month", 1)
    assert used_at(usage, store) == 2
    moment["now"] = datetime(2027, 1, 1)
    count_request(store)
    assert used_at(usage, store) == 1


def used_at(usage, store):
    return usage.month_totals([store.id])[store.id]["requests"]


def test_month_limit_answers_429_with_cors(client, make_store):
    store = make_store("uno", requests_per_month=0)
    response = client.get("/v1/products?label=x", headers=public(store, "https://uno.test"))
    assert (response.status_code, error_code(response)) == (429, "request_limit")
    assert int(response.headers["Retry-After"]) > 0
    assert response.headers["Access-Control-Allow-Origin"] == "https://uno.test"
    assert used(store)["requests"] == 0


def test_simultaneous_requests_do_not_pass_the_limit(app, make_store):
    store_id = make_store("uno", requests_per_minute=1000, requests_per_month=10).id

    def call(_):
        with app.app_context():
            try:
                count_request(db.session.get(Store, store_id))
                return True
            except LimitExceededError:
                return False
            finally:
                db.session.remove()

    with ThreadPoolExecutor(8) as pool:
        accepted = sum(pool.map(call, range(40)))
    assert accepted == 10


def test_replacement_limit_and_failed_replacements(client, make_store, photo, monkeypatch):
    store = make_store("uno", replacements_per_month=1)

    def fail(*_args):
        raise ReplacementError("No pudimos generar la imagen.")

    with monkeypatch.context() as patch:
        patch.setattr(tryon, "replace_object_in_image", fail)
        failed = client.post(
            "/v1/replace", data=replace_form(photo, store.product_uuid), headers=secret(store)
        )
    assert (failed.status_code, used(store)["replacements"]) == (502, 0)

    statuses = [
        client.post(
            "/v1/replace", data=replace_form(photo, store.product_uuid), headers=secret(store)
        ).status_code
        for _ in range(2)
    ]
    assert statuses == [200, 429]


def test_suspended_store(client, make_store):
    store = make_store("uno", status=STORE_SUSPENDED)
    response = client.get("/v1/products?label=x", headers=secret(store))
    assert error_code(response) == "store_suspended"


def test_bad_input(client, make_store, photo):
    store = make_store("uno")
    headers = secret(store)
    assert error_code(client.post("/v1/detect", headers=headers)) == "missing_image"
    import io

    broken = {"image": (io.BytesIO(b"nope"), "x.jpg")}
    assert error_code(client.post("/v1/detect", data=broken, headers=headers)) == "invalid_image"
    form = {**replace_form(photo, store.product_uuid), "xmax": 0}
    assert error_code(client.post("/v1/replace", data=form, headers=headers)) == "invalid_box"
    huge = {"image": (io.BytesIO(b"0" * (11 * 1024 * 1024)), "x.jpg")}
    response = client.post("/v1/detect", data=huge, headers=headers)
    assert (response.status_code, error_code(response)) == (413, "image_too_large")
