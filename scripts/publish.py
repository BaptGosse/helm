#!/usr/bin/env python3
import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import yaml

SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
DIGEST = re.compile(r"Digest:\s*(sha256:[0-9a-f]{64})")
MANIFEST_TYPES = ", ".join(
    [
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)


class Failure(Exception):
    pass


@dataclass(frozen=True)
class Candidate:
    version: str
    tag: str
    commit: str


class Report:
    def __init__(self):
        self.lines = []
        self.failed = False

    def info(self, text):
        print(text, flush=True)
        self.lines.append(text)

    def warning(self, text):
        print(f"::warning::{text}" if os.environ.get("GITHUB_ACTIONS") else f"WARNING {text}", flush=True)
        self.lines.append(f"warning: {text}")

    def error(self, text):
        print(f"::error::{text}" if os.environ.get("GITHUB_ACTIONS") else f"ERROR {text}", flush=True)
        self.lines.append(f"error: {text}")
        self.failed = True


def run(command, cwd=None, env=None, check=True):
    merged = dict(os.environ)
    merged["GIT_TERMINAL_PROMPT"] = "0"
    if env:
        merged.update(env)
    try:
        done = subprocess.run(command, cwd=cwd, env=merged, capture_output=True, text=True)
    except FileNotFoundError as error:
        raise Failure(f"{command[0]} is not installed") from error
    if check and done.returncode != 0:
        detail = (done.stdout + done.stderr).strip().splitlines()
        raise Failure(f"{' '.join(command[:3])} failed: {' | '.join(detail[-8:])}")
    return done


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def semver_key(version):
    major, minor, patch, pre, *_ = SEMVER.match(version).groups() + (None,)
    parts = [] if pre is None else [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split(".")]
    return (int(major), int(minor), int(patch), 1 if pre is None else 0, parts)


def load_config(path):
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    problems = []
    address = (os.environ.get("REPOSITORY_ADDRESS") or data.get("address") or "").rstrip("/")
    if not re.match(r"^https?://[^/\s]+(/[^\s]*)?$", address):
        problems.append("address must be an http(s) URL")
    project = data.get("project", "")
    if not REPOSITORY.match(str(project)):
        problems.append("project must look like owner/name")
    registry = str(data.get("oci_registry", "")).rstrip("/")
    if not re.match(r"^ghcr\.io/[a-z0-9._-]+(/[a-z0-9._-]+)*$", registry):
        problems.append("oci_registry must be a lower-case ghcr.io path")
    entries = []
    seen = set()
    for position, raw in enumerate(data.get("charts") or [], 1):
        where = f"charts[{position}]"
        entry = {
            "versions": "tags",
            "tag_prefix": "v",
            "min_version": "0.0.0",
            "prereleases": False,
            "app_version": "chart",
            "oci": "push",
            "skip": [],
            "values": [],
        }
        entry.update(raw or {})
        entry["tag_prefix"] = str(entry["tag_prefix"])
        entry["min_version"] = str(entry["min_version"])
        entry["skip"] = [str(v) for v in entry["skip"]]
        if not NAME.match(str(entry.get("name", ""))):
            problems.append(f"{where}: name must be a lower-case chart name")
        elif entry["name"] in seen:
            problems.append(f"{where}: name {entry['name']} appears twice")
        seen.add(entry.get("name"))
        if not REPOSITORY.match(str(entry.get("repository", ""))):
            problems.append(f"{where}: repository must look like owner/name")
        chart_path = str(entry.get("path", ""))
        if not chart_path or chart_path.startswith("/") or ".." in Path(chart_path).parts:
            problems.append(f"{where}: path must be relative, inside the repository")
        if entry["versions"] not in ("tags", "releases"):
            problems.append(f"{where}: versions must be tags or releases")
        if entry["app_version"] not in ("tag", "chart"):
            problems.append(f"{where}: app_version must be tag or chart")
        if entry["oci"] not in ("push", "published"):
            problems.append(f"{where}: oci must be push or published")
        if not SEMVER.match(entry["min_version"]):
            problems.append(f"{where}: min_version must be a semantic version")
        entries.append(entry)
    if problems:
        raise SystemExit("charts.yaml: " + "; ".join(problems))
    return {"address": address, "project": project, "registry": registry, "charts": entries}


def git_url(repository):
    return f"{os.environ.get('GIT_BASE_URL', 'https://github.com').rstrip('/')}/{repository}"


def remote_tags(url):
    out = run(["git", "ls-remote", "--tags", url]).stdout
    plain, peeled = {}, {}
    for line in out.splitlines():
        sha, _, ref = line.partition("\t")
        name = ref.removeprefix("refs/tags/")
        if name.endswith("^{}"):
            peeled[name[:-3]] = sha
        else:
            plain[name] = sha
    return {**plain, **peeled}


def release_tags(repository):
    names = []
    base = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    for page in range(1, 11):
        request = urllib.request.Request(
            f"{base}/repos/{repository}/releases?per_page=100&page={page}",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "helm-charts-publisher"},
        )
        token = os.environ.get("GITHUB_TOKEN")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                batch = json.load(response)
        except (urllib.error.URLError, TimeoutError) as error:
            raise Failure(f"cannot list the releases of {repository}: {error}") from error
        names += [(r["tag_name"], r.get("prerelease", False)) for r in batch if not r.get("draft")]
        if len(batch) < 100:
            break
    return names


def candidates(entry):
    tags = remote_tags(git_url(entry["repository"]))
    if entry["versions"] == "releases":
        wanted = {name for name, pre in release_tags(entry["repository"]) if entry["prereleases"] or not pre}
    else:
        wanted = set(tags)
    found = []
    for tag in wanted:
        if not tag.startswith(entry["tag_prefix"]) or tag not in tags:
            continue
        version = tag[len(entry["tag_prefix"]):]
        if not SEMVER.match(version) or version in entry["skip"]:
            continue
        if not entry["prereleases"] and SEMVER.match(version).group(4):
            continue
        if semver_key(version) < semver_key(entry["min_version"]):
            continue
        found.append(Candidate(version, tag, tags[tag]))
    return sorted(found, key=lambda c: semver_key(c.version))


def registry_digest(reference, version):
    host, _, repository = reference.partition("/")
    scheme = "http" if os.environ.get("REGISTRY_INSECURE") else "https"
    headers = {"User-Agent": "helm-charts-publisher"}
    if not os.environ.get("REGISTRY_INSECURE"):
        token_request = urllib.request.Request(
            f"https://{host}/token?service={host}&scope=repository:{repository}:pull"
        )
        actor, secret = os.environ.get("GITHUB_ACTOR"), os.environ.get("GITHUB_TOKEN")
        if actor and secret:
            token_request.add_header("Authorization", "Basic " + base64.b64encode(f"{actor}:{secret}".encode()).decode())
        try:
            with urllib.request.urlopen(token_request, timeout=30) as response:
                headers["Authorization"] = "Bearer " + json.load(response)["token"]
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as error:
            raise Failure(f"cannot get a registry token for {reference}: {error}") from error
    request = urllib.request.Request(
        f"{scheme}://{host}/v2/{repository}/manifests/{version}",
        method="HEAD",
        headers={**headers, "Accept": MANIFEST_TYPES},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            digest = response.headers.get("Docker-Content-Digest")
            if not digest:
                raise Failure(f"{reference}:{version} answered without a digest")
            return digest
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise Failure(f"registry answered {error.code} for {reference}:{version}") from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise Failure(f"registry unreachable for {reference}:{version}: {error}") from error


def chart_file(tgz, name):
    with tarfile.open(tgz) as archive:
        handle = archive.extractfile(f"{name}/Chart.yaml")
        return yaml.safe_load(handle.read())


def check_chart(tgz, name, version):
    meta = chart_file(tgz, name)
    if meta.get("name") != name or str(meta.get("version")) != version:
        raise Failure(f"the package says {meta.get('name')} {meta.get('version')}, expected {name} {version}")
    run(["helm", "lint", str(tgz)])
    run(["helm", "template", name, str(tgz)])


def sign_blob(tgz):
    bundle = Path(f"{tgz}.sigstore.json")
    run(["cosign", "sign-blob", "--yes", "--bundle", str(bundle), str(tgz)])
    return bundle


def new_item(name, version, tgz, bundle, record):
    record = dict(record, sha256=sha256_of(tgz))
    return {"chart": name, "version": version, "file": tgz.name, "bundle": bundle.name if bundle else None, "record": record}


def sync_git(entry, cand, config, ctx, served):
    name = entry["name"]
    known = served.get(name, {}).get(cand.version)
    if known and known.get("commit") == cand.commit:
        return None
    source = ctx["work"] / "src" / name / cand.version
    source.parent.mkdir(parents=True, exist_ok=True)
    if source.exists():
        raise Failure(f"working folder {source} already exists")
    run(["git", "clone", "--quiet", "--depth", "1", "--branch", cand.tag, git_url(entry["repository"]), str(source)])
    if run(["git", "rev-parse", "HEAD"], cwd=source).stdout.strip() != cand.commit:
        raise Failure(f"tag {cand.tag} moved while it was read")
    tree = run(["git", "rev-parse", f"HEAD:{entry['path']}"], cwd=source).stdout.strip()
    if known:
        if known.get("tree") == tree:
            return None
        ctx["report"].warning(
            f"REFUSED {name} {cand.version}: tag {cand.tag} now points to {cand.commit[:12]} with other chart content; "
            f"the version stays as served (commit {str(known.get('commit'))[:12]})"
        )
        return None
    chart_dir = source / entry["path"]
    if not (chart_dir / "Chart.yaml").is_file():
        raise Failure(f"no Chart.yaml in {entry['path']} at {cand.tag}")
    meta = yaml.safe_load((chart_dir / "Chart.yaml").read_text(encoding="utf-8"))
    if meta.get("name") != name:
        raise Failure(f"Chart.yaml is named {meta.get('name')}, the entry says {name}")
    out = ctx["work"] / "package" / name
    out.mkdir(parents=True, exist_ok=True)
    command = ["helm", "package", str(chart_dir), "--version", cand.version, "--destination", str(out)]
    if entry["app_version"] == "tag":
        command += ["--app-version", cand.version]
    if meta.get("dependencies"):
        command.append("--dependency-update")
    run(command)
    tgz = out / f"{name}-{cand.version}.tgz"
    check_chart(tgz, name, cand.version)
    bundle = sign_blob(tgz) if ctx["sign"] else None
    record = {"origin": "git", "tag": cand.tag, "commit": cand.commit, "tree": tree}
    return new_item(name, cand.version, tgz, bundle, record)


def sync_published(entry, cand, config, ctx, served):
    name = entry["name"]
    reference = f"{config['registry']}/{name}"
    known = served.get(name, {}).get(cand.version)
    digest = registry_digest(reference, cand.version)
    if digest is None:
        if known:
            ctx["report"].warning(f"{name} {cand.version}: no longer in {reference}; kept as served")
        else:
            ctx["report"].info(f"{name} {cand.version}: not in {reference} yet, will be tried again")
        return None
    if known:
        if known.get("oci_digest") == digest:
            return None
        ctx["report"].warning(
            f"REFUSED {name} {cand.version}: {reference}:{cand.version} now has digest {digest}, "
            f"served from {known.get('oci_digest')}; the version stays as served"
        )
        return None
    out = ctx["work"] / "package" / name
    out.mkdir(parents=True, exist_ok=True)
    done = run(["helm", "pull", f"oci://{reference}", "--version", cand.version, "--destination", str(out)])
    pulled = DIGEST.search(done.stdout + done.stderr)
    if not pulled or pulled.group(1) != digest:
        raise Failure(f"pulled digest {pulled.group(1) if pulled else 'unknown'} differs from {digest}")
    tgz = out / f"{name}-{cand.version}.tgz"
    check_chart(tgz, name, cand.version)
    bundle = sign_blob(tgz) if ctx["sign"] else None
    record = {"origin": "oci", "tag": cand.tag, "commit": cand.commit, "oci_digest": digest}
    return new_item(name, cand.version, tgz, bundle, record)


def load_served(store):
    path = Path(store) / "served.json"
    if not path.is_file():
        return {"charts": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def cmd_build(args):
    config = load_config(args.config)
    work = Path(args.work).resolve()
    new_dir = work / "new"
    new_dir.mkdir(parents=True, exist_ok=True)
    report = Report()
    served = load_served(args.store)["charts"]
    ctx = {"work": work, "sign": args.sign, "report": report}
    items = []
    for entry in config["charts"]:
        name = entry["name"]
        try:
            found = candidates(entry)
        except Failure as error:
            report.error(f"{name}: {error}")
            continue
        report.info(f"{name}: {len(found)} candidate version(s), {len(served.get(name, {}))} already served")
        for cand in found:
            handler = sync_published if entry["oci"] == "published" else sync_git
            try:
                item = handler(entry, cand, config, ctx, served)
            except (Failure, OSError, KeyError, ValueError, tarfile.TarError, yaml.YAMLError) as error:
                report.error(f"{name} {cand.version}: {error}")
                continue
            if item:
                target = new_dir / item["file"]
                shutil.copy2(work / "package" / name / item["file"], target)
                if item["bundle"]:
                    shutil.copy2(work / "package" / name / item["bundle"], new_dir / item["bundle"])
                items.append(item)
                report.info(f"{name} {cand.version}: ready ({item['record']['origin']})")
    (work / "new.json").write_text(json.dumps(items, indent=2, sort_keys=True), encoding="utf-8")
    write_status(work, report, len(items))
    return 0


def write_status(work, report, count):
    (work / "status.json").write_text(
        json.dumps({"failed": report.failed, "new": count, "lines": report.lines}, indent=2), encoding="utf-8"
    )
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("### Helm charts\n\n" + "\n".join(f"- {line}" for line in report.lines) + "\n")
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a", encoding="utf-8") as handle:
        handle.write(f"failed={'true' if report.failed else 'false'}\nnew={count}\n")


def verify_store(store, report):
    served = load_served(store)["charts"]
    store = Path(store)
    broken = False
    for name, versions in served.items():
        for version, record in versions.items():
            tgz = store / f"{name}-{version}.tgz"
            if not tgz.is_file():
                report.error(f"served package {tgz.name} is missing from the store")
                broken = True
            elif sha256_of(tgz) != record["sha256"]:
                report.error(f"served package {tgz.name} no longer matches its recorded digest")
                broken = True
    return not broken


def read_index(path):
    if not Path(path).is_file():
        return {}
    return (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get("entries", {}) or {}


def cmd_merge(args):
    work = Path(args.work).resolve()
    store = Path(args.store).resolve()
    report = Report()
    status = json.loads((work / "status.json").read_text(encoding="utf-8"))
    if not verify_store(store, report):
        write_status(work, report, 0)
        return 1
    items = json.loads((work / "new.json").read_text(encoding="utf-8"))
    served = load_served(store)
    before = read_index(store / "index.yaml")
    accepted = []
    for item in items:
        target = store / item["file"]
        if target.exists() or item["version"] in served["charts"].get(item["chart"], {}):
            report.warning(f"REFUSED {item['chart']} {item['version']}: already served, the file is left untouched")
            continue
        shutil.copy2(work / "new" / item["file"], target)
        if item["bundle"]:
            shutil.copy2(work / "new" / item["bundle"], store / item["bundle"])
        served["charts"].setdefault(item["chart"], {})[item["version"]] = item["record"]
        accepted.append(item)
        report.info(f"{item['chart']} {item['version']}: added to the repository")
    if accepted:
        staging = work / "index"
        staging.mkdir(parents=True, exist_ok=True)
        for item in accepted:
            shutil.copy2(store / item["file"], staging / item["file"])
        command = ["helm", "repo", "index", str(staging)]
        if (store / "index.yaml").is_file():
            command += ["--merge", str(store / "index.yaml")]
        run(command)
        after = read_index(staging / "index.yaml")
        for name, versions in before.items():
            kept = {v["version"]: v for v in after.get(name, [])}
            for old in versions:
                if kept.get(old["version"]) != old:
                    raise SystemExit(f"index.yaml would change {name} {old['version']}: nothing written")
        shutil.copy2(staging / "index.yaml", store / "index.yaml")
        (store / "served.json").write_text(json.dumps(served, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report.failed = status["failed"]
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a", encoding="utf-8") as handle:
        handle.write(f"failed={'true' if status['failed'] else 'false'}\nnew={len(accepted)}\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary and report.lines:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("\n".join(f"- {line}" for line in report.lines) + "\n")
    return 0


def cmd_oci(args):
    config = load_config(args.config)
    store = Path(args.store).resolve()
    served = load_served(store)["charts"]
    report = Report()
    for entry in config["charts"]:
        if entry["oci"] != "push":
            continue
        name = entry["name"]
        reference = f"{config['registry']}/{name}"
        for version in sorted(served.get(name, {}), key=semver_key):
            try:
                if registry_digest(reference, version) is not None:
                    continue
                tgz = store / f"{name}-{version}.tgz"
                if sha256_of(tgz) != served[name][version]["sha256"]:
                    raise Failure("the served package does not match its recorded digest")
                done = run(["helm", "push", str(tgz), f"oci://{config['registry']}"])
                pushed = DIGEST.search(done.stdout + done.stderr)
                if not pushed:
                    raise Failure("helm push gave no digest")
                if args.sign:
                    run(["cosign", "sign", "--yes", f"{reference}@{pushed.group(1)}"])
                report.info(f"{name} {version}: pushed to {reference} as {pushed.group(1)}")
            except Failure as error:
                report.error(f"{name} {version}: {error}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary and report.lines:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("\n".join(f"- {line}" for line in report.lines) + "\n")
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a", encoding="utf-8") as handle:
        handle.write(f"oci_failed={'true' if report.failed else 'false'}\n")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Serve the charts listed in charts.yaml.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, handler in (("build", cmd_build), ("merge", cmd_merge), ("oci", cmd_oci)):
        sub = commands.add_parser(name)
        sub.add_argument("--config", default="charts.yaml")
        sub.add_argument("--store", required=True)
        sub.add_argument("--work", default="work")
        sub.add_argument("--sign", action="store_true")
        sub.set_defaults(handler=handler)
    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
