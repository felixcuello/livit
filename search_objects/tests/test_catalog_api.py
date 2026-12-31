import io

import pytest
from PIL import Image as PilImage

from app.extensions import db
from app.models import Image, ObjectReplacement, PhotoSubmission, Product
from app.services import catalog


@pytest.fixture(autouse=True)
def bucket(monkeypatch):
    """Keep the photos in memory."""
    files = {}
    monkeypatch.setattr(catalog, "upload_image", lambda key, data, kind: files.update({key: (data, kind)}))
    monkeypatch.setattr(catalog, "delete_image", files.pop)
    return files


def picture(photo_format="JPEG"):
    buffer = io.BytesIO()
    PilImage.new("RGB", (8, 8), "red").save(buffer, photo_format)
    return buffer.getvalue()


def secret(store):
    return {"Authorization": f"Bearer {store.secret_key}"}


def test_client_loads_and_updates_its_catalog(client, make_store, bucket):
    store = make_store("uno")
    url = "/v1/catalog/A-1"
    data = {"name": "Mesada", "description": "bajo mesada", "provider": "Marca", "replace_prompt": "nota"}
    assert client.put(url, json=data, headers=secret(store)).status_code == 201
    response = client.put(f"{url}/photos/1.jpg", data=picture(), headers=secret(store))
    assert (response.status_code, response.json["photo_names"]) == (201, ["1.jpg"])
    assert response.json["images"] == ["http://localhost/media/uno/A-1/1.jpg"]
    assert bucket["uno/A-1/1.jpg"][1] == "image/jpeg"
    assert client.put(f"{url}/photos/1.jpg", data=picture(), headers=secret(store)).status_code == 200

    updated = client.put(url, json={"name": "Mesada nueva"}, headers=secret(store))
    assert (updated.status_code, updated.json["replace_prompt"]) == (200, "nota")
    found = client.get("/v1/products?label=bajo mesada", headers=secret(store)).json["products"]
    assert [(product["name"], product["provider"]) for product in found] == [("Mesada nueva", "Marca")]


def test_deleting_a_product_keeps_the_analytics(client, make_store, bucket):
    store = make_store("uno")
    client.put("/v1/catalog/A-1", json={"name": "Mesada"}, headers=secret(store))
    client.put("/v1/catalog/A-1/photos/1.png", data=picture("PNG"), headers=secret(store))
    product = db.session.query(Product).filter_by(external_sku="A-1").one()
    db.session.add(ObjectReplacement(store_id=store.id, label="x", product_id=product.id, product_name="Mesada"))
    db.session.commit()
    assert client.delete("/v1/catalog/A-1", headers=secret(store)).status_code == 204
    assert client.get("/v1/catalog/A-1", headers=secret(store)).status_code == 404
    assert bucket == {} and db.session.query(Image).count() == 1
    assert db.session.query(ObjectReplacement).one().product_name == "Mesada"


def test_catalogs_are_separate(client, make_store):
    one, two = make_store("uno"), make_store("dos")
    client.put("/v1/catalog/A-1", json={"name": "De uno"}, headers=secret(one))
    assert client.get("/v1/catalog/A-1", headers=secret(two)).status_code == 404
    assert client.delete("/v1/catalog/A-1", headers=secret(two)).status_code == 404
    assert client.put("/v1/catalog/A-1/photos/1.jpg", data=picture(), headers=secret(two)).status_code == 404
    assert client.put("/v1/catalog/A-1", json={"name": "De dos"}, headers=secret(two)).status_code == 201
    assert client.get("/v1/catalog/A-1", headers=secret(one)).json["name"] == "De uno"


def test_public_keys_cannot_touch_the_catalog(client, make_store):
    store = make_store("uno")
    headers = {"Authorization": f"Bearer {store.public_key}", "Origin": "https://uno.test"}
    response = client.put("/v1/catalog/A-1", json={"name": "x"}, headers=headers)
    assert (response.status_code, response.json["error"]["code"]) == (403, "secret_key_required")


@pytest.mark.parametrize("sku, data", [
    ("A-1", {}), ("A-1", {"name": " "}), ("A-1", {"name": 3}), ("A-1", []), ("..", {"name": "x"}),
    ("a b", {"name": "x"}), ("x" * 65, {"name": "x"}), ("A-1", {"name": "x" * 256}),
])
def test_bad_products(client, make_store, sku, data):
    response = client.put(f"/v1/catalog/{sku}", json=data, headers=secret(make_store("uno")))
    assert response.status_code in (400, 404)
    assert db.session.query(Product).count() == 1


@pytest.mark.parametrize("name, data", [
    ("1.jpg", b"no"), ("1.png", picture()), ("1.svg", b"<svg/>"), ("..jpg", picture()), ("a b.jpg", picture()),
])
def test_bad_photos(client, make_store, bucket, name, data):
    store = make_store("uno")
    client.put("/v1/catalog/A-1", json={"name": "x"}, headers=secret(store))
    response = client.put(f"/v1/catalog/A-1/photos/{name}", data=data, headers=secret(store))
    assert response.status_code == 400 and bucket == {}


def test_example_photos_do_not_count_as_demand(client, make_store, photo):
    store = make_store("uno")
    client.post("/v1/detect", data={"image": photo(), "sample": "living"}, headers=secret(store))
    submission = db.session.query(PhotoSubmission).one()
    assert (submission.source, submission.sample_id) == ("sample", "living")
