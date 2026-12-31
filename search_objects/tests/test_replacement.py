import base64
import io
from types import SimpleNamespace

from openai.types import ImagesResponse
from PIL import Image as PilImage

from app.models import Product
from app.services import replacement


def test_reports_what_the_image_model_used(monkeypatch, make_store):
    store = make_store("uno")
    product = Product.query.filter_by(store_id=store.id).one()
    answer = ImagesResponse.model_validate(
        {
            "created": 1,
            "data": [{"b64_json": base64.b64encode(b"result").decode()}],
            "usage": {
                "input_tokens": 30, "output_tokens": 40, "total_tokens": 70,
                "input_tokens_details": {"text_tokens": 10, "image_tokens": 20},
            },
        }
    )
    client = SimpleNamespace(images=SimpleNamespace(edit=lambda **_: answer))
    monkeypatch.setattr(replacement, "_openai_client", lambda: client)
    monkeypatch.setattr(replacement, "download_image", lambda key: b"photo")
    photo = io.BytesIO()
    PilImage.new("RGB", (40, 30)).save(photo, "JPEG")
    box = {"xmin": 1, "ymin": 2, "xmax": 20, "ymax": 22}

    result = replacement.replace_object_in_image(photo.getvalue(), product, "espejo", box)
    assert (result.png, result.text_input_tokens, result.image_input_tokens, result.output_tokens) == (
        b"result", 10, 20, 40,
    )
