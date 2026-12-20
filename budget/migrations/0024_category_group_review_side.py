from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("budget", "0023_category_group_review")]

    operations = [
        migrations.RemoveConstraint(
            model_name="categorygroupreview",
            name="uq_user_category_group_review",
        ),
        migrations.AddField(
            model_name="categorygroupreview",
            name="side",
            field=models.CharField(choices=[("budget", "Budget"), ("actual", "Actual")], default="actual", max_length=10),
        ),
        migrations.AddConstraint(
            model_name="categorygroupreview",
            constraint=models.UniqueConstraint(fields=("user", "side", "category_name"), name="uq_user_side_category_group_review"),
        ),
    ]
