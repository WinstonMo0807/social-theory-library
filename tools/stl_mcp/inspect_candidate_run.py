"""Inspect persisted model/semantic receipts in the explicit candidate DB."""
import argparse
import json
import os
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--actor-id", required=True, help="集成方提供的可信候选审核账号；不是模型参数")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "api"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.conf import settings
    expected_db = os.environ.get("STL_CANDIDATE_DB_NAME") or ("stl_candidate" if os.environ.get("STL_CANDIDATE") == "mac-intelligence-20261117" else None)
    if (not getattr(settings, "MAC_INTELLIGENCE_ENABLED", False) or not expected_db
            or str(settings.DATABASES["default"]["NAME"]) != expected_db):
        raise ValueError("仅允许显式指定的独立候选数据库。")
    from django.contrib.auth import get_user_model
    from catalog.services.intelligence_evaluation import inspect_run
    actor = get_user_model().objects.get(pk=args.actor_id)
    report = inspect_run(args.run_id, actor)
    with Path(args.output).open("x", encoding="utf-8") as target:
        json.dump(report, target, ensure_ascii=False, indent=2, default=str)
    print(json.dumps({"social_stage_present": report["social_stage_present"],
        "model_calls_recorded": report["model_calls_recorded"], "quality_accepted": False}))


if __name__ == "__main__":
    main()
