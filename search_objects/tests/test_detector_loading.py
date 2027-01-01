"""Loading the model never makes a request wait."""

import threading

import pytest

from app import api
from app.extensions import db
from app.models import Visit
from app.services import detector


@pytest.fixture(autouse=True)
def real_loading(monkeypatch, fake_models):
    monkeypatch.setattr(api, "get_detector", detector.get_detector)
    for name in ("_loader", "_detector", "_failed_at"):
        monkeypatch.setattr(detector, name, None)


def detect(client, store, photo):
    headers = {"Authorization": f"Bearer {store.secret_key}"}
    return client.post("/v1/detect", data={"image": photo()}, headers=headers)


def test_answers_while_the_model_downloads(client, make_store, photo, monkeypatch):
    store, finish, downloads = make_store("uno"), threading.Event(), []

    def read(local_files_only):
        if local_files_only:
            raise OSError("not in the cache")
        downloads.append(1)
        finish.wait(10)
        return "processor", "model"

    monkeypatch.setattr(detector, "_read_model", read)
    for _ in range(2):
        response = detect(client, store, photo)
        assert (response.status_code, response.json["error"]["code"]) == (503, "detector_loading")
        assert response.headers["Retry-After"] == "30"
    assert db.session.query(Visit).count() == 0
    finish.set()
    detector._loader.join(5)
    assert detect(client, store, photo).status_code == 200
    assert downloads == [1]


def test_a_failed_download_says_so_and_is_tried_again(client, make_store, photo, monkeypatch):
    store = make_store("uno")

    def fail(local_files_only):
        raise OSError("no internet")

    monkeypatch.setattr(detector, "_read_model", fail)
    detect(client, store, photo)
    detector._loader.join(5)
    response = detect(client, store, photo)
    assert (response.status_code, response.json["error"]["code"]) == (503, "detector_unavailable")

    monkeypatch.setattr(detector, "_read_model", lambda local_files_only: ("processor", "model"))
    monkeypatch.setattr(detector, "LOADING_RETRY_SECONDS", 0)
    assert detect(client, store, photo).json["error"]["code"] == "detector_loading"
    detector._loader.join(5)
    assert detect(client, store, photo).status_code == 200
