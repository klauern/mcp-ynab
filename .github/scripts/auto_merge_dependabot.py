#!/usr/bin/env python3
"""Fail-closed policy gate for Dependabot uv patch PRs."""

import base64
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import tomllib

API = "https://api.github.com"
VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
HTTP_TIMEOUT = 20


def api(path, *, method="GET", body=None):
    request = urllib.request.Request(
        API + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
        return json.load(response) if response.status != 204 else None


def lock_at(sha):
    result = api(f"/repos/{os.environ['GITHUB_REPOSITORY']}/contents/uv.lock?ref={sha}")
    return tomllib.loads(base64.b64decode(result["content"]).decode())


def valid_upgrade(base, head):
    if set(base) != set(head) or "package" not in base:
        return False
    if {key: value for key, value in base.items() if key != "package"} != {
        key: value for key, value in head.items() if key != "package"
    }:
        return False
    old, new = list(base["package"]), list(head["package"])
    for record in old[:]:
        if record in new:
            old.remove(record)
            new.remove(record)
    if len(old) != 1 or len(new) != 1:
        return False
    before, after = old[0], new[0]
    if before.get("name") != after.get("name") or set(before) != set(after):
        return False
    if before.get("source", {}).get("registry") != "https://pypi.org/simple":
        return False
    artifacts = {"sdist", "wheels"}
    if any(before[key] != after[key] for key in before if key not in {"version", *artifacts}):
        return False
    for record in (before, after):
        files = ([record["sdist"]] if record.get("sdist") else []) + record.get("wheels", [])
        for file in files:
            parsed = urllib.parse.urlparse(file.get("url", ""))
            if parsed.scheme != "https" or parsed.hostname != "files.pythonhosted.org":
                return False
    old_version = VERSION.fullmatch(before.get("version", ""))
    new_version = VERSION.fullmatch(after.get("version", ""))
    return bool(
        old_version
        and new_version
        and int(old_version[1]) > 0
        and old_version[1] == new_version[1]
        and old_version[2] == new_version[2]
        and int(new_version[3]) > int(old_version[3])
    )


def main():
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as event_file:
        event = json.load(event_file)
    run = event.get("workflow_run", {})
    repo = os.environ["GITHUB_REPOSITORY"]
    if event.get("repository", {}).get("full_name") != repo:
        return
    if run.get("path") != ".github/workflows/ci.yml":
        return
    if run.get("event") != "pull_request" or run.get("conclusion") != "success":
        return
    head_repo = run.get("head_repository") or {}
    branch, sha = run.get("head_branch", ""), run.get("head_sha", "")
    if head_repo.get("full_name") != repo or not re.fullmatch(r"dependabot/uv/.+", branch):
        return
    if (run.get("actor") or {}).get("login") != "dependabot[bot]":
        return

    owner = repo.split("/")[0]
    query = urllib.parse.urlencode({"state": "open", "head": f"{owner}:{branch}", "base": "main"})
    prs = api(f"/repos/{repo}/pulls?{query}")
    if len(prs) != 1:
        return
    pr = prs[0]
    if (
        pr.get("user", {}).get("login") != "dependabot[bot]"
        or pr.get("draft")
        or pr.get("base", {}).get("ref") != "main"
        or pr.get("head", {}).get("repo", {}).get("full_name") != repo
        or pr.get("head", {}).get("ref") != branch
        or pr.get("head", {}).get("sha") != sha
    ):
        return
    # CI tests the PR merge ref. If main is already an ancestor, its tree is the head tree.
    if api(f"/repos/{repo}/compare/{pr['base']['sha']}...{sha}").get("behind_by") != 0:
        return
    files = api(f"/repos/{repo}/pulls/{pr['number']}/files?per_page=100")
    if (
        len(files) != 1
        or files[0].get("filename") != "uv.lock"
        or files[0].get("status") != "modified"
    ):
        return
    if not valid_upgrade(lock_at(pr["base"]["sha"]), lock_at(sha)):
        return
    if api(f"/repos/{repo}/git/ref/heads/main")["object"]["sha"] != pr["base"]["sha"]:
        return
    result = api(
        f"/repos/{repo}/pulls/{pr['number']}/merge",
        method="PUT",
        body={"sha": sha, "merge_method": "squash"},
    )
    if not result or result.get("merged") is not True:
        raise RuntimeError("GitHub did not merge the Dependabot PR.")
    print(f"Squash-merged Dependabot PR #{pr['number']}.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Dependabot auto-merge gate failed closed: {exc}", file=sys.stderr)
        sys.exit(1)
