"""Human cutout matte: uses u2net_human_seg.onnx when available, else MediaPipe selfie_segmenter."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import cv2
import numpy as np

logger = logging.getLogger(__name__)

_ONNX_CANDIDATES = (
    Path(__file__).resolve().parent / "u2net_human_seg.onnx",
    Path(__file__).resolve().parents[3] / "models" / "u2net_human_seg.onnx",
    Path.home() / ".u2net" / "u2net_human_seg.onnx",
)

_session: Any = None
_mp_seg: Any = None
_mode: str = "uninitialized"


def _init() -> None:
    global _session, _mp_seg, _mode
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

    from app.services.fx_renderer import _PersonSegmenter

    _mp_seg = _PersonSegmenter()
    _mode = "mediapipe"
    logger.info("edit_engine matte using MediaPipe selfie_segmenter fallback (u2net_human_seg.onnx not found)")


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

    return _mp_seg.mask(f)
