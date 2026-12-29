"""Smile, open eyes, head turn and face box per frame, from MediaPipe Face Landmarker."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

_HERE = Path(__file__).resolve().parent
_MODEL_CANDIDATES = (
    _HERE / "face_landmarker.task",
    _HERE.parents[2] / "models" / "face_landmarker.task",
    _HERE.parents[3] / "models" / "face_landmarker.task",
)
_MODEL_PATH = next((p for p in _MODEL_CANDIDATES if p.is_file()), _MODEL_CANDIDATES[-1])
_model: Any = None


def _load() -> None:
    global _model
    import mediapipe as mp  # type: ignore
    from mediapipe.tasks.python import BaseOptions, vision  # type: ignore

    _model = (
        mp,
        vision.FaceLandmarker.create_from_options(
            vision.FaceLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(_MODEL_PATH)),
                output_face_blendshapes=True,
                min_face_detection_confidence=0.4,
            )
        ),
    )


def face(bgr: np.ndarray) -> Optional[dict[str, Any]]:
    """bgr: full frame. Returns None when no face is visible."""
    if _model is None:
        _load()
    mp, det = _model
    r = det.detect(
        mp.Image(
            image_format=mp.ImageFormat.SRGB,
            data=cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB),
        )
    )
    if not r.face_landmarks:
        return None
    pts = np.array([(p.x, p.y) for p in r.face_landmarks[0]])
    b = {c.category_name: c.score for c in r.face_blendshapes[0]}
    x0, y0 = pts.min(0)
    x1, y1 = pts.max(0)
    nose = pts[1, 0]
    eyes = (pts[33, 0] + pts[263, 0]) / 2
    return {
        "box": [float(x0), float(y0), float(x1), float(y1)],
        "smile": float((b["mouthSmileLeft"] + b["mouthSmileRight"]) / 2),
        "blink": float((b["eyeBlinkLeft"] + b["eyeBlinkRight"]) / 2),
        "mouth": float(b["jawOpen"]),
        "turn": float((nose - eyes) / max(0.01, x1 - x0)),
    }
