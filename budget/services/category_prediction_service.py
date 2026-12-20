"""Predict an expense category from its note using the bundled ML artifact."""

import logging
import warnings
from functools import lru_cache

from django.conf import settings

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _load_artifact(path: str, modified_at: float):
    """Load once per worker; timestamp in cache key permits artifact updates."""
    import joblib

    # sklearn records its training version in the pickle and warns if the
    # deployment version differs. The deployment is pinned to the artifact's
    # training version; suppress noisy warnings from compatible patch installs.
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning, module="sklearn")
        return joblib.load(path)


def predict_expense_category(note: str) -> dict | None:
    """Return a confident model category and confidence, or None on no match."""
    note = (note or "").strip()
    if not note:
        return None

    path = settings.PMMS_ML_MODEL_PATH
    try:
        modified_at = path.stat().st_mtime
        artifact = _load_artifact(str(path), modified_at)
        vectorizer = artifact.get("vectorizer")
        classifier = artifact.get("model")
        if vectorizer is None or classifier is None:
            # Metadata-only artifacts still provide canonical category names,
            # but cannot classify free-form notes.
            return None
        confidence_threshold = float(artifact.get("confidence_threshold", 0))
        probabilities = classifier.predict_proba(vectorizer.transform([note]))[0]
        best_index = int(probabilities.argmax())
        confidence = float(probabilities[best_index]) * 100
        return {
            "category": str(classifier.classes_[best_index]),
            "confidence": round(confidence, 1),
            "is_confident": confidence >= confidence_threshold,
        }
    except FileNotFoundError:
        logger.warning("Expense category model not found at %s", path)
    except (KeyError, OSError, TypeError, ValueError, ImportError):
        logger.exception("Could not load or use expense category model at %s", path)
    except Exception:
        logger.exception("Expense category prediction failed")
    return None
