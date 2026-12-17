#!/usr/bin/env python3
import argparse
import html
import json
import shutil
import sys
import tarfile
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from publish import load_config, semver_key  # noqa: E402

NBSP = " "

TEXT = {
    "en": {
        "title": "Helm charts by BaptGosse",
        "description": "Helm charts for the programs of BaptGosse, served as a Helm repository and as OCI artifacts.",
        "skip": "Skip to the charts",
        "lede": "The charts of the programs I write. Each chart lives in the repository of its program. "
        "This site gathers them, signs them and serves them as a Helm repository.",
        "use": "Use",
        "use_repo": "Add the repository once, then install a chart by its name.",
        "use_oci": "Or skip the repository and install straight from the registry:",
        "charts": "Charts",
        "none": "No chart is served yet.",
        "latest": "Latest",
        "app": "Application",
        "kube": "Kubernetes",
        "source": "Source",
        "install": "Install",
        "values": "Main values",
        "values_note": "Defaults of version {version}. All the values: ",
        "values_lang": "The roles are quoted from the chart, which is written in English.",
        "value": "Value",
        "default": "Default",
        "role": "Role",
        "versions": "Versions",
        "package": "package",
        "signature": "signature",
        "older": "Older versions ({count})",
        "published": "The OCI artifact is pushed by the pipeline of the program itself. The package served here is the same one, byte for byte.",
        "verify": "Verify",
        "verify_text": "Every package is signed without a key, by the workflow of this repository, with Sigstore. "
        "The signature tells which repository and which workflow produced the file; there is no key to protect or to rotate. "
        "Download a package and its signature, then check them with cosign:",
        "verify_oci": "The OCI artifacts that this repository pushes are signed the same way:",
        "copy": "Copy",
        "copied": "Copied",
        "footer_licence": "The scripts of this repository are under the Mozilla Public License 2.0. Each chart keeps the licence of its program.",
        "footer_privacy": "No cookie, no tracker, no external font.",
        "source_repo": "Source of this site",
        "index": "index.yaml",
        "switch": "Français",
        "switch_href": "fr/",
        "home": "./",
        "assets": "",
    },
    "fr": {
        "title": "Charts Helm de BaptGosse",
        "description": "Charts Helm des programmes de BaptGosse, servis comme dépôt Helm et comme artefacts OCI.",
        "skip": "Aller aux charts",
        "lede": "Les charts des programmes que j’écris. Chaque chart vit dans le dépôt de son programme. "
        "Ce site les rassemble, les signe et les sert comme dépôt Helm.",
        "use": "Utiliser",
        "use_repo": "Ajoutez le dépôt une seule fois, puis installez un chart par son nom.",
        "use_oci": f"Ou, sans ajouter le dépôt, directement depuis le registre{NBSP}:",
        "charts": "Charts",
        "none": "Aucun chart n’est encore servi.",
        "latest": "Dernière",
        "app": "Application",
        "kube": "Kubernetes",
        "source": "Source",
        "install": "Installer",
        "values": "Valeurs principales",
        "values_note": f"Valeurs par défaut de la version {{version}}. Toutes les valeurs{NBSP}: ",
        "values_lang": "Les rôles sont repris du chart, qui est rédigé en anglais.",
        "value": "Valeur",
        "default": "Défaut",
        "role": "Rôle",
        "versions": "Versions",
        "package": "paquet",
        "signature": "signature",
        "older": "Versions plus anciennes ({count})",
        "published": "L’artefact OCI est poussé par la chaîne de publication du programme lui-même. "
        "Le paquet servi ici est le même, octet pour octet.",
        "verify": "Vérifier",
        "verify_text": "Chaque paquet est signé sans clé, par le workflow de ce dépôt, avec Sigstore. "
        "La signature dit quel dépôt et quel workflow ont produit le fichier ; il n’y a aucune clé à protéger ni à renouveler. "
        f"Téléchargez un paquet et sa signature, puis vérifiez-les avec cosign{NBSP}:",
        "verify_oci": f"Les artefacts OCI que ce dépôt pousse sont signés de la même façon{NBSP}:",
        "copy": "Copier",
        "copied": "Copié",
        "footer_licence": "Les scripts de ce dépôt sont sous licence Mozilla Public License 2.0. Chaque chart garde la licence de son programme.",
        "footer_privacy": "Ni cookie, ni traceur, ni police externe.",
        "source_repo": "Source de ce site",
        "index": "index.yaml",
        "switch": "English",
        "switch_href": "../?lang=en",
        "home": "./",
        "assets": "../",
    },
}


def key_line(node, key):
    for k, v in node.value:
        if k.value == key:
            return k, v
    return None, None


def comment_above(lines, index):
    found = []
    cursor = index - 1
    while cursor >= 0 and lines[cursor].lstrip().startswith("#"):
        raw = lines[cursor].lstrip()[1:]
        if not raw.startswith("  "):
            found.append(raw.strip())
        cursor -= 1
    return " ".join(reversed(found))


def short(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False) if len(json.dumps(value)) <= 48 else ("{ … }" if isinstance(value, dict) else "[ … ]")
    return json.dumps(value, ensure_ascii=False)


def leaf_paths(data, limit=16):
    found = []
    for key, value in data.items():
        if isinstance(value, dict) and value:
            found += [f"{key}.{sub}" for sub, inner in value.items() if not (isinstance(inner, dict) and inner)]
        else:
            found.append(key)
    return found[:limit]


def read_values(tgz, name, paths):
    with tarfile.open(tgz) as archive:
        text = archive.extractfile(f"{name}/values.yaml").read().decode("utf-8")
    data = yaml.safe_load(text) or {}
    root = yaml.compose(text)
    lines = text.splitlines()
    wanted = paths or leaf_paths(data)
    rows = []
    for dotted in wanted:
        value, node, line = data, root, None
        for part in dotted.split("."):
            if not isinstance(value, dict) or part not in value:
                value = None
                line = None
                break
            key_node, node = key_line(node, part)
            value = value[part]
            line = key_node.start_mark.line
        else:
            rows.append((dotted, short(value), comment_above(lines, line) if line is not None else ""))
    return rows


def code(text, t):
    return (
        f'<div class="code"><pre><code>{html.escape(text)}</code></pre>'
        f'<button class="copy" type="button" hidden data-done="{html.escape(t["copied"])}">{html.escape(t["copy"])}</button></div>'
    )


def chart_section(entry, versions, config, store, t):
    name = entry["name"]
    latest = versions[0]
    address = config["address"]
    registry = config["registry"]
    tgz = Path(store) / f"{name}-{latest['version']}.tgz"
    meta = {k: latest.get(k) for k in ("description", "appVersion", "kubeVersion", "home")}
    rows = read_values(tgz, name, entry["values"])
    facts = [f"<li>{t['latest']} <b>{html.escape(str(latest['version']))}</b></li>"]
    if meta["appVersion"]:
        facts.append(f"<li>{t['app']} <b>{html.escape(str(meta['appVersion']))}</b></li>")
    if meta["kubeVersion"]:
        facts.append(f"<li>{t['kube']} <b>{html.escape(str(meta['kubeVersion']))}</b></li>")
    facts.append(f'<li>{t["source"]} <a href="https://github.com/{html.escape(entry["repository"])}">{html.escape(entry["repository"])}</a></li>')
    commands = (
        f"helm install {name} baptgosse/{name}\n"
        f"helm install {name} oci://{registry}/{name} --version {latest['version']}"
    )
    body = "".join(
        f'<tr><td class="key">{html.escape(k)}</td><td class="def">{html.escape(d)}</td><td class="role" lang="en">{html.escape(c)}</td></tr>'
        for k, d, c in rows
    )
    items = []
    for v in versions:
        file = f"{name}-{v['version']}.tgz"
        bundle = Path(store) / f"{file}.sigstore.json"
        links = f'<a href="{t["assets"]}{html.escape(file)}">{t["package"]}</a>'
        if bundle.is_file():
            links += f' · <a href="{t["assets"]}{html.escape(file)}.sigstore.json">{t["signature"]}</a>'
        items.append(
            f'<li><b class="mono">{html.escape(str(v["version"]))}</b>'
            f'<span class="when">{html.escape(str(v.get("created", ""))[:10])}</span><span class="links">{links}</span></li>'
        )
    shown, older = items[:5], items[5:]
    listing = f'<ul class="versions">{"".join(shown)}</ul>'
    if older:
        listing += f'<details><summary>{t["older"].format(count=len(older))}</summary><ul class="versions">{"".join(older)}</ul></details>'
    published = f'<p class="note">{t["published"]}</p>' if entry["oci"] == "published" else ""
    own = entry.get("description_fr") if t["switch"] == "English" else None
    description = html.escape(str(own or meta["description"] or ""))
    spoken = "" if own else ' lang="en"'
    return f"""<article class="chart" id="{html.escape(name)}">
<h3>{html.escape(name)}</h3>
<p{spoken}>{description}</p>
<ul class="facts">{"".join(facts)}</ul>
<h4>{t["install"]}</h4>
{code(commands, t)}
{published}
<h4>{t["values"]}</h4>
<p class="note">{t["values_note"].format(version=html.escape(str(latest["version"])))}<code>helm show values baptgosse/{html.escape(name)}</code>. {t["values_lang"]}</p>
<table><thead><tr><th>{t["value"]}</th><th>{t["default"]}</th><th>{t["role"]}</th></tr></thead><tbody>{body}</tbody></table>
<h4>{t["versions"]}</h4>
{listing}
</article>"""


BARS = "".join(f'<rect x="{i * 10 + 2}" y="{64 - h}" width="6" height="{h}"/>' for i, h in enumerate([28, 46, 60, 36, 52, 22, 64, 40, 32, 56, 26, 48] * 3 + [44, 30, 58, 24]))


def page(lang, config, entries, index, store):
    t = TEXT[lang]
    address = config["address"]
    registry = config["registry"]
    sections = []
    first = None
    for entry in entries:
        versions = sorted(index.get(entry["name"], []), key=lambda v: semver_key(str(v["version"])), reverse=True)
        if versions:
            first = first or (entry, versions[0])
            sections.append(chart_section(entry, versions, config, store, t))
    example_name = first[0]["name"] if first else "chart"
    example_version = str(first[1]["version"]) if first else "1.0.0"
    use = code(f"helm repo add baptgosse {address}\nhelm repo update\nhelm search repo baptgosse", t)
    use_oci = code(f"helm install {example_name} oci://{registry}/{example_name} --version {example_version}", t)
    identity = f"https://github.com/{config['project']}/.github/workflows/publish.yml@refs/heads/main"
    verify = ""
    if first:
        file = f"{example_name}-{example_version}.tgz"
        verify = code(
            f"curl -fsSLO {address}/{file}\n"
            f"curl -fsSLO {address}/{file}.sigstore.json\n"
            f"cosign verify-blob {file} \\\n"
            f"  --bundle {file}.sigstore.json \\\n"
            f"  --certificate-identity {identity} \\\n"
            f"  --certificate-oidc-issuer https://token.actions.githubusercontent.com",
            t,
        )
        if any(e["oci"] == "push" for e in entries):
            pushed = next(e["name"] for e in entries if e["oci"] == "push")
            verify += f'<p>{t["verify_oci"]}</p>' + code(
                f"cosign verify {registry}/{pushed}:VERSION \\\n"
                f"  --certificate-identity {identity} \\\n"
                f"  --certificate-oidc-issuer https://token.actions.githubusercontent.com",
                t,
            )
    charts_html = "\n".join(sections) if sections else f'<p class="empty">{t["none"]}</p>'
    other = "fr" if lang == "en" else "en"
    current = f'<a href="{t["home"]}" aria-current="page" lang="{lang}">{lang.upper()}</a>'
    switch = f'<a href="{t["switch_href"]}" hreflang="{other}" lang="{other}">{t["switch"]}</a>'
    nav = f"{current}<span aria-hidden=\"true\">/</span>{switch}" if lang == "en" else f"{switch}<span aria-hidden=\"true\">/</span>{current}"
    redirect = (
        "<script>if(!/[?&]lang=/.test(location.search)&&/^fr/i.test(navigator.language||''))location.replace('fr/');</script>"
        if lang == "en"
        else ""
    )
    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(t["title"])}</title>
<meta name="description" content="{html.escape(t["description"])}">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="#5436c9">
<link rel="icon" href="{t["assets"]}favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="{t["assets"]}style.css">
<link rel="alternate" hreflang="en" href="{address}/">
<link rel="alternate" hreflang="fr" href="{address}/fr/">
<link rel="alternate" hreflang="x-default" href="{address}/">
{redirect}
</head>
<body>
<a class="skip" href="#charts">{html.escape(t["skip"])}</a>
<div class="wrap">
<header class="top">
<a class="brand" href="{t["home"]}"><img src="{t["assets"]}favicon.svg" alt="" width="32" height="32"><span>BaptGosse</span></a>
<nav class="lang" aria-label="Language">{nav}</nav>
</header>
<main>
<div class="hero">
<h1>{html.escape(t["title"])}</h1>
<p class="lede">{html.escape(t["lede"])}</p>
<svg class="print" viewBox="0 0 400 64" preserveAspectRatio="none" aria-hidden="true" focusable="false">{BARS}</svg>
</div>
<section class="block" id="use">
<h2>{t["use"]}</h2>
<div class="body">
<p>{t["use_repo"]}</p>
{use}
<p>{t["use_oci"]}</p>
{use_oci}
</div>
</section>
<section class="block" id="charts">
<h2>{t["charts"]}</h2>
<div class="body">
{charts_html}
</div>
</section>
<section class="block" id="verify">
<h2>{t["verify"]}</h2>
<div class="body">
<p>{t["verify_text"]}</p>
{verify}
</div>
</section>
</main>
<footer>
<p>{t["footer_licence"]}</p>
<p>{t["footer_privacy"]} <a href="https://github.com/{html.escape(config["project"])}">{t["source_repo"]}</a> · <a href="https://artifacthub.io/packages/search?repo=baptgosse">Artifact Hub</a> · <a href="{t["assets"]}index.yaml">{t["index"]}</a></p>
</footer>
</div>
<script>
document.querySelectorAll('.copy').forEach(function (b) {{
  b.hidden = false;
  b.addEventListener('click', function () {{
    var text = b.parentNode.querySelector('pre').innerText;
    var done = function () {{ var old = b.textContent; b.textContent = b.dataset.done; setTimeout(function () {{ b.textContent = old; }}, 1500); }};
    if (navigator.clipboard) navigator.clipboard.writeText(text).then(done);
  }});
}});
</script>
</body>
</html>
"""


def build(config, store, here):
    store = Path(store)
    index_file = store / "index.yaml"
    index = (yaml.safe_load(index_file.read_text(encoding="utf-8")) or {}).get("entries", {}) if index_file.is_file() else {}
    (store / "fr").mkdir(exist_ok=True)
    (store / "index.html").write_text(page("en", config, config["charts"], index, store), encoding="utf-8")
    (store / "fr" / "index.html").write_text(page("fr", config, config["charts"], index, store), encoding="utf-8")
    for name in ("style.css", "favicon.svg"):
        shutil.copy2(here / "site" / name, store / name)
    shutil.copy2(here / "artifacthub-repo.yml", store / "artifacthub-repo.yml")
    (store / ".nojekyll").write_text("", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Write the page of the repository.")
    parser.add_argument("--config", default="charts.yaml")
    parser.add_argument("--store", required=True)
    args = parser.parse_args(argv)
    build(load_config(args.config), args.store, Path(__file__).resolve().parent.parent)
    return 0


if __name__ == "__main__":
    sys.exit(main())
