#!/usr/bin/env python3
"""Publish backlog to an explicitly selected private GitHub repository."""
import argparse
import json
import subprocess
from pathlib import Path

def gh(*args):
    return subprocess.check_output(["gh", *args], text=True)

def issue_body(item):
    done = set(item.get("done", []))
    box = lambda text: "- [x] " + text if text in done else "- [ ] " + text
    body = f"<!-- voxbridge:{item['id']} -->\n\n## Dependencies\n" + (", ".join(item["depends_on"]) or "None")
    body += "\n\n## Acceptance criteria\n" + "\n".join(box(a) for a in item["acceptance"])
    if item["notes"]:
        body += "\n\n" + item["notes"]
    return body

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, choices=["EroPerez/voxbridge-ai"])
    parser.add_argument("--update", action="store_true",
                        help="Refresh existing issues whose body drifted from docs/backlog.json")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    backlog = json.loads((Path(__file__).resolve().parents[1] / "docs/backlog.json").read_text())
    ids = {x["id"] for x in backlog}
    if len(ids) != len(backlog) or any(set(x["depends_on"]) - ids for x in backlog):
        raise SystemExit("Invalid backlog IDs/dependencies")
    if any(set(x.get("done", [])) - set(x["acceptance"]) for x in backlog):
        raise SystemExit("Invalid done acceptance criteria")
    repo = json.loads(gh("repo", "view", args.repo, "--json", "nameWithOwner,isPrivate"))
    if repo["nameWithOwner"].lower() != args.repo.lower() or not repo["isPrivate"]:
        raise SystemExit("Refusing to publish to another or non-private repository")
    pages = json.loads(gh("api", "--paginate", "--slurp", f"repos/{args.repo}/issues?state=all&per_page=100"))
    existing = [i for page in pages for i in page if "pull_request" not in i]
    for item in backlog:
        marker = f"<!-- voxbridge:{item['id']} -->"
        title = f"[{item['id']}] {item['title']}"
        body = issue_body(item)
        found = next((i for i in existing if marker in (i.get("body") or "")), None)
        if found is not None:
            if not args.update:
                print("SKIP", item["id"])
            elif (found.get("body") or "").strip() == body.strip():
                print("UP TO DATE", item["id"])
            elif args.dry_run:
                print("WOULD UPDATE", title)
            else:
                print(gh("issue", "edit", str(found["number"]), "--repo", args.repo, "--body", body).strip())
            continue
        if args.dry_run:
            print("WOULD CREATE", title)
        else:
            print(gh("issue", "create", "--repo", args.repo, "--title", title, "--body", body).strip())
if __name__ == "__main__":
    main()
