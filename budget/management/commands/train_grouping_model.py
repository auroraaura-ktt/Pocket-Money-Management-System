"""Audit labeled grouping data, evaluate a candidate, and save it separately."""

import csv
import json
from collections import Counter
from datetime import datetime, timezone

import joblib
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.utils import ProgrammingError, OperationalError
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, balanced_accuracy_score, classification_report
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import make_pipeline


class Command(BaseCommand):
    help = "Inspect, train, and evaluate a candidate PMMS category grouping model"

    def add_arguments(self, parser):
        parser.add_argument("--training-file", default="grouping_training.csv")
        parser.add_argument("--report-file", default="grouping_model_evaluation.json")
        parser.add_argument("--candidate-file", default=str(settings.BASE_DIR / "pmms_grouping_candidate.pkl"))
        parser.add_argument("--threshold", type=float, default=settings.PMMS_GROUPING_CONFIDENCE_THRESHOLD)
        parser.add_argument("--feedback", action="store_true", help="Include explicitly confirmed, opted-in feedback rows")

    def handle(self, *args, **options):
        path = __import__("pathlib").Path(options["training_file"])
        if not path.is_absolute():
            path = settings.BASE_DIR / path
        try:
            with path.open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
        except OSError as exc:
            raise CommandError(f"Cannot read {path}: {exc}") from exc
        required = {"category", "group"}
        if not rows or not required.issubset(rows[0]):
            raise CommandError("CSV needs category,group columns and labeled rows.")

        artifact = joblib.load(settings.PMMS_GROUPING_MODEL_PATH)
        approved = artifact.get("category_mapping", {})
        seen = {}
        categories, labels, sources = [], [], []
        for row in rows:
            category, group = row["category"].strip(), row["group"].strip()
            if not category or not group:
                raise CommandError("Every training row needs category and group labels.")
            key = category.casefold()
            if key in seen and seen[key] != group:
                raise CommandError(f"Conflicting labels for category {category!r}.")
            if key in seen:
                continue
            seen[key] = group
            categories.append(category)
            labels.append(group)
            sources.append(row.get("label_source", "explicit_labeled_data"))

        if options["feedback"]:
            from budget.models import CategoryGroupFeedback
            try:
                feedback_rows = list(CategoryGroupFeedback.objects.filter(
                    user__ai_learning_enabled=True
                ).order_by("created_at", "pk"))
            except (ProgrammingError, OperationalError):
                feedback_rows = []
                self.stderr.write("Feedback table unavailable; using CSV labels only.")
            for row in feedback_rows:
                key = row.category_name.casefold()
                # Existing approved labels are immutable in training input.
                if key in {name.casefold() for name in approved}:
                    continue
                if key in seen:
                    continue
                seen[key] = row.group_name
                categories.append(row.category_name)
                labels.append(row.group_name)
                sources.append("opted_in_confirmed_feedback")
        else:
            from budget.models import CategoryGroupFeedback
            try:
                feedback = list(CategoryGroupFeedback.objects.filter(
                    user__ai_learning_enabled=True
                ).order_by("created_at", "pk"))
            except (ProgrammingError, OperationalError):
                feedback = []
                self.stderr.write("Feedback table unavailable; exporting an empty feedback file.")
            path = settings.BASE_DIR / "grouping_feedback.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["category", "group", "side", "confirmed_text", "created_at"])
                for row in feedback:
                    writer.writerow([row.category_name, row.group_name, row.side, row.confirmed_text, row.created_at.isoformat()])

        distribution = Counter(labels)
        if len(set(labels)) < 2:
            raise CommandError("At least two distinct group labels are required.")
        if any(approved.get(name) != group for name, group in zip(categories, labels) if name in approved):
            raise CommandError("Training data attempts to change an approved mapping.")

        pipeline = make_pipeline(
            TfidfVectorizer(analyzer="char", ngram_range=(2, 5), lowercase=True, sublinear_tf=True),
            LogisticRegression(class_weight="balanced", max_iter=3000, random_state=42),
        )
        counts = Counter(labels)
        cv_result = {"folds": 0, "accuracy": None, "balanced_accuracy": None, "classification_report": None}
        eligible = [label for label, count in counts.items() if count >= 2]
        if eligible and len(eligible) >= 2:
            indices = [i for i, label in enumerate(labels) if label in eligible]
            x_cv = [categories[i] for i in indices]
            y_cv = [labels[i] for i in indices]
            n_splits = min(5, min(Counter(y_cv).values()))
            if n_splits >= 2:
                cv = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=42)
                predicted = cross_val_predict(pipeline, x_cv, y_cv, cv=cv)
                cv_result = {
                    "folds": n_splits,
                    "evaluated_rows": len(y_cv),
                    "excluded_singleton_class_rows": len(labels) - len(y_cv),
                    "accuracy": accuracy_score(y_cv, predicted),
                    "balanced_accuracy": balanced_accuracy_score(y_cv, predicted),
                    "classification_report": classification_report(y_cv, predicted, output_dict=True, zero_division=0),
                }

        pipeline.fit(categories, labels)
        threshold = float(options["threshold"])
        if not 0 <= threshold <= 1:
            raise CommandError("Threshold must be from 0 to 1.")
        candidate = {
            "model_name": "PMMS Category Grouping Classifier",
            "version": "candidate-1.0",
            "trained_at": datetime.now(timezone.utc).isoformat(),
            "vectorizer": pipeline.steps[0][1],
            "model": pipeline.steps[1][1],
            "category_mapping": approved,
            "label_mappings": {str(i): label for i, label in enumerate(sorted(set(labels)))},
            "confidence_threshold": threshold,
            "requires_review_for_ml": True,
            "training_rows": len(categories),
            "training_sources": dict(Counter(sources)),
        }
        unseen_examples = ["New restaurant lunch", "New bus fare", "New internet subscription", "xyzqv unknown category"]
        unseen_results = []
        for category in unseen_examples:
            probabilities = pipeline.predict_proba([category])[0]
            best = int(probabilities.argmax())
            unseen_results.append({
                "category": category,
                "suggested_group": str(pipeline.classes_[best]),
                "confidence": float(probabilities[best]),
                "method": "ml",
                "review_status": "needs_review",
                "confidence_threshold_met": bool(probabilities[best] >= threshold),
            })
        report = {
            "artifact_version": candidate["version"],
            "approved_mapping_count": len(approved),
            "training_rows": len(categories),
            "group_distribution": dict(sorted(distribution.items())),
            "singleton_groups": sorted(label for label, count in distribution.items() if count == 1),
            "duplicate_casefold_categories_removed": len(rows) - len(seen),
            "cross_validation": cv_result,
            "threshold": threshold,
            "ml_predictions_require_review": True,
            "exact_mapping_regression": {"tested": len(approved), "passed": sum(1 for category, group in approved.items() if approved[category] == group)},
            "unseen_category_examples": unseen_results,
            "candidate_path": options["candidate_file"],
            "limitations": ["Singleton classes cannot be evaluated by stratified cross-validation.", "All ML predictions remain suggestions requiring user review."],
        }
        report_path = __import__("pathlib").Path(options["report_file"])
        if not report_path.is_absolute():
            report_path = settings.BASE_DIR / report_path
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        joblib.dump(candidate, options["candidate_file"])
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
        self.stdout.write(self.style.SUCCESS(f"Candidate saved to {options['candidate_file']}; evaluation saved to {report_path}"))
