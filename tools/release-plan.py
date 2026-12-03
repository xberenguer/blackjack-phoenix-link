#!/usr/bin/env python3
"""Resolve published game sources and prevent stale StickS3 bundle releases."""

import argparse
import base64
import hashlib
import io
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path


BUNDLE = "xberenguer/blackjack-phoenix-link"
BUNDLE_BUILD_PATHS = (
    "overlays", ":(exclude)overlays/README.md", "tools",
    "media/selector.png", ".github/workflows/rebuild.yml",
)
COMPONENTS = {
    "phoenix": ("xberenguer/phoenix-link-confucius-say", "firmware"),
    "blackjack": ("xberenguer/blackjack-trainer", "native"),
}
TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z")
COMMIT = re.compile(r"[0-9a-f]{40}\Z")
FLASH_BYTES = 0x800000


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def tag_version(tag):
    match = TAG.fullmatch(tag)
    require(match is not None, f"Unsupported stable version {tag}")
    return tuple(int(field) for field in match.groups())


def next_bundle_tag(tags):
    major, minor, patch = max(tag_version(tag) for tag in tags if TAG.fullmatch(tag))
    return f"v{major}.{minor}.{patch + 1}"


class GitHub:
    def get(self, repository, endpoint):
        token = os.environ.get("GH_TOKEN")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "sticks3-bundle"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        url = f"https://api.github.com/repos/{repository}/{endpoint}"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if token and error.code in (403, 404) and repository != BUNDLE:
                # The bundle's repository token may lack cross-repository Checks access.
                headers.pop("Authorization")
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
                    return json.load(response)
            raise

    def pages(self, repository, endpoint):
        page = 1
        while True:
            rows = self.get(repository, f"{endpoint}?per_page=100&page={page}")
            yield from rows
            if len(rows) < 100:
                return
            page += 1

    def asset(self, repository, release, name, cap):
        url = f"https://github.com/{repository}/releases/download/{release['tag_name']}/{name}"
        matches = [asset for asset in release["assets"] if asset["name"] == name]
        require(len(matches) == 1 and matches[0]["browser_download_url"] == url, f"Missing published asset {name}")
        asset = matches[0]
        require(asset["state"] == "uploaded" and 0 < asset["size"] <= cap, f"Invalid size for {name}")
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "sticks3-bundle"}), timeout=60) as response:
            data = response.read(cap + 1)
        require(len(data) == asset["size"], f"Published size differs for {name}")
        actual = "sha256:" + hashlib.sha256(data).hexdigest()
        require(asset.get("digest") in (None, actual), f"Published digest differs for {name}")
        return data


def stable_release(github, repository):
    release = github.get(repository, "releases/latest")
    tag = release["tag_name"]
    tag_version(tag)
    require(release["draft"] is False and release["prerelease"] is False and release["published_at"]
            and type(release["id"]) is int and release["id"] > 0
            and release["html_url"] == f"https://github.com/{repository}/releases/tag/{tag}",
            f"{repository} latest release is not a published stable tag")
    return release


def tag_commit(github, repository, tag):
    obj = github.get(repository, "git/ref/tags/" + urllib.parse.quote(tag, safe=""))["object"]
    for _ in range(5):
        require(COMMIT.fullmatch(obj["sha"]), f"Invalid source object for {repository} {tag}")
        if obj["type"] == "commit":
            return obj["sha"]
        require(obj["type"] == "tag", f"{repository} {tag} points to an unsupported object")
        obj = github.get(repository, "git/tags/" + obj["sha"])["object"]
    raise ValueError(f"{repository} {tag} does not resolve to a commit")


def require_check(github, source, check, wait=0):
    repo, commit = source["repository"], source["commit"]
    endpoint = f"commits/{commit}/check-runs?check_name={check}&filter=all&per_page=100"
    deadline = time.monotonic() + wait
    while True:
        runs = github.get(repo, endpoint)["check_runs"]
        matching = [run for run in runs if run["name"] == check and run["head_sha"] == commit
                    and (run.get("app") or {}).get("slug") == "github-actions"]
        if matching:
            last = max(matching, key=lambda run: run["id"])
            if last["status"] == "completed":
                require(last["conclusion"] == "success", f"{repo} {source['tag']} failed its {check} check")
                return
        require(time.monotonic() < deadline, f"{repo} {source['tag']} has no successful {check} check")
        time.sleep(15)


def published_sources(github, wait=0):
    sources = {}
    for game, (repository, check) in COMPONENTS.items():
        release = stable_release(github, repository)
        tag = release["tag_name"]
        commit = tag_commit(github, repository, tag)
        target = release.get("target_commitish", "")
        require(not COMMIT.fullmatch(target) or target == commit, f"{repository} {tag} no longer points to the published commit")
        if game == "blackjack":
            receipt = json.loads(github.asset(repository, release, "flasher-release.json", 16384))
            require(receipt.get("project") == "blackjack" and receipt.get("repository") == repository
                    and receipt.get("tag") == tag and receipt.get("commit") == commit,
                    "Blackjack release receipt does not match the published source commit")
        else:
            receipt = github.asset(repository, release, "RELEASE.json", 16384)
            pinned = github.get(repository, f"contents/RELEASE.json?ref={commit}")
            require(pinned.get("type") == "file" and pinned.get("encoding") == "base64"
                    and pinned.get("size") == len(receipt) and base64.b64decode(pinned["content"]) == receipt
                    and json.loads(receipt).get("version") == tag[1:],
                    "Phoenix Link release receipt does not match the published source commit")
        source = {"repository": repository, "tag": tag, "commit": commit, "release_id": release["id"]}
        require_check(github, source, check, wait)
        sources[game] = source
    return sources


def last_bundle(github, release):
    tag = release["tag_name"]
    name = f"sticks3-dual-boot-{tag}.zip"
    data = github.asset(BUNDLE, release, name, FLASH_BYTES)
    checksum = github.asset(BUNDLE, release, "SHA256SUMS", 4096).decode()
    require(checksum.strip() == f"{hashlib.sha256(data).hexdigest()}  {name}", "Previous bundle's release checksum differs")
    with zipfile.ZipFile(io.BytesIO(data)) as bundle:
        entries = [row for row in bundle.infolist() if row.filename == "manifest.json"]
        require(len(entries) == 1 and 0 < entries[0].file_size <= 16384, "Previous bundle has an invalid manifest")
        manifest = json.loads(bundle.read(entries[0]))
    require(manifest["version"] == tag[1:] and manifest["product"] == "Blackjack + Phoenix Link", "Previous bundle release version differs")
    return manifest


def same_components(previous, current):
    if "sources" in previous:
        return previous["sources"]["components"] == current
    # The original reviewed release predates source receipts. Match just that published pair.
    require(previous["version"] == "0.1.0", "Previous bundle lacks source provenance")
    files = {game["file"]: game["base_version"] for game in previous["games"]}
    return files == {"launcher-phoenix.bin": current["phoenix"]["tag"][1:], "blackjack.bin": current["blackjack"]["tag"][1:]}


def bundle_inputs_changed(previous, current, directory=None):
    require(COMMIT.fullmatch(previous) and COMMIT.fullmatch(current), "Invalid bundle build revision")
    if previous == current:
        return False
    directory = directory or Path(__file__).resolve().parents[1]
    result = subprocess.run(["git", "-C", directory, "diff", "--quiet", previous, current, "--",
                             *BUNDLE_BUILD_PATHS], capture_output=True, text=True)
    require(result.returncode in (0, 1), "Could not compare the published and current bundle build inputs")
    return result.returncode == 1


def resolve(github, commit, force=False, wait=0, build_changed=bundle_inputs_changed):
    require(COMMIT.fullmatch(commit), "Invalid bundle checkout commit")
    relevant = published_sources(github, wait)
    previous = stable_release(github, BUNDLE)
    manifest = last_bundle(github, previous)
    unchanged = same_components(manifest, relevant)
    if unchanged and not force:
        previous_commit = (manifest["sources"]["bundle_commit"] if "sources" in manifest
                           else tag_commit(github, BUNDLE, previous["tag_name"]))
        unchanged = not build_changed(previous_commit, commit)
    known = {previous["tag_name"]}
    if force or not unchanged:
        known.update(row["name"] for row in github.pages(BUNDLE, "tags"))
        known.update(row["tag_name"] for row in github.pages(BUNDLE, "releases"))
    return {"build": force or not unchanged, "tag": next_bundle_tag(known),
            "previous_release": {"tag": previous["tag_name"], "id": previous["id"]},
            "provenance": {"bundle_commit": commit, "components": relevant}}


def guard(github, plan, commit):
    require(plan["build"] is True and commit == plan["provenance"]["bundle_commit"], "Bundle build checkout changed")
    release = stable_release(github, BUNDLE)
    require({"tag": release["tag_name"], "id": release["id"]} == plan["previous_release"], "Another bundle was published during this build")
    require(published_sources(github) == plan["provenance"]["components"], "An upstream release changed during this build")
    require(tag_version(plan["tag"]) > tag_version(release["tag_name"]), "Bundle versions must increase")


def check_checkouts(plan, phoenix, blackjack):
    for game, directory in {"phoenix": phoenix, "blackjack": blackjack}.items():
        component = plan["provenance"]["components"][game]
        def git(*args):
            return subprocess.check_output(["git", "-C", directory, *args], text=True).strip()
        require(git("rev-parse", "HEAD") == component["commit"] and not git("status", "--porcelain"),
                f"{game} checkout is not the clean, published source commit")


def emit(path, plan):
    values = {"build": str(plan["build"]).lower(), "tag": plan["tag"],
              **{f"{game}_commit": row["commit"] for game, row in plan["provenance"]["components"].items()}}
    if path:
        with open(path, "a") as out:
            for key, value in values.items():
                out.write(f"{key}={value}\n")
    for game, source in plan["provenance"]["components"].items():
        print(f"{game}: {source['tag']} at {source['commit']}")
    print("Candidate " + plan["tag"] if plan["build"] else "Latest bundle already matches both games and the build inputs.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("resolve")
    make.add_argument("--commit", required=True)
    make.add_argument("--force-build", action="store_true")
    make.add_argument("--wait", type=int, default=0)
    make.add_argument("--out", type=Path, required=True)
    recheck = commands.add_parser("guard")
    recheck.add_argument("plan", type=Path)
    recheck.add_argument("--commit", required=True)
    local = commands.add_parser("checkouts")
    local.add_argument("plan", type=Path)
    local.add_argument("phoenix")
    local.add_argument("blackjack")
    args = parser.parse_args()
    if args.command == "resolve":
        plan = resolve(GitHub(), args.commit, args.force_build, args.wait)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        (args.out / "provenance.json").write_text(json.dumps(plan["provenance"], indent=2) + "\n")
        emit(os.environ.get("GITHUB_OUTPUT"), plan)
    elif args.command == "guard":
        guard(GitHub(), json.loads(args.plan.read_bytes()), args.commit)
    else:
        check_checkouts(json.loads(args.plan.read_bytes()), args.phoenix, args.blackjack)


if __name__ == "__main__":
    main()
