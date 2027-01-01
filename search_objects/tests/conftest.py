"""Tests run against a real MySQL database whose name must end in "_test"; every table is emptied."""

import io
import re

import pytest
from flask.testing import FlaskClient
from flask_migrate import upgrade
from PIL import Image as PilImage
from sqlalchemy import text

from app import api, create_app
from app.extensions import db
from app.models import Image, Product, Store
from app.services import tryon
from app.services.auth import create_client_user, save_livit_admin, set_password
from app.services.replacement import ReplacementResult
from app.services.stores import issue_api_key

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
    """Create a store with one mirror, a primary public key and a primary secret key."""

    def make(slug, **fields):
        store = Store(name=slug.title(), slug=slug, allowed_origins=[f"https://{slug}.test"], **fields)
        product = Product(
            store=store, name=f"Espejo {slug}", description="espejo", external_sku="100"
        )
        product.images.append(Image(uri=f"{slug}/100/1.jpg"))
        db.session.add_all([store, product])
        db.session.commit()
        store.product_uuid = product.uuid
        store.public_key = issue_api_key(store, "public", "primary")
        store.secret_key = issue_api_key(store, "secret", "primary")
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
    monkeypatch.setattr(api, "get_detector", lambda: None)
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


def log_in(client, email, password):
    """Log in and leave the form token of the session in client.csrf."""
    token = csrf_from(client.get("/login"))
    response = client.post("/login", data={"csrf": token, "email": email, "password": password})
    assert response.status_code == 302
    client.csrf = csrf_from(client.get(response.location))
    return client


@pytest.fixture
def admin_client(app):
    save_livit_admin(*ADMIN)
    return log_in(app.test_client(), *ADMIN)


@pytest.fixture
def client_of(app):
    """Return a browser logged in as a new user of the given store."""

    def make(store):
        user = create_client_user(store, f"user@{store.slug}.test")
        set_password(user, ADMIN[1])
        db.session.commit()
        return log_in(app.test_client(), user.email, ADMIN[1])

    return make
