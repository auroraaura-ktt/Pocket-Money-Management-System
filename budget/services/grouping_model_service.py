"""Predict explicit category group labels using the trained ML model."""

import logging
import warnings
from functools import lru_cache

from django.conf import settings
from budget.services.matching_service import day_range, normalized_phrase

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _load_model(path: str, modified_at: float):
    import joblib

    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning, module="sklearn")
        return joblib.load(path)


def predict_category_group(category: str, note: str = "") -> dict | None:
    """Use immutable approved mappings, then a candidate classifier for suggestions."""
    text = " ".join(part.strip() for part in (category or "", note or "") if part.strip())
    if not text:
        return None
    try:
        path = settings.PMMS_GROUPING_MODEL_PATH
        candidate = _load_model(str(path), path.stat().st_mtime)
        mapping = candidate.get("category_mapping", {})
        if not mapping:
            # V15 carries the approved labels as trained examples rather than
            # a separate category_mapping field.
            import csv

            training_path = settings.BASE_DIR / "grouping_training.csv"
            with training_path.open(encoding="utf-8-sig", newline="") as handle:
                mapping = {
                    row["category"].strip(): row["group"].strip()
                    for row in csv.DictReader(handle)
                    if row.get("approved", "").strip().casefold() == "true"
                    and row.get("category", "").strip()
                    and row.get("group", "").strip()
                }
        if mapping:
            for known_category, group in mapping.items():
                if str(known_category).strip().casefold() == str(category).strip().casefold():
                    return {"group": str(group), "confidence": 1.0, "is_confident": True, "method": "exact", "review_status": "approved"}
            # Period categories often vary only in punctuation or singular/plural
            # wording (for example, "Day (16-20)" and approved "Days 16-20").
            category_range = day_range(category)
            if category_range:
                equivalent_groups = {
                    str(group)
                    for known_category, group in mapping.items()
                    if day_range(known_category) == category_range
                }
                if len(equivalent_groups) == 1:
                    return {
                        "group": equivalent_groups.pop(),
                        "confidence": 1.0,
                        "is_confident": True,
                        "method": "normalized_exact",
                        "review_status": "approved",
                    }
            normalized_category = normalized_phrase(category)
            normalized_groups = {
                str(group)
                for known_category, group in mapping.items()
                if normalized_phrase(known_category) == normalized_category
            }
            if len(normalized_groups) == 1:
                return {
                    "group": normalized_groups.pop(),
                    "confidence": 1.0,
                    "is_confident": True,
                    "method": "normalized_exact",
                    "review_status": "approved",
                }
        for known_category, group in mapping.items():
            if str(known_category).strip().casefold() == str(category).strip().casefold():
                return {"group": str(group), "confidence": 1.0, "is_confident": True, "method": "exact", "review_status": "approved"}
        model = candidate.get("model")
        vectorizer = candidate.get("vectorizer")
        if model is None:
            return None
        if vectorizer is not None:
            probabilities = model.predict_proba(vectorizer.transform([text]))[0]
        else:
            # V15 packages preprocessing and classifier in one sklearn Pipeline.
            probabilities = model.predict_proba([text])[0]
        best_index = int(probabilities.argmax())
        confidence = float(probabilities[best_index])
        classes = getattr(model, "classes_", None)
        if classes is None and hasattr(model, "named_steps"):
            classes = model.named_steps["logisticregression"].classes_
        group = str(classes[best_index])
        threshold = float(candidate.get("confidence_threshold", settings.PMMS_GROUPING_CONFIDENCE_THRESHOLD))
        return {
            "group": group,
            "confidence": confidence,
            "is_confident": confidence >= threshold,
            "method": "ml",
            "review_status": "auto_grouped" if confidence >= threshold else "needs_review",
        }
    except FileNotFoundError:
        return None
    except Exception:
        logger.exception("Could not use expense grouping model")
        return None
