import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile


def script(name):
    file = Path(__file__).resolve().parents[1] / "tools" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


plan = script("release-plan")
package = script("package-sticks3")


class GitHubFixture:
    def __init__(self, blackjack="v0.12.9", phoenix="v0.2.179"):
        self.tags = {plan.COMPONENTS["blackjack"][0]: blackjack, plan.COMPONENTS["phoenix"][0]: phoenix, plan.BUNDLE: "v0.1.0"}
        self.sha = {repo: str(i + 1) * 40 for i, repo in enumerate(self.tags)}
        self.passed = True
        self.extra_releases = []
        manifest = {"product": "Blackjack + Phoenix Link", "version": "0.1.0", "games": [
            {"file": "launcher-phoenix.bin", "base_version": "0.2.179"},
            {"file": "blackjack.bin", "base_version": "0.12.9"},
        ]}
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("manifest.json", json.dumps(manifest))
        self.archive = archive.getvalue()

    def get(self, repo, endpoint):
        tag = self.tags[repo]
        sha = self.sha[repo]
        if endpoint == "releases/latest":
            return {"tag_name": tag, "id": list(self.tags).index(repo) + 1, "draft": False, "prerelease": False,
                    "published_at": "2026-12-02T00:00:00Z", "html_url": f"https://github.com/{repo}/releases/tag/{tag}"}
        if endpoint == "git/ref/tags/" + tag:
            return {"object": {"type": "commit", "sha": sha}}
        if endpoint.startswith(f"commits/{sha}/check-runs?"):
            name = next(check for source, check in plan.COMPONENTS.values() if source == repo)
            run = {"name": name, "head_sha": sha, "app": {"slug": "github-actions"}, "status": "completed"}
            return {"check_runs": [{**run, "id": 5, "conclusion": "success"},
                                   {**run, "id": 7, "conclusion": "success" if self.passed else "failure"}]}
        if endpoint == "contents/RELEASE.json?ref=" + sha:
            receipt = self.asset(repo, {"tag_name": tag}, "RELEASE.json", 16384)
            return {"type": "file", "encoding": "base64", "size": len(receipt), "content": base64.b64encode(receipt)}
        raise AssertionError((repo, endpoint))

    def asset(self, repo, release, name, cap):
        if name == "flasher-release.json":
            return json.dumps({"project": "blackjack", "repository": repo, "tag": release["tag_name"], "commit": self.sha[repo]}).encode()
        if name == "RELEASE.json":
            return json.dumps({"version": release["tag_name"][1:]}).encode()
        if name == "SHA256SUMS":
            return f"{hashlib.sha256(self.archive).hexdigest()}  sticks3-dual-boot-{release['tag_name']}.zip\n".encode()
        return self.archive

    def pages(self, repo, kind):
        tag = self.tags[repo]
        return ([{"tag_name": tag}, *self.extra_releases] if kind == "releases" else [{"name": tag}])


class ReleasePlanTests(unittest.TestCase):
    def test_unchanged_sources_skip_and_dry_run_builds(self):
        github = GitHubFixture()
        self.assertFalse(plan.resolve(github, "a" * 40, build_changed=lambda *_: False)["build"])
        self.assertTrue(plan.resolve(github, "a" * 40, force=True)["build"])

    def test_against_published_build_revision_only_firmware_input_changes_rebuild(self):
        github = GitHubFixture()
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)

            def git(*args):
                return subprocess.check_output(["git", "-C", directory, *args], text=True).strip()

            def commit(message):
                git("add", ".")
                git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "commit", "--quiet", "-m", message)
                return git("rev-parse", "HEAD")

            git("init", "--quiet")
            overlays = directory / "overlays"
            overlays.mkdir()
            (overlays / "launcher.cpp").write_text("Old boot route\n")
            published = commit("First checked bundle")
            (overlays / "README.md").write_text("Explain the launcher\n")
            docs_only = commit("Docs update")
            (overlays / "launcher.cpp").write_text("Updated boot route\n")
            updated = commit("Change launcher code")
            github.sha[plan.BUNDLE] = published

            def changed(before, after):
                return plan.bundle_inputs_changed(before, after, directory)

            self.assertFalse(plan.resolve(github, published, build_changed=changed)["build"])
            self.assertFalse(plan.resolve(github, docs_only, build_changed=changed)["build"])
            candidate = plan.resolve(github, updated, build_changed=changed)
            self.assertTrue(candidate["build"])
            self.assertEqual(candidate["tag"], "v0.1.1")
            self.assertEqual(candidate["provenance"]["bundle_commit"], updated)
            github.sha[plan.BUNDLE] = updated
            self.assertFalse(plan.resolve(github, updated, build_changed=changed)["build"])

    def test_any_changed_game_allocates_next_numeric_version(self):
        for github in [GitHubFixture(blackjack="v0.12.12"), GitHubFixture(phoenix="v0.2.180")]:
            github.extra_releases = [{"tag_name": "v0.1.9"}, {"tag_name": "v0.1.10"}, {"tag_name": "experiment"}]
            candidate = plan.resolve(github, "a" * 40)
            self.assertTrue(candidate["build"])
            self.assertEqual(candidate["tag"], "v0.1.11")
            package.validate_sources(candidate["provenance"])
            plan.guard(github, candidate, "a" * 40)

    def test_failure_after_older_success_cannot_promote(self):
        github = GitHubFixture(blackjack="v0.12.12")
        github.passed = False
        with self.assertRaisesRegex(ValueError, "failed its .* check"):
            plan.resolve(github, "a" * 40)

    def test_manual_release_or_upstream_tag_movement_blocks_draft_promotion(self):
        github = GitHubFixture(blackjack="v0.12.12")
        candidate = plan.resolve(github, "a" * 40)
        github.sha[plan.COMPONENTS["blackjack"][0]] = "b" * 40
        with self.assertRaisesRegex(ValueError, "upstream release changed"):
            plan.guard(github, candidate, "a" * 40)
        github.tags[plan.BUNDLE] = "v0.1.1"
        with self.assertRaisesRegex(ValueError, "Another bundle was published"):
            plan.guard(github, candidate, "a" * 40)

    def test_provenance_matches_fixed_game_repositories_and_stable_tag_grammar(self):
        candidate = plan.resolve(GitHubFixture(), "a" * 40, build_changed=lambda *_: False)["provenance"]
        candidate["components"]["blackjack"]["tag"] = "v0.12.12-alpha"
        with self.assertRaisesRegex(ValueError, "Invalid published source identity for blackjack"):
            package.validate_sources(candidate)


if __name__ == "__main__":
    unittest.main()
