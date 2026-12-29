"""Tests run against a real MySQL database whose name must end in "_test"; every table is emptied."""

import io
import re

import pytest
from flask.testing import FlaskClient
from flask_migrate import upgrade
from PIL import Image as PilImage
from sqlalchemy import text

from app import create_app
from app.extensions import db
from app.models import Image, Product, Store
from app.services import tryon
from app.services.admin_auth import save_admin
from app.services.replacement import ReplacementResult
from app.services.stores import create_api_key

ADMIN = ("admin@livit.test", "una-clave-de-prueba")


class IsolatedClient(FlaskClient):
    """Give each request its own app context, as in production, not the one the test keeps open."""

    def open(self, *args, **kwargs):
        with self.application.app_context():
            response = super().open(*args, **kwargs)
        # Ends the test's transaction, so it reads what the request wrote.
        db.session.rollback()
        return response


@pytest.fixture(scope="session")
def app():
    app = create_app({"TESTING": True, "SECRET_KEY": "test"})
    app.test_client_class = IsolatedClient
    with app.app_context():
        if not db.engine.url.database.endswith("_test"):
            pytest.exit("Refusing to run: MYSQL_DATABASE must end in _test", returncode=2)
        upgrade()
    return app


@pytest.fixture(autouse=True)
def clean_database(app):
    with app.app_context():
        with db.engine.begin() as connection:
            connection.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
            for table in db.metadata.sorted_tables:
                connection.execute(text(f"DELETE FROM {table.name}"))
            connection.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        yield
        db.session.remove()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def make_store():
    """Create a store with one mirror, a public key and a secret key."""

    def make(slug, **fields):
        store = Store(name=slug.title(), slug=slug, allowed_origins=[f"https://{slug}.test"], **fields)
        product = Product(
            store=store, name=f"Espejo {slug}", description="espejo", external_sku="100"
        )
        product.images.append(Image(uri=f"{slug}/100/1.jpg"))
        db.session.add_all([store, product])
        db.session.commit()
        store.product_uuid = product.uuid
        store.public_key = create_api_key(store, "web", "public")[1]
        store.secret_key = create_api_key(store, "server", "secret")[1]
        return store

    return make


@pytest.fixture
def photo():
    def make():
        buffer = io.BytesIO()
        PilImage.new("RGB", (40, 30), "white").save(buffer, "JPEG")
        return (io.BytesIO(buffer.getvalue()), "photo.jpg")

    return make


@pytest.fixture(autouse=True)
def fake_models(monkeypatch):
    """Replace the detector and the image model, which are slow and cost money."""
    box = {"xmin": 1, "ymin": 2, "xmax": 20, "ymax": 22}
    monkeypatch.setattr(
        tryon,
        "detect_objects",
        lambda image, threshold: [
            {"code": "mirror", "label": "espejo", "confidence": 0.9, "box": dict(box)}
        ],
    )
    monkeypatch.setattr(
        tryon,
        "replace_object_in_image",
        lambda *args: ReplacementResult(b"png", "gpt-image-2.5-sunburst", 1_000, 2_000, 10_000),
    )


def csrf_from(response) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', response.text).group(1)


@pytest.fixture
def admin_client(client):
    save_admin(*ADMIN)
    token = csrf_from(client.get("/admin/login"))
    response = client.post(
        "/admin/login", data={"csrf": token, "email": ADMIN[0], "password": ADMIN[1]}
    )
    assert response.status_code == 302
    client.csrf = csrf_from(client.get("/admin/"))
    return client
