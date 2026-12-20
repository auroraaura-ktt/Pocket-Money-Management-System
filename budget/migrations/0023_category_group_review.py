from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("budget", "0022_passkeycredential"),
    ]

    operations = [
        migrations.CreateModel(
            name="CategoryGroupReview",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("category_name", models.CharField(max_length=100)),
                ("decision", models.CharField(choices=[("approved", "Approved"), ("rejected", "Rejected"), ("manual", "Manual")], max_length=12)),
                ("group_name", models.CharField(blank=True, max_length=100)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="category_group_reviews", to="budget.pocketuser")),
            ],
            options={
                "constraints": [models.UniqueConstraint(fields=("user", "category_name"), name="uq_user_category_group_review")],
            },
        ),
    ]
