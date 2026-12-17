#!/usr/bin/env python3
import argparse
import html
import json
import re
import shutil
import sys
import tarfile
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from publish import KEYRING, PUBLIC_KEY, load_config, semver_key, write_keys  # noqa: E402

NBSP = "\u00a0"
MONTHS = {
    "en": "January February March April May June July August September October November December".split(),
    "fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split(),
}
SHARED = ("house.css", "house.js", "manrope.woff2", "manrope-OFL.txt")

TEXT = {
    "en": {
        "title": "Helm charts by BaptGosse",
        "heading": "Helm charts",
        "description": "Helm charts for the programs of BaptGosse, served as a Helm repository and as OCI artifacts.",
        "skip": "Go to the charts",
        "lede": "The charts of the programs I write, signed, served as a Helm repository and as OCI artifacts.",
        "doors": "My repositories",
        "packages": "Linux packages",
        "packages_href": "https://packages.baptgosse.eu/?lang=en",
        "language": "Language",
        "dark": "Dark theme",
        "use_repo": "Add the repository, once",
        "use_oci": "Or install without it, from the registry",
        "charts": "Charts",
        "none": "No chart is served yet.",
        "app": "Application",
        "kube": "Kubernetes",
        "source": "Source",
        "install": "Install from the repository",
        "install_oci": "Install from the registry",
        "values": "Main values",
        "values_note": "Defaults of version {version}. All the values: ",
        "values_lang": "The roles are quoted from the chart.",
        "value": "Value",
        "default": "Default",
        "role": "Role",
        "versions": "Versions",
        "version": "Version",
        "date": "Date",
        "files": "Files",
        "package": "package",
        "signature": "signature",
        "sigstore": "Sigstore",
        "published": "The OCI artifact is pushed by the pipeline of the program itself. The package served here is the same one, byte for byte.",
        "verify": "Verify a package",
        "verify_text": "Every package is signed with a PGP key, and Helm checks the signature by itself. "
        "The artifacts of the registry and the images are signed without a key, with Sigstore.",
        "key_text": "Key {fingerprint}, {asc} or {gpg}.",
        "key_asc": "as text",
        "key_gpg": "for Helm",
        "verify_helm": "Check a package with Helm",
        "verify_install": "Or check it while installing",
        "verify_oci": "Check the chart in the registry (Sigstore)",
        "verify_image": "Check the image of {title}",
        "verify_blob": "Check the Sigstore signature of a file",
        "copy": "Copy",
        "copied": "Copied",
        "last_word": "Go.",
        "source_repo": "Source and help",
        "owner": "BaptGosse on GitHub",
        "other_href": "fr/",
        "assets": "",
    },
    "fr": {
        "title": "Les charts Helm de BaptGosse",
        "heading": "Charts Helm",
        "description": "Charts Helm des programmes de BaptGosse, servis comme dépôt Helm et comme artefacts OCI.",
        "skip": "Aller aux charts",
        "lede": "Les charts des programmes que j’écris, signés, servis comme dépôt Helm et comme artefacts OCI.",
        "doors": "Mes dépôts",
        "packages": "Paquets Linux",
        "packages_href": "https://packages.baptgosse.eu/fr/",
        "language": "Langue",
        "dark": "Thème sombre",
        "use_repo": "Ajouter le dépôt, une seule fois",
        "use_oci": "Ou installer sans lui, depuis le registre",
        "charts": "Charts",
        "none": "Aucun chart n’est encore servi.",
        "app": "Application",
        "kube": "Kubernetes",
        "source": "Source",
        "install": "Installer depuis le dépôt",
        "install_oci": "Installer depuis le registre",
        "values": "Valeurs principales",
        "values_note": f"Valeurs par défaut de la version {{version}}. Toutes les valeurs{NBSP}: ",
        "values_lang": "Les rôles sont repris du chart, qui est rédigé en anglais.",
        "value": "Valeur",
        "default": "Défaut",
        "role": "Rôle",
        "versions": "Versions",
        "version": "Version",
        "date": "Date",
        "files": "Fichiers",
        "package": "paquet",
        "signature": "signature",
        "sigstore": "Sigstore",
        "published": "L’artefact OCI est poussé par la chaîne de publication du programme lui-même. "
        "Le paquet servi ici est le même, octet pour octet.",
        "verify": "Vérifier un paquet",
        "verify_text": "Chaque paquet est signé avec une clé PGP, et Helm vérifie lui-même la signature. "
        "Les artefacts du registre et les images sont signés sans clé, avec Sigstore.",
        "key_text": "Clé {fingerprint}, {asc} ou {gpg}.",
        "key_asc": "en texte",
        "key_gpg": "pour Helm",
        "verify_helm": "Vérifier un paquet avec Helm",
        "verify_install": "Ou le vérifier à l’installation",
        "verify_oci": "Vérifier le chart du registre (Sigstore)",
        "verify_image": "Vérifier l’image de {title}",
        "verify_blob": "Vérifier la signature Sigstore d’un fichier",
        "copy": "Copier",
        "copied": "Copié",
        "last_word": f"Envoyez{NBSP}!",
        "source_repo": "Source et aide",
        "owner": "BaptGosse sur GitHub",
        "other_href": "../?lang=en",
        "assets": "../",
    },
}

HEAD_SCRIPT = """<script>
(() => {
	const root = document.documentElement;
	if (root.lang === 'en' && !/[?&]lang=/.test(location.search) && /^fr/i.test(navigator.language)) location.replace('fr/' + location.hash);
	let theme;
	try {
		theme = localStorage.getItem('theme');
	} catch {}
	root.classList.add('js');
	root.dataset.theme = /^(light|dark)$/.test(theme) ? theme : matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
})();
</script>"""

LAMP = (
    '<symbol id="lamp" viewBox="0 0 40 64"><circle class="halo" cx="20" cy="13" r="12.5"/><circle class="lamp-bulb" cx="20" cy="13" r="5.2"/>'
    '<path d="M20 4.5c5.6.2 8.6 4 8.5 8.8-.1 4.6-3.3 7.9-8.4 8M20 4.5c-5.4.3-8.7 4.1-8.6 8.7.1 4.8 3.4 8 8.5 8.1'
    'M17 21.4h6l-.4 3.4h-5.2zM20 25c.3 8.5-.2 17.6.1 26M20.1 50.5 9 62.2'
    'M20.1 50.5 31.4 62M20.1 50.5l.3 11.8"/>'
    '<path class="lamp-fine" d="M20 4.4c-2 2.6-2.3 13.6.1 16.9M20 4.4c2.1 2.8 2.2 13.8 0 16.9M12.3 13.2c5 .9 10.6.9 15.5-.1"/></symbol>'
)
LAMP_USE = '<use href="#lamp"/></svg>'
BATTEN = '<div class="batten" aria-hidden="true"><i></i><i></i><i></i><i></i></div>'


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


def ticket(what, command, t):
    return (
        f'<div class="ticket"><div class="ticket-main"><p class="what">{what}</p><pre><code>{html.escape(command)}</code></pre></div>'
        f'<button class="stub" type="button" data-copied="{t["copied"]}">{t["copy"]}</button></div>'
    )


def day(value, lang):
    year, month, number = (int(part) for part in value[:10].split("-"))
    return f"{'1er' if lang == 'fr' and number == 1 else number} {MONTHS[lang][month - 1]} {year}"


def versions_table(name, versions, store, t, lang):
    rows = []
    for v in versions:
        file = html.escape(f"{name}-{v['version']}.tgz")
        links = f'<a href="{t["assets"]}{file}">{t["package"]}</a>'
        if (Path(store) / f"{name}-{v['version']}.tgz.prov").is_file():
            links += f' <a href="{t["assets"]}{file}.prov">{t["signature"]}</a>'
        if (Path(store) / f"{name}-{v['version']}.tgz.sigstore.json").is_file():
            links += f' <a href="{t["assets"]}{file}.sigstore.json">{t["sigstore"]}</a>'
        created = str(v.get("created", ""))[:10]
        when = f'<time datetime="{created}">{day(created, lang)}</time>' if created else ""
        rows.append(f'<tr><th scope="row">{html.escape(str(v["version"]))}</th><td>{when}</td><td class="files">{links}</td></tr>')
    head = "".join(f'<th scope="col">{t[key]}</th>' for key in ("version", "date", "files"))
    return f'<table class="versions"><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>'


def chart_section(entry, versions, config, store, t, lang, alone):
    name = html.escape(entry["name"])
    title = html.escape(entry["title"] or entry["name"])
    latest = versions[0]
    version = html.escape(str(latest["version"]))
    rows = read_values(Path(store) / f"{entry['name']}-{latest['version']}.tgz", entry["name"], entry["values"])
    facts = []
    if latest.get("appVersion"):
        facts.append(f"<li>{t['app']} <b>{html.escape(str(latest['appVersion']))}</b></li>")
    if latest.get("kubeVersion"):
        facts.append(f"<li>{t['kube']} <b>{html.escape(str(latest['kubeVersion']))}</b></li>")
    facts.append(f'<li>{t["source"]} <a href="https://github.com/{html.escape(entry["repository"])}">{html.escape(entry["repository"])}</a></li>')
    values = "".join(
        f'<tr><th scope="row">{html.escape(k).replace(".", ".<wbr>")}</th><td class="default">{html.escape(d)}</td><td class="role" lang="en">{html.escape(c)}</td></tr>'
        for k, d, c in rows
    )
    head = "".join(f'<th scope="col">{t[key]}</th>' for key in ("value", "default", "role"))
    own = entry.get("description_fr") if lang == "fr" else None
    spoken = ' lang="en"' if lang == "fr" and not own else ""
    description = html.escape(str(own or latest.get("description") or ""))
    published = f'<p class="soft">{t["published"]}</p>' if entry["oci"] == "published" else ""
    opened = " open" if alone else ""
    return f"""<article class="chart" id="{name}">
{BATTEN}
<div class="hung">
<div class="about">
<div class="name"><h3>{title}</h3><p class="label">{version}</p></div>
<p{spoken}>{description}</p>
<ul class="facts">{"".join(facts)}</ul>
</div>
<div class="do">
{ticket(t["install"], f"helm install {entry['name']} baptgosse/{entry['name']}", t)}
{ticket(t["install_oci"], f"helm install {entry['name']} oci://{config['registry']}/{entry['name']} --version {latest['version']}", t)}
{published}
</div>
<div class="more">
<details{opened}><summary>{t["values"]} <span class="count">{len(rows)}</span></summary>
<p class="soft">{t["values_note"].format(version=version)}<code>helm show values baptgosse/{name}</code>. {t["values_lang"]}</p>
<table class="values"><thead><tr>{head}</tr></thead><tbody>{values}</tbody></table>
</details>
<details{opened}><summary>{t["versions"]} <span class="count">{len(versions)}</span></summary>
{versions_table(entry["name"], versions, store, t, lang)}
</details>
</div>
</div>
</article>"""


def cosign_command(reference, identity, issuer):
    return f"cosign verify {reference} \\\n  --certificate-identity {identity} \\\n  --certificate-oidc-issuer {issuer}"


def sigstore_tickets(served, config, identity, issuer, t):
    tickets = ""
    for entry, versions in served:
        version = str(versions[0]["version"])
        if entry["signed_from"] and semver_key(version) < semver_key(entry["signed_from"]):
            continue
        program = f"https://github.com/{entry['repository']}/{entry['workflow']}@refs/heads/main" if entry["workflow"] else None
        signer = program if entry["oci"] == "published" else identity
        if signer is None or (entry["oci"] == "published" and not entry["signed_from"]):
            continue
        tickets += ticket(t["verify_oci"], cosign_command(f"{config['registry']}/{entry['name']}:{version}", signer, issuer), t)
        if entry["image"] and program:
            image = f"{entry['image']}:{versions[0].get('appVersion') or version}"
            tickets += ticket(
                t["verify_image"].format(title=entry["title"] or entry["name"]),
                f"{cosign_command(image, program, issuer)}\ngh attestation verify oci://{image} --repo {entry['repository']}",
                t,
            )
        break
    return tickets


def hang(word):
    return re.sub(r"[hH]", r'<i class="stem">\g<0></i>', re.sub(r"[lt]", r"<i>\g<0></i>", word))


def languages(lang, t):
    links = []
    for one, name in (("fr", "Français"), ("en", "English")):
        where = 'aria-current="true"' if one == lang else f'href="{t["other_href"]}" hreflang="{one}"'
        links.append(f'<a {where} lang="{one}" aria-label="{one.upper()}, {name}">{one.upper()}</a>')
    return ' <span aria-hidden="true">/</span> '.join(links)


def page(lang, config, entries, index, store, signature):
    t = TEXT[lang]
    address = config["address"]
    registry = config["registry"]
    assets = t["assets"]
    served = []
    for entry in entries:
        versions = sorted(index.get(entry["name"], []), key=lambda v: semver_key(str(v["version"])), reverse=True)
        if versions:
            served.append((entry, versions))
    issuer = "https://token.actions.githubusercontent.com"
    identity = f"https://github.com/{config['project']}/.github/workflows/publish.yml@refs/heads/main"
    tickets = ticket(t["use_repo"], f"helm repo add baptgosse {address}\nhelm repo update\nhelm search repo baptgosse", t)
    verify = ""
    key = ""
    if served:
        name, version = served[0][0]["name"], served[0][1][0]["version"]
        tickets += ticket(t["use_oci"], f"helm install {name} oci://{registry}/{name} --version {version}", t)
        fingerprint = " ".join(config["fingerprint"][i : i + 4] for i in range(0, 40, 4))
        key = t["key_text"].format(
            fingerprint=f"<code>{fingerprint}</code>",
            asc=f'<a href="{assets}{PUBLIC_KEY}">{t["key_asc"]}</a>',
            gpg=f'<a href="{assets}{KEYRING}">{t["key_gpg"]}</a>',
        )
        verify = ticket(
            t["verify_helm"],
            f"curl -fsSLO {address}/{KEYRING}\n"
            f"helm pull {name} --repo {address} --version {version} --verify --keyring {KEYRING}",
            t,
        )
        verify += ticket(t["verify_install"], f"helm install {name} baptgosse/{name} --version {version} --verify --keyring {KEYRING}", t)
        verify += sigstore_tickets(served, config, identity, issuer, t)
        file = f"{name}-{version}.tgz"
        if (Path(store) / f"{file}.sigstore.json").is_file():
            verify += ticket(
                t["verify_blob"],
                f"curl -fsSLO {address}/{file}\n"
                f"curl -fsSLO {address}/{file}.sigstore.json\n"
                f"cosign verify-blob {file} \\\n"
                f"  --bundle {file}.sigstore.json \\\n"
                f"  --certificate-identity {identity} \\\n"
                f"  --certificate-oidc-issuer {issuer}",
                t,
            )
        charts = "\n".join(chart_section(entry, versions, config, store, t, lang, len(served) == 1) for entry, versions in served)
        if len(served) > 3:
            names = "".join(f'<li><a class="label" href="#{html.escape(e["name"])}">{html.escape(e["title"] or e["name"])}</a></li>' for e, _ in served)
            charts = f'<ul class="rail">{names}</ul>\n{charts}'
    else:
        charts = f'<div class="empty"><svg class="lamp lit" viewBox="0 0 40 64" aria-hidden="true">{LAMP_USE}<p>{t["none"]}</p></div>'
    first, last = t["heading"].split(" ")
    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="#fffaf8" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#151515" media="(prefers-color-scheme: dark)">
<title>{html.escape(t["title"])}</title>
<meta name="description" content="{html.escape(t["description"])}">
<link rel="icon" href="{assets}favicon.svg" type="image/svg+xml">
<link rel="alternate" hreflang="en" href="{address}/">
<link rel="alternate" hreflang="fr" href="{address}/fr/">
<link rel="alternate" hreflang="x-default" href="{address}/">
{HEAD_SCRIPT}
<link rel="preload" href="{assets}manrope.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="{assets}house.css">
<link rel="stylesheet" href="{assets}style.css">
<script src="{assets}house.js" defer></script>
</head>
<body>
<svg class="sprite" aria-hidden="true" focusable="false"><symbol id="signature" viewBox="0 0 1400 623">{signature}</symbol>{LAMP}</svg>
<a class="skip" href="#charts">{t["skip"]}</a>
<header class="top wrap">
<nav class="doors" aria-label="{t["doors"]}">
<a href="{t["packages_href"]}">{t["packages"]}</a>
<a aria-current="page">{t["heading"]}</a>
</nav>
<div class="tools">
<nav class="lang" aria-label="{t["language"]}">{languages(lang, t)}</nav>
<button class="ghost-light" type="button" aria-label="{t["dark"]}" title="{t["dark"]}"><svg class="lamp" width="25" height="40" viewBox="0 0 40 64" aria-hidden="true">{LAMP_USE}</button>
</div>
</header>
<main>
<div class="flies">
<div class="wrap">
<div class="pulleys" aria-hidden="true"><i></i><i></i><i></i><i></i></div>
<div class="sign">
{BATTEN}
<h1><svg class="signature" viewBox="0 -70 1400 693" role="img" aria-label="BaptGosse"><path class="ties" d="M98-70V12M291-70V46M377-70V26M478-70V34M897-70V56M1092-70V58M1226-70V50M1362-70V48"/><use href="#signature" width="1400" height="623"/></svg>
<span class="words"><span class="visually-hidden">{t["heading"]}</span><span aria-hidden="true">{hang(first)}</span> <span aria-hidden="true">{hang(last)}</span></span></h1>
<p class="lead">{t["lede"]}</p>
</div>
</div>
</div>
<section class="wrap" id="use" aria-label="{t["use_repo"]}">
<div class="tickets">{tickets}</div>
</section>
<section class="scene wrap" id="charts" aria-labelledby="charts-title">
<h2 class="title" id="charts-title">{t["charts"]}</h2>
{charts}
</section>
<section class="scene band" id="verify" aria-labelledby="verify-title">
<div class="wrap">
<h2 class="title" id="verify-title">{t["verify"]}</h2>
<div class="check">
<div class="check-text"><p>{t["verify_text"]}</p><p>{key}</p></div>
<div>{verify}</div>
</div>
</div>
</section>
</main>
<footer class="curtain">
<div class="wrap">
<div class="sign-off">
<p class="last-word">{t["last_word"]}</p>
<svg class="signature" viewBox="0 0 1400 623" aria-hidden="true"><use href="#signature"/></svg>
</div>
<div class="credits">
<p><a href="https://github.com/{html.escape(config["project"])}">{t["source_repo"]}</a></p>
<p><a href="https://github.com/BaptGosse">{t["owner"]}</a></p>
<p><a href="https://artifacthub.io/packages/search?repo=baptgosse">Artifact Hub</a></p>
<p><a href="{assets}index.yaml">index.yaml</a></p>
</div>
</div>
</footer>
<p class="visually-hidden" role="status"></p>
</body>
</html>
"""


def build(config, store, here):
    store = Path(store)
    index_file = store / "index.yaml"
    index = (yaml.safe_load(index_file.read_text(encoding="utf-8")) or {}).get("entries", {}) if index_file.is_file() else {}
    signature = re.search(r"<path.*/>", (here / "site" / "signature.svg").read_text(encoding="utf-8")).group()
    (store / "fr").mkdir(exist_ok=True)
    (store / "index.html").write_text(page("en", config, config["charts"], index, store, signature), encoding="utf-8")
    (store / "fr" / "index.html").write_text(page("fr", config, config["charts"], index, store, signature), encoding="utf-8")
    for name in ("style.css", "favicon.svg", *SHARED):
        shutil.copy2(here / "site" / name, store / name)
    shutil.copy2(here / "artifacthub-repo.yml", store / "artifacthub-repo.yml")
    if not (store / KEYRING).is_file():
        write_keys(store, here / "site" / PUBLIC_KEY)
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
