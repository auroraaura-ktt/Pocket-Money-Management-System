"""Train a category-to-group model from explicit group labels."""

import csv

import joblib
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression


class Command(BaseCommand):
    help = "Train category-to-group ML from grouping_training.csv"

    def add_arguments(self, parser):
        parser.add_argument("--training-file", default="grouping_training.csv")

    def handle(self, *args, **options):
        path = settings.BASE_DIR / options["training_file"]
        try:
            with path.open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
        except OSError as exc:
            raise CommandError(f"Cannot read {path}: {exc}") from exc
        if not rows or not {"category", "group"}.issubset(rows[0]):
            raise CommandError("CSV needs category,group columns and labeled rows.")
        categories, groups = [], []
        for row in rows:
            category, group = row["category"].strip(), row["group"].strip()
            if not category or not group:
                raise CommandError("Every row needs a category and group label.")
            categories.append(category)
            groups.append(group)
        if len(set(groups)) < 2:
            raise CommandError("At least two distinct group labels are required.")
        vectorizer = TfidfVectorizer(analyzer="char", ngram_range=(2, 5), lowercase=True, sublinear_tf=True)
        features = vectorizer.fit_transform(categories)
        model = LogisticRegression(class_weight="balanced", max_iter=2000, random_state=42)
        model.fit(features, groups)
        joblib.dump({"vectorizer": vectorizer, "model": model}, settings.PMMS_GROUPING_MODEL_PATH)
        self.stdout.write(self.style.SUCCESS(
            f"Trained {len(categories)} category labels across {len(set(groups))} groups; saved {settings.PMMS_GROUPING_MODEL_PATH}"
        ))
