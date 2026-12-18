#!/usr/bin/env python3
"""Publish backlog to an explicitly selected private GitHub repository."""
import argparse
import json
import subprocess
from pathlib import Path

def gh(*args):
    return subprocess.check_output(["gh", *args], text=True)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, choices=["EroPerez/voxbridge-ai"])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    backlog = json.loads((Path(__file__).resolve().parents[1] / "docs/backlog.json").read_text())
    ids = {x["id"] for x in backlog}
    if len(ids) != len(backlog) or any(set(x["depends_on"]) - ids for x in backlog):
        raise SystemExit("Invalid backlog IDs/dependencies")
    repo = json.loads(gh("repo", "view", args.repo, "--json", "nameWithOwner,isPrivate"))
    if repo["nameWithOwner"].lower() != args.repo.lower() or not repo["isPrivate"]:
        raise SystemExit("Refusing to publish to another or non-private repository")
    pages = json.loads(gh("api", "--paginate", "--slurp", f"repos/{args.repo}/issues?state=all&per_page=100"))
    existing = [i for page in pages for i in page if "pull_request" not in i]
    for item in backlog:
        marker = f"<!-- voxbridge:{item['id']} -->"
        if any(marker in (i.get("body") or "") for i in existing):
            print("SKIP", item["id"])
            continue
        title = f"[{item['id']}] {item['title']}"
        body = marker + "\n\n## Dependencies\n" + (", ".join(item["depends_on"]) or "None")
        body += "\n\n## Acceptance criteria\n" + "\n".join("- [ ] " + a for a in item["acceptance"])
        if item["notes"]:
            body += "\n\n" + item["notes"]
        if args.dry_run:
            print("WOULD CREATE", title)
        else:
            print(gh("issue", "create", "--repo", args.repo, "--title", title, "--body", body).strip())
if __name__ == "__main__":
    main()
