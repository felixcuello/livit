import io

import pytest
from PIL import Image as PilImage

from app.extensions import db
from app.models import Store
from app.models.store import STORE_SUSPENDED
from app.services import branding, embed
from app.services.branding import text_color_on
from app.services.stores import issue_api_key, revoke_api_key


@pytest.fixture(autouse=True)
def bucket(monkeypatch):
    """Keep the logos in memory."""
    files = {}
    monkeypatch.setattr(branding, "upload_image", lambda key, data, kind: files.update({key: data}))
    monkeypatch.setattr(branding, "delete_image", files.pop)
    return files


def token_of(client, store):
    page = client.get(f"/embed?key={store.public_key}")
    assert page.status_code == 200
    return page.text.split('data-token="')[1].split('"')[0]


def products(client, token, query="label=espejo"):
    return client.get(f"/v1/products?{query}", headers={"Authorization": f"Bearer {token}"})


def test_only_the_sites_of_the_store_can_show_it(client, make_store):
    store = make_store("uno")
    page = client.get(f"/embed?key={store.public_key}")
    assert page.headers["Content-Security-Policy"].endswith("frame-ancestors https://uno.test")
    assert page.headers["Cache-Control"] == "no-store"
    alone = client.get(f"/embed?key={store.public_key}", headers={"Sec-Fetch-Dest": "document"})
    assert alone.status_code == 403 and "data-token" not in alone.text
    store.allowed_origins = []
    db.session.commit()
    page = client.get(f"/embed?key={store.public_key}")
    assert page.headers["Content-Security-Policy"].endswith("frame-ancestors 'none'")


def test_it_needs_a_working_public_key(client, make_store):
    store = make_store("uno")
    for key in ("", "nope", store.secret_key):
        page = client.get(f"/embed?key={key}")
        assert page.status_code == 403 and "data-token" not in page.text
    store.status = STORE_SUSPENDED
    db.session.commit()
    assert client.get(f"/embed?key={store.public_key}").status_code == 403


def test_the_token_works_as_the_public_key_of_its_store(client, make_store):
    store = make_store("uno")
    make_store("dos")
    token = token_of(client, store)
    assert [item["name"] for item in products(client, token).json["products"]] == ["Espejo uno"]
    # It is not a secret key.
    answer = client.put("/v1/catalog/1", json={"name": "x"}, headers={"Authorization": f"Bearer {token}"})
    assert answer.json["error"]["code"] == "secret_key_required"


@pytest.mark.parametrize("change", ["replace", "revoke", "expire", "tamper"])
def test_the_token_stops_working(client, make_store, monkeypatch, change):
    store = make_store("uno")
    token = token_of(client, store)
    if change == "replace":
        issue_api_key(store, "public", "primary")
    elif change == "revoke":
        revoke_api_key(store, "public", "primary")
    elif change == "expire":
        monkeypatch.setattr(embed, "TOKEN_SECONDS", -1)
    else:
        token += "x"
    answer = products(client, token)
    assert (answer.status_code, answer.json["error"]["code"]) == (401, "embed_expired")


def test_product_by_sku(client, make_store):
    store = make_store("uno")
    token = token_of(client, store)
    headers = {"Authorization": f"Bearer {store.secret_key}"}
    url = "https://uno.test/espejo"
    assert client.put("/v1/catalog/100", json={"url": url}, headers=headers).status_code == 200
    [product] = products(client, token, "sku=100").json["products"]
    assert (product["sku"], product["url"]) == ("100", url)
    assert products(client, token, "sku=101").status_code == 404
    for bad in ("javascript:alert(1)", "/espejo", "https://", "https://["):
        assert client.put("/v1/catalog/100", json={"url": bad}, headers=headers).status_code == 400


def test_text_in_the_page_is_escaped(client, make_store):
    store = make_store("uno")
    page = client.get(f"/embed?key={store.public_key}&sku=%22%3E%3Cscript%3E")
    assert "<script>" not in page.text


def test_script_is_public(client):
    script = client.get("/embed.js")
    assert script.status_code == 200 and "javascript" in script.content_type
    assert "max-age=3600" in script.headers["Cache-Control"]


def logo(photo_format="PNG"):
    buffer = io.BytesIO()
    PilImage.new("RGB", (8, 8), "red").save(buffer, photo_format)
    return (io.BytesIO(buffer.getvalue()), "logo.png")


def save(browser, url, **form):
    data = {"csrf": browser.csrf, "brand_color": "#FFCC00", **form}
    return browser.post(url, data=data, content_type="multipart/form-data", follow_redirects=True)


def test_client_and_livit_change_the_look(client, client_of, admin_client, make_store, bucket):
    store = make_store("uno")
    assert "Cambios guardados" in save(client_of(store), "/panel/brand", logo=logo()).text
    [first] = bucket
    page = client.get(f"/embed?key={store.public_key}").text
    assert 'data-color="#ffcc00"' in page and 'data-text-color="#000000"' in page
    assert f'src="/media/{first}"' in page

    save(admin_client, f"/admin/stores/{store.uuid}/brand", logo=logo("WEBP"))
    [second] = bucket
    assert second != first and second.endswith(".webp")
    save(admin_client, f"/admin/stores/{store.uuid}/brand", remove_logo="1")
    db.session.refresh(store)
    assert bucket == {} and store.brand_logo is None


@pytest.mark.parametrize(
    "form", [{"brand_color": "red"}, {"logo": (io.BytesIO(b"<svg/>"), "a.svg")}, {"logo": logo("GIF")}]
)
def test_bad_look_changes_nothing(client_of, make_store, bucket, form):
    store = make_store("uno")
    assert 'role="alert"' in save(client_of(store), "/panel/brand", **form).text
    db.session.expire_all()
    saved = db.session.query(Store).one()
    assert (saved.brand_color, saved.brand_logo, bucket) == (None, None, {})


def test_panel_shows_the_code_with_the_new_key(client_of, make_store):
    browser = client_of(make_store("uno"))
    assert "/embed?key=TU_KEY_PUBLICA" in browser.get("/panel/").text
    form = {"csrf": browser.csrf, "kind": "public", "slot": "secondary"}
    assert "/embed?key=lvt_pub_" in browser.post("/panel/keys", data=form).text
    # A secret key must never end up in the code of a page.
    assert "key=lvt_sec_" not in browser.post("/panel/keys", data={**form, "kind": "secret"}).text


def test_text_color_is_readable():
    assert (text_color_on("#0f6b5c"), text_color_on("#ffffff")) == ("#ffffff", "#000000")
