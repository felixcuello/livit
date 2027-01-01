import io
import logging
import os
import threading
import time

from PIL import Image, UnidentifiedImageError

MODEL_ID = "google/owlv2-base-patch16-ensemble"
NMS_IOU_THRESHOLD = 0.5
DEFAULT_THRESHOLD = 0.3
MIN_THRESHOLD = 0.05
MAX_THRESHOLD = 0.9

# Keys are model prompts and must stay in English (OWLv2 is trained on English text).
FURNITURE_LABELS = {
    "cabinet": "alacena",
    "mirror": "espejo",
    "under counter": "bajo mesada",
    "kitchen faucet": "griferia cocina",
    "water heater": "termotanque",
    "thermos": "termo",
    "tiled floor": "ceramico",
    "window": "ventana",
    "door": "puerta",
    "water heater": "termotanque",
    "floor": "piso",
    "wooden floor": "piso",
    "tile": "ceramico",
    "tiles": "ceramicos",
    "doorknob": "picaporte",
}

# torch and transformers are imported inside the functions that need them: they take seconds to
# load, and commands, migrations and tests do not use the model.
_inference_lock = threading.Lock()

# The model is loaded in the background, because the first time it is a download of about 600 MB
# and no request can wait that long. These hold how that is going.
LOADING_RETRY_SECONDS = 30
_load_lock = threading.Lock()
_loader: threading.Thread | None = None
_detector = None
_failed_at: float | None = None
_logger = logging.getLogger(__name__)


class InvalidImageError(ValueError):
    pass


class DetectorNotReadyError(RuntimeError):
    """The model is still loading, or its last load failed."""

    def __init__(self, failed: bool):
        super().__init__("The model could not be loaded" if failed else "The model is loading")
        self.failed = failed


def select_device():
    import torch

    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def _read_model(local_files_only: bool):
    # When the Xet servers cannot be reached, that kind of download retries for minutes without an
    # error. The plain HTTPS one says what fails. It must be set before transformers is imported.
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    from transformers import Owlv2ForObjectDetection, Owlv2Processor

    processor = Owlv2Processor.from_pretrained(MODEL_ID, local_files_only=local_files_only)
    model = Owlv2ForObjectDetection.from_pretrained(MODEL_ID, local_files_only=local_files_only)
    return processor, model.to(select_device()).eval()


def _load() -> None:
    global _detector, _failed_at
    try:
        try:
            # A model that was downloaded before needs no internet.
            detector = _read_model(local_files_only=True)
        except OSError:
            _logger.warning("Downloading the detection model (about 600 MB). /v1/detect answers 503 until it ends.")
            detector = _read_model(local_files_only=False)
    except Exception:
        _logger.exception("The detection model could not be loaded")
        _failed_at = time.monotonic()
        return
    _detector = detector
    _logger.warning("The detection model is ready")


def start_loading() -> None:
    """Load the model in the background, unless it is loaded, loading, or has just failed."""
    global _loader, _failed_at
    with _load_lock:
        if _detector is not None or (_loader is not None and _loader.is_alive()):
            return
        if _failed_at is not None and time.monotonic() - _failed_at < LOADING_RETRY_SECONDS:
            return
        _failed_at = None
        _loader = threading.Thread(target=_load, name="load-detector", daemon=True)
        _loader.start()


def get_detector():
    """Return the processor and the model, or raise DetectorNotReadyError at once."""
    if _detector is None:
        start_loading()
        raise DetectorNotReadyError(failed=_failed_at is not None)
    return _detector


def _find(image: Image.Image, threshold: float) -> list[dict]:
    """Look for every label in one pass over the image.

    The transformers pipeline reads the whole image again for each label, which is several times
    slower. Here each box keeps its best label, as _suppress_overlaps does with repeated boxes.
    """
    import torch

    processor, model = get_detector()
    prompts = list(FURNITURE_LABELS)
    inputs = processor(text=[prompts], images=image, return_tensors="pt").to(model.device)
    with torch.inference_mode():
        outputs = model(**inputs)
    found = processor.post_process_grounded_object_detection(
        outputs, threshold=threshold, target_sizes=[(image.height, image.width)]
    )[0]
    return [
        {
            "label": prompts[label],
            "score": score,
            "box": dict(zip(("xmin", "ymin", "xmax", "ymax"), box, strict=True)),
        }
        for score, label, box in zip(
            found["scores"].tolist(), found["labels"].tolist(), found["boxes"].tolist(), strict=True
        )
    ]


def load_image(data: bytes) -> Image.Image:
    try:
        return Image.open(io.BytesIO(data)).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise InvalidImageError("Unsupported or corrupted image file") from error


def clamp_threshold(value: float | None) -> float:
    if value is None:
        return DEFAULT_THRESHOLD
    return max(MIN_THRESHOLD, min(MAX_THRESHOLD, value))


def _suppress_overlaps(detections):
    if not detections:
        return []
    import torch
    from torchvision.ops import nms

    boxes = torch.tensor(
        [[d["box"]["xmin"], d["box"]["ymin"], d["box"]["xmax"], d["box"]["ymax"]] for d in detections],
        dtype=torch.float32,
    )
    scores = torch.tensor([d["score"] for d in detections], dtype=torch.float32)
    keep = nms(boxes, scores, NMS_IOU_THRESHOLD)
    return [detections[i] for i in keep.tolist()]


def detect_objects(image: Image.Image, threshold: float = DEFAULT_THRESHOLD) -> list[dict]:
    with _inference_lock:
        detections = _find(image, threshold)
    detections = _suppress_overlaps(detections)
    return sorted(
        (
            {
                "code": d["label"],
                "label": FURNITURE_LABELS[d["label"]],
                "confidence": round(float(d["score"]), 3),
                "box": {k: int(d["box"][k]) for k in ("xmin", "ymin", "xmax", "ymax")},
            }
            for d in detections
        ),
        key=lambda o: o["confidence"],
        reverse=True,
    )
