import uuid

from django.conf import settings
from django.db import migrations, models
import django.core.validators
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("catalog", "0104_compilation_refresh_backoff")]

    operations = [
        migrations.CreateModel(
            name="ClaimBenchmarkAnnotation",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("expected_relation", models.CharField(choices=[("direct", "直接回应"), ("support", "支持"), ("oppose", "相斥"), ("qualify", "限定"), ("critique", "批评"), ("extend", "延伸"), ("reframe", "重构问题")], max_length=20)),
                ("expected_attribution", models.CharField(choices=[("author_claim", "作者主张"), ("quoted_claim", "引述主张"), ("reported_claim", "转述主张"), ("criticized_claim", "被批评主张"), ("historical_description", "历史描述"), ("uncertain", "归因不确定")], default="uncertain", max_length=32)),
                ("relevance", models.PositiveSmallIntegerField(default=2, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(3)])),
                ("locator_verified", models.BooleanField(default=False)),
                ("notes", models.TextField(blank=True)),
                ("status", models.CharField(choices=[("submitted", "已提交"), ("withdrawn", "已撤回")], db_index=True, default="submitted", max_length=16)),
                ("evidence_span", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="claim_annotations", to="catalog.evidencespan")),
                ("query", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="claim_annotations", to="catalog.searchevaluationquery")),
                ("reviewer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="claim_benchmark_annotations", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "indexes": [models.Index(fields=["query", "status"], name="catalog_cla_query_2f5777_idx")],
                "constraints": [models.UniqueConstraint(fields=("query", "evidence_span", "reviewer"), name="unique_claim_benchmark_annotation")],
            },
        )
    ]
