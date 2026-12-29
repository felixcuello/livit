import re
from html import unescape

from app.extensions import db
from app.models import ObjectReplacement, ProductSearch, Visit
from app.services.usage import month_totals


def test_built_in_site_uses_its_own_store(client, make_store, photo):
    store = make_store("bercomat")
    make_store("otro")
    page = client.post("/detect", data={"image": photo()})
    assert page.status_code == 200
    link = unescape(re.search(r'href="(/object_search[^"]+)"', page.text).group(1))

    results = client.get(link).json["results"]
    assert [product["name"] for product in results] == ["Espejo bercomat"]
    visit = db.session.query(Visit).one()
    assert db.session.query(ProductSearch).one().visit_id == visit.id

    form = {
        "image": photo(), "product_uuid": results[0]["uuid"], "label": "espejo",
        "visit": visit.uuid, "xmin": 1, "ymin": 2, "xmax": 20, "ymax": 22,
    }
    assert client.post("/replace", data=form).data == b"png"
    assert db.session.query(ObjectReplacement).one().visit_id == visit.id
    assert month_totals([store.id])[store.id] == {"requests": 3, "replacements": 1}


def test_built_in_site_respects_the_limits(client, make_store, photo):
    make_store("bercomat", requests_per_month=0)
    assert client.get("/").status_code == 200
    assert client.post("/detect", data={"image": photo()}).status_code == 429
    assert client.get("/object_search?q=espejo").status_code == 429
    assert client.post("/replace").status_code == 429
