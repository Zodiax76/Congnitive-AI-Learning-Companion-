"""Optical character recognition for scanned PDF pages: RapidOCR (PP-OCR models on ONNX Runtime), local CPU."""
import threading

import numpy as np

from .. import metrics
from .base import ModelError, TextReader


class RapidOCREngine(TextReader):
    name = "rapidocr"

    def __init__(self):
        self._engine = None
        self._lock = threading.Lock()

    @classmethod
    def from_config(cls):
        return cls()

    def available(self) -> bool:
        try:
            import rapidocr  # noqa: F401
        except ImportError:
            return False
        return True

    def read(self, image) -> list[dict]:
        if not self.available():
            raise ModelError("OCR needs rapidocr: pip install rapidocr onnxruntime")
        with self._lock:  # the ONNX session isn't shared safely between threads
            if self._engine is None:
                from rapidocr import RapidOCR
                self._engine = RapidOCR(params={"Global.log_level": "warning"})  # it logs every model load at INFO
            try:
                with metrics.Timer(metrics.MODEL_SECONDS, kind="ocr", model=self.name):
                    result = self._engine(np.asarray(image.convert("RGB")))
            except Exception as exc:
                raise ModelError(f"OCR failed: {str(exc)[:200]}") from exc
        if result is None or result.txts is None:
            return []
        out = []
        for box, text, score in zip(result.boxes, result.txts, result.scores):
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            out.append({"text": text, "score": float(score), "box": [float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys))]})
        return out
