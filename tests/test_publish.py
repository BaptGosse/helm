import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import publish  # noqa: E402
import page  # noqa: E402
from fake_registry import Registry  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
GIT = ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]
IDENTITY = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


def git(cwd, *args):
    subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True, env={**os.environ, **IDENTITY})


def make_chart(repo, template="{{ .Values.name | quote }}", values="name: demo\n"):
    chart = repo / "chart"
    (chart / "templates").mkdir(parents=True, exist_ok=True)
    (chart / "Chart.yaml").write_text("apiVersion: v2\nname: widget\nversion: 0.0.1\ndescription: A test chart.\n")
    (chart / "values.yaml").write_text(values)
    (chart / "templates" / "cm.yaml").write_text(
        "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: x\ndata:\n  name: " + template + "\n"
    )


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMP"))
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.repo = self.root / "git" / "acme" / "widget"
        self.repo.mkdir(parents=True)
        git(self.repo, "init", "-q", "-b", "main")
        make_chart(self.repo)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "one")
        git(self.repo, "tag", "v1.0.0")
        self.store = self.root / "store"
        self.store.mkdir()
        self.config = self.root / "charts.yaml"
        self.config.write_text(
            "address: https://example.invalid/charts\nproject: acme/charts\noci_registry: ghcr.io/acme/charts\n"
            "charts:\n  - name: widget\n    repository: acme/widget\n    path: chart\n    app_version: tag\n"
        )
        self.env = {
            "GIT_BASE_URL": f"file://{self.root / 'git'}",
            "HELM_CONFIG_HOME": str(self.root / "hc"),
            "HELM_CACHE_HOME": str(self.root / "hk"),
            "HELM_DATA_HOME": str(self.root / "hd"),
        }
        for key, value in self.env.items():
            self.addCleanup(os.environ.pop, key, None)
            os.environ[key] = value

    def sync(self, name="run"):
        work = self.root / name
        base = ["--config", str(self.config), "--store", str(self.store), "--work", str(work)]
        self.assertEqual(publish.main(["build", *base]), 0)
        self.assertEqual(publish.main(["merge", *base]), 0)
        return json.loads((work / "status.json").read_text())

    def served(self):
        return publish.load_served(self.store)["charts"].get("widget", {})


class Sync(Base):
    def test_new_version_is_served_once(self):
        self.assertFalse(self.sync("a")["failed"])
        self.assertEqual(list(self.served()), ["1.0.0"])
        index = publish.read_index(self.store / "index.yaml")
        self.assertEqual(index["widget"][0]["urls"], ["widget-1.0.0.tgz"])
        self.assertEqual(index["widget"][0]["appVersion"], "1.0.0")
        before = (self.store / "index.yaml").read_text()
        self.sync("b")
        self.assertEqual((self.store / "index.yaml").read_text(), before)

    def test_old_entries_are_never_touched(self):
        self.sync("a")
        old = publish.read_index(self.store / "index.yaml")["widget"][0]
        git(self.repo, "tag", "v1.1.0")
        self.sync("b")
        index = publish.read_index(self.store / "index.yaml")["widget"]
        self.assertEqual([e["version"] for e in index], ["1.1.0", "1.0.0"])
        self.assertEqual(index[1], old)

    def test_moved_tag_is_refused(self):
        self.sync("a")
        digest = publish.sha256_of(self.store / "widget-1.0.0.tgz")
        make_chart(self.repo, values="name: other\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "two")
        git(self.repo, "tag", "-f", "v1.0.0")
        status = self.sync("b")
        self.assertTrue(any("REFUSED widget 1.0.0" in line for line in status["lines"]))
        self.assertEqual(publish.sha256_of(self.store / "widget-1.0.0.tgz"), digest)

    def test_merge_never_overwrites(self):
        self.sync("a")
        digest = publish.sha256_of(self.store / "widget-1.0.0.tgz")
        work = self.root / "forced"
        (work / "new").mkdir(parents=True)
        (work / "new" / "widget-1.0.0.tgz").write_bytes(b"other content")
        (work / "new.json").write_text(
            json.dumps([{"chart": "widget", "version": "1.0.0", "file": "widget-1.0.0.tgz", "bundle": None, "record": {}}])
        )
        (work / "status.json").write_text(json.dumps({"failed": False, "new": 1, "lines": []}))
        publish.main(["merge", "--store", str(self.store), "--work", str(work)])
        self.assertEqual(publish.sha256_of(self.store / "widget-1.0.0.tgz"), digest)

    def test_damaged_store_stops_the_merge(self):
        self.sync("a")
        (self.store / "widget-1.0.0.tgz").write_bytes(b"damaged")
        work = self.root / "b"
        base = ["--config", str(self.config), "--store", str(self.store), "--work", str(work)]
        publish.main(["build", *base])
        self.assertEqual(publish.main(["merge", *base]), 1)

    def test_a_failing_chart_does_not_stop_the_others(self):
        broken = self.root / "git" / "acme" / "broken"
        (broken / "c" / "templates").mkdir(parents=True)
        git(broken, "init", "-q", "-b", "main")
        (broken / "c" / "Chart.yaml").write_text("apiVersion: v2\nname: broken\nversion: 0.1.0\n")
        (broken / "c" / "templates" / "x.yaml").write_text("name: {{ .Values.nope.deeper }}\n")
        git(broken, "add", "-A")
        git(broken, "commit", "-qm", "x")
        git(broken, "tag", "v1.0.0")
        self.config.write_text(
            self.config.read_text() + "  - name: broken\n    repository: acme/broken\n    path: c\n"
        )
        status = self.sync("a")
        self.assertTrue(status["failed"])
        self.assertIn("1.0.0", self.served())

    def test_prerelease_and_skip(self):
        git(self.repo, "tag", "v2.0.0-rc.1")
        git(self.repo, "tag", "v1.0.1")
        self.config.write_text(self.config.read_text() + "    skip: ['1.0.1']\n")
        self.sync("a")
        self.assertEqual(list(self.served()), ["1.0.0"])

    def test_page_is_written_in_both_languages(self):
        self.sync("a")
        page.build(publish.load_config(self.config), self.store, ROOT)
        english = (self.store / "index.html").read_text()
        french = (self.store / "fr" / "index.html").read_text()
        self.assertIn("helm repo add baptgosse https://example.invalid/charts", english)
        self.assertIn("helm install widget oci://ghcr.io/acme/charts/widget --version 1.0.0", french)
        self.assertIn("name", english)


class Oci(Base):
    def test_push_is_done_once_and_from_the_served_file(self):
        registry = Registry()
        port = registry.start()
        self.addCleanup(registry.stop)
        self.sync("a")
        config = self.root / "oci.yaml"
        config.write_text(self.config.read_text().replace("ghcr.io/acme/charts", f"ghcr.io/acme/charts"))
        os.environ["REGISTRY_INSECURE"] = "1"
        self.addCleanup(os.environ.pop, "REGISTRY_INSECURE", None)
        original = publish.registry_digest
        publish.registry_digest = lambda ref, version: original(ref.replace("ghcr.io", f"127.0.0.1:{port}", 1), version)
        self.addCleanup(setattr, publish, "registry_digest", original)
        pushed = []
        real_run = publish.run

        def run(command, *args, **kwargs):
            if command[:2] == ["helm", "push"]:
                command = [*command[:3], command[3].replace("ghcr.io", f"127.0.0.1:{port}", 1), "--plain-http"]
                pushed.append(command)
            return real_run(command, *args, **kwargs)

        publish.run = run
        self.addCleanup(setattr, publish, "run", real_run)
        args = ["oci", "--config", str(config), "--store", str(self.store)]
        publish.main(args)
        publish.main(args)
        self.assertEqual(len(pushed), 1)
        self.assertIn(("acme/charts/widget", "1.0.0"), registry.manifests)


if __name__ == "__main__":
    unittest.main()
