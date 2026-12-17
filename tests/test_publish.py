import contextlib
import io
import json
import os
import re
import shutil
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


PASSPHRASE = "correct horse battery staple"
UNRELATED = "0123456789ABCDEF0123456789ABCDEF01234567"


class Key:
    """A throwaway key, made for the tests only: a certifying primary key and a signing subkey."""

    def __init__(self, home):
        self.home = Path(home)
        self.home.mkdir(mode=0o700)
        self.gpg("--passphrase", PASSPHRASE, "--quick-generate-key", "Test key <test@example.invalid>", "rsa2048", "cert", "never")
        listing = self.gpg("--list-keys", "--with-colons").stdout
        self.fingerprint = next(line.split(":")[9] for line in listing.splitlines() if line.startswith("fpr"))
        self.gpg("--passphrase", PASSPHRASE, "--quick-add-key", self.fingerprint, "rsa2048", "sign", "never")
        self.secret = self.gpg("--passphrase", PASSPHRASE, "--export-secret-subkeys", "--armor").stdout
        self.public = self.gpg("--export", "--armor").stdout
        self.keyring_secret = self.home / "secring.gpg"
        self.keyring_secret.write_bytes(
            subprocess.run(
                ["gpg", "--homedir", str(self.home), "--batch", "--pinentry-mode", "loopback", "--passphrase", PASSPHRASE, "--export-secret-keys"],
                check=True, capture_output=True,
            ).stdout
        )

    def gpg(self, *arguments):
        done = subprocess.run(
            ["gpg", "--homedir", str(self.home), "--batch", "--yes", "--pinentry-mode", "loopback", *arguments],
            check=True, capture_output=True, text=True,
        )
        return done

    def close(self):
        subprocess.run(["gpgconf", "--homedir", str(self.home), "--kill", "gpg-agent"], capture_output=True)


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
            f"address: https://example.invalid/charts\nproject: acme/charts\noci_registry: ghcr.io/acme/charts\nsigning_key: {UNRELATED}\n"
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


class Provenance(Base):
    @classmethod
    def setUpClass(cls):
        cls.keys = tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMP"))
        cls.key = Key(Path(cls.keys.name) / "g")

    @classmethod
    def tearDownClass(cls):
        cls.key.close()
        cls.keys.cleanup()

    def setUp(self):
        super().setUp()
        self.config.write_text(self.config.read_text().replace(UNRELATED, self.key.fingerprint))
        self.public = self.root / "key.asc"
        self.public.write_text(self.key.public)
        self.sync("a")
        patch = {
            "REPOSITORY_SIGNING_KEY": self.key.secret,
            "REPOSITORY_SIGNING_PASSPHRASE": PASSPHRASE,
            "RUNNER_TEMP": str(self.root),
        }
        for name, value in patch.items():
            self.addCleanup(os.environ.pop, name, None)
            os.environ[name] = value
        self.addCleanup(os.environ.pop, "GITHUB_EVENT_NAME", None)

    def provenance(self, public=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = publish.main(
                ["provenance", "--config", str(self.config), "--store", str(self.store), "--public-key", str(public or self.public)]
            )
        return code, out.getvalue()

    def verify(self, name="widget-1.0.0.tgz"):
        return subprocess.run(
            ["helm", "verify", str(self.store / name), "--keyring", str(self.store / "baptgosse.gpg")], capture_output=True, text=True
        )

    def test_every_served_package_is_signed_and_none_is_touched(self):
        git(self.repo, "tag", "v1.1.0")
        self.sync("b")
        digests = {f.name: publish.sha256_of(f) for f in self.store.glob("*.tgz")}
        self.assertEqual(len(digests), 2)
        code, _ = self.provenance()
        self.assertEqual(code, 0)
        for file, digest in digests.items():
            self.assertEqual(publish.sha256_of(self.store / file), digest)
            prov = (self.store / f"{file}.prov").read_text()
            self.assertTrue(prov.startswith("-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA256\n\napiVersion: v2\n"))
            self.assertIn(f"\n...\nfiles:\n  {file}: sha256:{digest}\n", prov)
            self.assertIn("-----BEGIN PGP SIGNATURE-----", prov)
            self.assertEqual(self.verify(file).returncode, 0, self.verify(file).stderr)

    def test_the_format_is_the_one_of_helm_itself(self):
        chart = self.root / "own"
        chart.mkdir()
        make_chart(chart)
        passphrase = self.root / "passphrase"
        passphrase.write_text(PASSPHRASE)
        subprocess.run(
            ["helm", "package", str(chart / "chart"), "--sign", "--key", "Test key", "--keyring", str(self.key.keyring_secret),
             "--passphrase-file", str(passphrase), "--destination", str(chart)],
            check=True, capture_output=True,
        )
        helm = (chart / "widget-0.0.1.tgz.prov").read_text()
        plain = helm.split("\n\n", 1)[1].split("\n-----BEGIN PGP SIGNATURE-----")[0]
        plain = re.sub(r"(?m)^- ", "", plain)
        self.assertEqual(publish.provenance_text(chart / "widget-0.0.1.tgz").rstrip("\n"), plain.rstrip("\n"))

    def test_the_keys_are_served_in_both_forms(self):
        self.provenance()
        self.assertEqual((self.store / "baptgosse.asc").read_text(), self.key.public)
        binary = subprocess.run(["gpg", "--homedir", str(self.key.home), "--export", self.key.fingerprint], capture_output=True, check=True)
        self.assertEqual((self.store / "baptgosse.gpg").read_bytes(), binary.stdout)

    def test_without_the_secrets_a_pull_request_skips_and_main_fails(self):
        for name in ("REPOSITORY_SIGNING_KEY", "REPOSITORY_SIGNING_PASSPHRASE"):
            os.environ.pop(name)
        os.environ["GITHUB_EVENT_NAME"] = "pull_request"
        code, out = self.provenance()
        self.assertEqual(code, 0)
        self.assertIn("SKIPPED", out)
        self.assertFalse(list(self.store.glob("*.prov")))
        os.environ["GITHUB_EVENT_NAME"] = "push"
        code, out = self.provenance()
        self.assertEqual(code, 1)
        self.assertIn("REPOSITORY_SIGNING_KEY", out)
        self.assertFalse(list(self.store.glob("*.prov")))

    def test_the_secrets_are_never_printed(self):
        _, out = self.provenance()
        self.assertNotIn(PASSPHRASE, out)
        self.assertNotIn("PRIVATE KEY", out)
        self.assertIn("signed", out)

    def test_a_signature_already_there_is_kept_and_checked_again(self):
        self.provenance()
        before = (self.store / "widget-1.0.0.tgz.prov").read_bytes()
        code, out = self.provenance()
        self.assertEqual(code, 0)
        self.assertNotIn("1.0.0: signed", out)
        self.assertEqual((self.store / "widget-1.0.0.tgz.prov").read_bytes(), before)
        (self.store / "widget-1.0.0.tgz.prov").write_text(before.decode().replace("sha256:", "sha256:0"))
        self.assertEqual(self.provenance()[0], 1)

    def test_a_key_that_is_not_the_expected_one_signs_nothing(self):
        self.config.write_text(self.config.read_text().replace(self.key.fingerprint, UNRELATED))
        code, out = self.provenance()
        self.assertEqual(code, 1)
        self.assertIn("expects", out)
        self.assertFalse(list(self.store.glob("*.prov")))

    def test_a_public_key_that_does_not_match_stops_before_anything_is_kept(self):
        other = Key(self.root / "other")
        self.addCleanup(other.close)
        other_public = self.root / "other.asc"
        other_public.write_text(other.public)
        code, _ = self.provenance(other_public)
        self.assertEqual(code, 1)
        self.assertFalse(list(self.store.glob("*.prov")))


class Page(Base):
    def build(self, extra=""):
        self.config.write_text(self.config.read_text() + extra)
        self.sync("a")
        (self.store / "widget-1.0.0.tgz.prov").write_text("signature")
        (self.store / "widget-1.0.0.tgz.sigstore.json").write_text("{}")
        page.build(publish.load_config(self.config), self.store, ROOT)
        return (self.store / "index.html").read_text(), (self.store / "fr" / "index.html").read_text()

    def test_the_title_is_readable_and_the_commands_keep_the_technical_name(self):
        english, french = self.build("    title: Widget Deluxe\n")
        for html_page in (english, french):
            self.assertIn("<h3>Widget Deluxe</h3>", html_page)
            self.assertIn("helm install widget baptgosse/widget", html_page)
            self.assertIn("helm pull widget --repo https://example.invalid/charts --version 1.0.0 --verify --keyring baptgosse.gpg", html_page)

    def test_helm_comes_first_then_the_registry_then_the_image(self):
        english, french = self.build("    workflow: .github/workflows/ci.yml\n    image: ghcr.io/acme/widget\n")
        for html_page in (english, french):
            order = [
                html_page.index("--verify --keyring baptgosse.gpg"),
                html_page.index("cosign verify ghcr.io/acme/charts/widget:1.0.0"),
                html_page.index("cosign verify ghcr.io/acme/widget:1.0.0"),
                html_page.index("gh attestation verify oci://ghcr.io/acme/widget:1.0.0 --repo acme/widget"),
            ]
            self.assertEqual(order, sorted(order))
            self.assertIn("--certificate-identity https://github.com/acme/charts/.github/workflows/publish.yml@refs/heads/main", html_page)
            self.assertIn("--certificate-identity https://github.com/acme/widget/.github/workflows/ci.yml@refs/heads/main", html_page)

    def test_a_published_chart_is_checked_against_the_workflow_of_its_program_and_only_from_the_version_that_has_one(self):
        config = publish.load_config(self.config)
        entry = {**config["charts"][0], "oci": "published", "workflow": ".github/workflows/ci.yml", "signed_from": "1.1.0"}
        served = [(entry, [{"version": "1.0.0"}])]
        text = page.TEXT["en"]
        self.assertEqual(page.sigstore_tickets(served, config, "this", "issuer", text), "")
        served = [(entry, [{"version": "1.1.0"}])]
        tickets = page.sigstore_tickets(served, config, "this", "issuer", text)
        self.assertIn("https://github.com/acme/widget/.github/workflows/ci.yml@refs/heads/main", tickets)
        self.assertNotIn("this", tickets.replace("this-", ""))
        self.assertEqual(page.sigstore_tickets([({**entry, "signed_from": None}, [{"version": "1.1.0"}])], config, "this", "issuer", text), "")

    def test_every_version_links_its_package_and_its_signatures(self):
        english, french = self.build()
        self.assertIn('<a href="widget-1.0.0.tgz.prov">signature</a>', english)
        self.assertIn('<a href="../widget-1.0.0.tgz.prov">signature</a>', french)
        self.assertIn('<a href="../widget-1.0.0.tgz.sigstore.json">Sigstore</a>', french)

    def test_the_keys_are_linked_and_served_and_no_long_dash_appears(self):
        english, french = self.build()
        self.assertIn('href="baptgosse.gpg"', english)
        self.assertIn('href="../baptgosse.asc"', french)
        self.assertTrue((self.store / "baptgosse.asc").is_file())
        self.assertTrue((self.store / "baptgosse.gpg").read_bytes())
        for html_page in (english, french):
            self.assertNotRegex(re.sub(r"<(style|script).*?</\1>", "", html_page, flags=re.S), "[\u2013\u2014]")
        self.assertIn("Vérifier un paquet avec Helm", french)
        self.assertIn("Verify a package", english)

    def test_the_public_key_of_the_repository_is_the_one_of_the_configuration(self):
        shown = subprocess.run(
            ["gpg", "--show-keys", "--with-colons", str(ROOT / "site" / "baptgosse.asc")], capture_output=True, text=True, check=True,
            env={**os.environ, "GNUPGHOME": self.tmp.name},
        ).stdout
        fingerprints = [line.split(":")[9] for line in shown.splitlines() if line.startswith("fpr")]
        configured = publish.load_config(ROOT / "charts.yaml")["fingerprint"]
        self.assertEqual(fingerprints[0], configured)
        self.assertEqual(publish.dearmor((ROOT / "site" / "baptgosse.asc").read_text())[:1], b"\x99")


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
