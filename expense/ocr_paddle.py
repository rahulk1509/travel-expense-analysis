"""PaddleOCR adapter.

PaddleOCR is a local engine: no account, no key, no bill image leaving the
laptop. It reads printed text more reliably than Tesseract on phone photos and
picks up some handwriting, though it is still a printed-text model at heart.

The import is inside the function so the application keeps working when
PaddleOCR is not installed, or when Tesseract is the chosen engine.
"""

from functools import lru_cache
import os


def _configure_paddle():
    """Work around a PaddlePaddle 3.3.1 crash on CPU-only Windows.

    Its oneDNN PIR path raises "ConvertPirAttribute2RuntimeAttribute not
    support" on this build. The older executor without MKLDNN reads the same
    images correctly, just a little slower. These flags must be set before
    importing paddle, so they live here rather than in settings.
    """
    os.environ.setdefault("FLAGS_enable_pir_api", "0")
    os.environ.setdefault("FLAGS_use_mkldnn", "0")
    # Checks the model hoster before every first run otherwise
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")


@lru_cache(maxsize=1)
def _engine():
    # Built once per process: loading the models takes a few seconds, so it
    # must not happen for every bill.
    _configure_paddle()
    from paddleocr import PaddleOCR

    try:
        return PaddleOCR(
            lang="en",
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            enable_mkldnn=False,
        )
    except TypeError:
        # Older PaddleOCR builds do not take these switches.
        return PaddleOCR(lang="en")


def _payload(result):
    """Return the dict holding "rec_texts" for one page, across versions."""
    data = getattr(result, "json", None)
    if callable(data):
        data = data()
    if isinstance(data, dict):
        inner = data.get("res")
        return inner if isinstance(inner, dict) else data
    if isinstance(result, dict):
        inner = result.get("res")
        return inner if isinstance(inner, dict) else result
    return {}


def read_text(image):
    # Predict accepts local arrays as well as paths; arrays preserve EXIF rotation.
    lines = []
    for result in _engine().predict(image):
        texts = _payload(result).get("rec_texts") or []
        lines.extend(str(text) for text in texts)
    return "\n".join(lines)
