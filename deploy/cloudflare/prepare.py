"""Prepare two independent Workers outside the checkout. Does not publish routes or provision storage."""
import argparse
import json
from pathlib import Path
import shutil
from static import prepare


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("client", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--bucket", required=True)
    # The zone route API has a separate quota fail-open flag. Never let a script
    # deployment silently turn that flag off or capture the welcome page.
    args = parser.parse_args()
    config = {"compatibility_date":"2026-05-22", "preview_urls":False,"observability":{"enabled":False}}
    library = {**config, "main":"library.mjs","name":"stl-library","workers_dev":False,
               "r2_buckets":[{"binding":"PRIVATE","bucket_name":args.bucket}],
               "assets":{"directory":"./public","binding":"ASSETS","html_handling":"none",
                         "not_found_handling":"none","run_worker_first":False}}
    routes = [{"pattern":"books.winstonmo.com"+p,"script":library["name"],"request_limit_fail_open":True}
              for p in ["/assets/admin-*","/assets/curation-*","/assets/workflow-*",
                        "/api/distribution/assets/edge-v1/*"]]
    assistant = {**config, "main":"intelligent.mjs","name":"stl-intelligent","workers_dev":True,
                 "ai":{"binding":"AI"}}
    for cfg in [library,assistant]:
        target=args.out/cfg["name"]
        target.mkdir(mode=0o700,parents=True,exist_ok=False)
        shutil.copyfile(Path(__file__).parent/cfg["main"],target/cfg["main"])
        (target/"wrangler.json").write_text(json.dumps(cfg,indent=2))
    (args.out/"zone-routes.json").write_text(json.dumps(routes,indent=2))
    prepare(args.client,args.out/"stl-library/public")


if __name__ == "__main__":
    main()
