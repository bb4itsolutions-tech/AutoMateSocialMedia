"""Human cutout matte: uses u2net_human_seg.onnx when available, else standalone MediaPipe selfie_segmenter."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import cv2
import numpy as np

logger = logging.getLogger(__name__)

_HERE = Path(__file__).resolve().parent
_ONNX_CANDIDATES = (
    _HERE / "u2net_human_seg.onnx",
    _HERE.parents[2] / "models" / "u2net_human_seg.onnx",
    _HERE.parents[3] / "models" / "u2net_human_seg.onnx",
    Path.home() / ".u2net" / "u2net_human_seg.onnx",
)
_TFLITE_CANDIDATES = (
    _HERE / "selfie_segmenter.tflite",
    _HERE.parents[2] / "models" / "selfie_segmenter.tflite",
    _HERE.parents[3] / "models" / "selfie_segmenter.tflite",
)

_session: Any = None
_mp_seg: Any = None
_mp_mod: Any = None
_mode: str = "uninitialized"


def _init() -> None:
    global _session, _mp_seg, _mp_mod, _mode
    if _mode != "uninitialized":
        return
    for cand in _ONNX_CANDIDATES:
        if cand.is_file():
            try:
                import onnxruntime as ort  # type: ignore

                _session = ort.InferenceSession(str(cand), providers=["CPUExecutionProvider"])
                _mode = "onnx"
                logger.info("edit_engine matte loaded ONNX model: %s", cand)
                return
            except Exception as exc:
                logger.warning("edit_engine ONNX load failed (%s): %s", cand, exc)

    for tflite in _TFLITE_CANDIDATES:
        if tflite.is_file():
            try:
                import mediapipe as mp  # type: ignore
                from mediapipe.tasks import python as mp_python  # type: ignore
                from mediapipe.tasks.python import vision  # type: ignore

                options = vision.ImageSegmenterOptions(
                    base_options=mp_python.BaseOptions(model_asset_path=str(tflite)),
                    output_confidence_masks=True,
                    output_category_mask=False,
                )
                _mp_seg = vision.ImageSegmenter.create_from_options(options)
                _mp_mod = mp
                _mode = "mediapipe_tasks"
                logger.info("edit_engine matte using MediaPipe selfie_segmenter fallback: %s", tflite)
                return
            except Exception as exc:
                logger.warning("edit_engine MediaPipe tasks load failed (%s): %s", tflite, exc)

    _mode = "fallback_none"
    logger.warning("edit_engine matte has neither u2net_human_seg.onnx nor selfie_segmenter.tflite")


def matte(f: np.ndarray) -> np.ndarray:
    """Return single-channel uint8 person matte (0..255)."""
    _init()
    if _mode == "onnx" and _session is not None:
        x = cv2.resize(f, (320, 320))[:, :, ::-1].astype(np.float32) / 255.0
        x = (x - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
        y = _session.run(
            None,
            {_session.get_inputs()[0].name: x.transpose(2, 0, 1)[None].astype(np.float32)},
        )[0][0, 0]
        y = (y - y.min()) / (y.max() - y.min() + 1e-6)
        return (np.clip(y, 0, 1) * 255).astype(np.uint8)

    if _mode == "mediapipe_tasks" and _mp_seg is not None and _mp_mod is not None:
        rgb = cv2.cvtColor(f, cv2.COLOR_BGR2RGB)
        mp_img = _mp_mod.Image(image_format=_mp_mod.ImageFormat.SRGB, data=rgb)
        res = _mp_seg.segment(mp_img)
        if res.confidence_masks:
            prob = np.squeeze(res.confidence_masks[0].numpy_view())
            return (np.clip(prob, 0.0, 1.0) * 255).astype(np.uint8)

    return np.zeros(f.shape[:2], dtype=np.uint8)
