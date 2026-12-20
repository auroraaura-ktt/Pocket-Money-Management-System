"""Predict explicit category group labels using the trained ML model."""

import logging
import warnings
from functools import lru_cache

from django.conf import settings

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _load_model(path: str, modified_at: float):
    import joblib

    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning, module="sklearn")
        return joblib.load(path)


def predict_category_group(category: str, note: str = "") -> dict | None:
    """Use the existing expense-note ML artifact to choose a group label."""
    text = " ".join(part.strip() for part in (category or "", note or "") if part.strip())
    if not text:
        return None
    try:
        path = settings.PMMS_ML_MODEL_PATH
        artifact = _load_model(str(path), path.stat().st_mtime)
        mapping = artifact.get("category_mapping")
        if mapping:
            # pmms_ml_model.pkl stores explicit category-to-group labels.
            # Use those labels directly when the artifact has no estimator.
            for known_category, group in mapping.items():
                if str(known_category).strip().casefold() == str(category).strip().casefold():
                    return {"group": str(group), "confidence": 1.0, "is_confident": True}
            # Keep unknown categories distinct; a shared fallback label would
            # combine unrelated actuals and budget categories in reports.
            return None
        if artifact.get("vectorizer") is None or artifact.get("model") is None:
            return None
        vector = artifact["vectorizer"].transform([text])
        probabilities = artifact["model"].predict_proba(vector)[0]
        model = artifact["model"]
        best_index = int(probabilities.argmax())
        return {
            "group": str(model.classes_[best_index]),
            "confidence": float(probabilities[best_index]),
            "is_confident": float(probabilities[best_index]) * 100 >= float(artifact.get("confidence_threshold", 0)),
        }
    except FileNotFoundError:
        return None
    except Exception:
        logger.exception("Could not use expense grouping model")
        return None
