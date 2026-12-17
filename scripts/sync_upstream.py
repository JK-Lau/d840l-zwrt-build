#!/usr/bin/env python3
"""Sync the D840L build config to a chosen upstream release/tag, with a
fingerprint gate. Refuses to proceed when hardware-relevant upstream files
changed, unless --force is given (meaning a human reviewed the change).
"""
import argparse
import base64
import datetime
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

UPSTREAM = "Heroicus/ZWRT-G100S-17N3"
FP_PATH = "configs/upstream-fingerprint.json"
WF_PATH = ".github/workflows/build-d840l.yml"
DEFCONFIG = "configs/skyworth-sk-d840l-istoreos-25.12.defconfig"
README = "README.md"


def gh_api(path, token, method="GET", body=None):
    url = "https://api.github.com" + path
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "d840l-upstream-sync",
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
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw.strip() else {}


def get_blob(path, ref, token):
    enc = urllib.parse.quote(path, safe="/")
    obj = gh_api(f"/repos/{UPSTREAM}/contents/{enc}?ref={ref}", token)
    return obj.get("sha", ""), base64.b64decode(obj["content"]).decode("utf-8", errors="replace")


def resolve_ref(ref, token):
    tags = gh_api(f"/repos/{UPSTREAM}/tags?per_page=100", token)
    for t in tags:
        if t["name"] == ref:
            return t["name"], t["commit"]["sha"]
    if re.fullmatch(r"[0-9a-f]{7,40}", ref):
        c = gh_api(f"/repos/{UPSTREAM}/commits/{ref}", token)
        return ref, c["sha"]
    raise SystemExit(f"Cannot resolve ref '{ref}' as a tag or commit SHA")


def run(cmd, check=True):
    print("+ " + " ".join(cmd))
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


def replace_once(text, pattern, repl, label):
    new, n = re.subn(pattern, repl, text, count=1, flags=re.M)
    if n != 1:
        raise SystemExit(f"Expected exactly one match for {label}, got {n}")
    return new


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", required=True, help="Upstream tag (e.g. v3.0.5) or commit SHA")
    ap.add_argument("--force", action="store_true", help="Override fingerprint gate after manual review")
    args = ap.parse_args()

    token = os.environ.get("GH_TOKEN", "")
    if not token:
        raise SystemExit("GH_TOKEN is required")

    tag, sha = resolve_ref(args.ref, token)
    print(f"Target: {tag}  {sha}")

    fp = json.load(open(FP_PATH, encoding="utf-8"))

    # ---- fingerprint gate ----
    changed = []
    new_shas = {}
    for path, meta in fp["files"].items():
        blob, _ = get_blob(path, sha, token)
        new_shas[path] = blob
        same = blob == meta["sha"]
        print(f"  {'SAME    ' if same else 'CHANGED '} {path}")
        if not same:
            changed.append((path, meta["sha"], blob))

    _, defconfig_text = get_blob(
        "configs/g100s-17n3-istoreos-25.12.defconfig", sha, token)
    symbol_ok = bool(re.search(fp["device_symbol"]["pattern"], defconfig_text, re.M))
    print(f"  device symbol format: {'OK' if symbol_ok else 'CHANGED/UNKNOWN'}")

    if (changed or not symbol_ok) and not args.force:
        print("\n::error::Fingerprint gate blocked the sync. Hardware-relevant upstream files changed.")
        for path, old, new in changed:
            print(f"  {path}: {old[:12]} -> {new[:12]}")
        if not symbol_ok:
            print("  device selector symbol format changed or not found")
        print("Review the changes and re-run with force_sync=true only if D840L still applies.")
        return 3

    m = re.search(r'^CONFIG_VERSION_CODE="([^"]+)"', defconfig_text, re.M)
    version_code = m.group(1) if m else ""
    m2 = re.search(r'^CONFIG_VERSION_DIST="([^"]+)"', defconfig_text, re.M)
    version_dist = m2.group(1) if m2 else "iStoreOS"
    if not version_code:
        raise SystemExit("Could not read CONFIG_VERSION_CODE from upstream defconfig")
    display = version_code.replace("-", " ", 1)
    print(f"Version: {version_dist} / {version_code} ({display})")

    # ---- update fingerprint baseline ----
    today = datetime.date.today().isoformat()
    fp["verified_tag"] = tag
    fp["verified_sha"] = sha
    fp["verified_date"] = today
    for path, blob in new_shas.items():
        fp["files"][path]["sha"] = blob
    with open(FP_PATH, "w", encoding="utf-8") as f:
        json.dump(fp, f, ensure_ascii=False, indent=2)
        f.write("\n")

    # ---- update build workflow ----
    wf = open(WF_PATH, encoding="utf-8").read()
    wf = replace_once(wf, r"^  UPSTREAM_SHA: [0-9a-f]{40}$",
                      f"  UPSTREAM_SHA: {sha}", "UPSTREAM_SHA")
    wf = replace_once(wf, r"^    name: Build skyworth_sk-d840l on .*$",
                      f"    name: Build skyworth_sk-d840l on {display}", "job name")
    with open(WF_PATH, "w", encoding="utf-8") as f:
        f.write(wf)

    # ---- update D840L defconfig ----
    dc = open(DEFCONFIG, encoding="utf-8").read()
    if re.search(r'^CONFIG_VERSION_DIST=', dc, re.M):
        dc = replace_once(dc, r'^CONFIG_VERSION_DIST="[^"]*"$',
                          f'CONFIG_VERSION_DIST="{version_dist}"', "VERSION_DIST")
    else:
        dc = dc.replace("CONFIG_VERSIONOPT=y\n",
                        f"CONFIG_VERSIONOPT=y\nCONFIG_VERSION_DIST=\"{version_dist}\"\n", 1)
    dc = replace_once(dc, r'^CONFIG_VERSION_CODE="[^"]*"$',
                      f'CONFIG_VERSION_CODE="{version_code}"', "VERSION_CODE")
    with open(DEFCONFIG, "w", encoding="utf-8") as f:
        f.write(dc)

    # ---- update README ----
    old_fp = None
    # derive old display from git HEAD version of defconfig (already read into dc? no, use fp backup)
    # We saved fp before mutation only in memory via old values; reconstruct from git show.
    old_dc = run(["git", "show", f"HEAD:{DEFCONFIG}"]).stdout
    mo = re.search(r'^CONFIG_VERSION_CODE="([^"]+)"', old_dc, re.M)
    old_code = mo.group(1) if mo else ""
    old_display = old_code.replace("-", " ", 1)
    old_tag = json.loads(run(["git", "show", f"HEAD:{FP_PATH}"]).stdout)["verified_tag"]
    old_sha = json.loads(run(["git", "show", f"HEAD:{FP_PATH}"]).stdout)["verified_sha"]

    rd = open(README, encoding="utf-8").read()
    if old_display:
        rd = rd.replace(old_display, display)
    if old_code:
        rd = rd.replace(old_code, version_code)
    rd = rd.replace(old_tag, tag)
    rd = rd.replace(old_sha, sha)
    # replace the status callout block with a fresh sync note
    rd = re.sub(
        r"> \[!(?:NOTE|SUCCESS)\]\n(?:>.*\n?)+",
        f"> [!NOTE]\n> 已同步到上游最新源码 `{sha}`（{display}，{tag}），正在重新编译。"
        "指纹闸门已通过；产物尚未下载与实机验证，安装前请按「验证与安装」流程先用 initramfs TFTP 启动核对。\n",
        rd, count=1, flags=re.M,
    )
    with open(README, "w", encoding="utf-8") as f:
        f.write(rd)

    # ---- commit & push ----
    branch = os.environ.get("TARGET_BRANCH", "").strip()
    if not branch:
        branch = run(["git", "branch", "--show-current"]).stdout.strip()
    if not branch:
        raise SystemExit("TARGET_BRANCH env is required (detached HEAD)")
    run(["git", "config", "user.name", "d840l-upstream-sync"])
    run(["git", "config", "user.email", "d840l-upstream-sync@users.noreply.github.com"])
    run(["git", "add", FP_PATH, WF_PATH, DEFCONFIG, README])
    commit = run(["git", "commit", "-m", f"Sync upstream to {tag} ({version_code})"], check=False)
    if commit.returncode != 0 and "nothing to commit" not in commit.stdout:
        print(commit.stdout, commit.stderr)
        raise SystemExit("git commit failed")
    run(["git", "push", "origin", f"HEAD:{branch}"])
    print(f"Pushed to {branch}")

    # ---- trigger build ----
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    gh_api(f"/repos/{repo}/actions/workflows/build-d840l.yml/dispatches", token,
           method="POST", body={"ref": branch})
    print("Triggered build-d840l workflow")
    print(f"::notice::Synced to {tag} ({version_code}) and triggered build")
    return 0


if __name__ == "__main__":
    sys.exit(main())
