#!/usr/bin/env python3
"""Check upstream for a newer release tag and compare D840L compatibility fingerprints.

Read-only: it never modifies files or triggers builds. Prints a JSON summary to
$GITHUB_OUTPUT (or stdout when run locally) so the calling workflow can decide
whether to open an issue.
"""
import base64
import json
import os
import re
import sys
import urllib.parse
import urllib.request

UPSTREAM = "Heroicus/ZWRT-G100S-17N3"
FP_PATH = "configs/upstream-fingerprint.json"


def gh_api(path, token, method="GET", body=None):
    url = "https://api.github.com" + path
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "d840l-upstream-check",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_blob_sha(path, ref, token):
    enc = urllib.parse.quote(path, safe="/")
    obj = gh_api(f"/repos/{UPSTREAM}/contents/{enc}?ref={ref}", token)
    return obj.get("sha", "")


def version_key(tag):
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", tag)
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def main():
    token = os.environ.get("GH_TOKEN", "")
    fp = json.load(open(FP_PATH, encoding="utf-8"))
    cur_tag = fp["verified_tag"]

    tags = gh_api(f"/repos/{UPSTREAM}/tags?per_page=50", token)
    if not tags:
        print("No tags found", file=sys.stderr)
        return 2

    latest = max(tags, key=lambda t: version_key(t["name"]))
    latest_tag = latest["name"]
    latest_sha = latest["commit"]["sha"]

    print(f"current verified: {cur_tag}")
    print(f"latest upstream:  {latest_tag}  {latest_sha}")

    new_available = version_key(latest_tag) > version_key(cur_tag)
    result = {
        "current_tag": cur_tag,
        "latest_tag": latest_tag,
        "latest_sha": latest_sha,
        "new_available": new_available,
        "fingerprints": {},
        "symbol_ok": None,
        "verdict": "up_to_date",
    }

    if new_available:
        changed = []
        for path, meta in fp["files"].items():
            new_sha = get_blob_sha(path, latest_sha, token)
            same = new_sha == meta["sha"]
            result["fingerprints"][path] = {
                "baseline": meta["sha"],
                "latest": new_sha,
                "unchanged": same,
                "why": meta["why"],
            }
            print(f"  {'SAME    ' if same else 'CHANGED '} {path}")
            if not same:
                changed.append(path)

        # device selector symbol format
        defc = gh_api(
            f"/repos/{UPSTREAM}/contents/configs/g100s-17n3-istoreos-25.12.defconfig?ref={latest_sha}",
            token,
        )
        content = base64.b64decode(defc["content"]).decode("utf-8", errors="replace")
        pattern = fp["device_symbol"]["pattern"]
        result["symbol_ok"] = bool(re.search(pattern, content, re.M))
        m = re.search(r'^CONFIG_VERSION_CODE="([^"]+)"', content, re.M)
        result["version_code"] = m.group(1) if m else "(unknown)"
        m2 = re.search(r'^CONFIG_VERSION_DIST="([^"]+)"', content, re.M)
        result["version_dist"] = m2.group(1) if m2 else "(unknown)"
        print(f"  device symbol format: {'OK' if result['symbol_ok'] else 'CHANGED - manual review'}")
        print(f"  version code: {result['version_code']}")

        result["verdict"] = (
            "safe_to_sync" if not changed and result["symbol_ok"] else "needs_review"
        )
        print(f"VERDICT: {result['verdict']}")
        if changed:
            print("  changed files:", ", ".join(changed))

    out = os.environ.get("GITHUB_OUTPUT")
    line = json.dumps(result, ensure_ascii=False)
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"result={line}\n")
    else:
        print("RESULT_JSON=" + line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
