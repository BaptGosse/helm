# Helm charts of BaptGosse

[![Artifact Hub](https://img.shields.io/endpoint?url=https://artifacthub.io/badge/repository/baptgosse)](https://artifacthub.io/packages/search?repo=baptgosse)

A Helm repository for the charts of my programs, served at <https://helm.baptgosse.eu>, and the same charts as OCI artifacts at
`ghcr.io/baptgosse/charts/<name>`.

```bash
helm repo add baptgosse https://helm.baptgosse.eu
helm install platine baptgosse/platine
# or, without adding anything
helm install platine oci://ghcr.io/baptgosse/charts/platine --version 2.0.5
```

A chart lives in the repository of its program. This repository only collects and serves: it holds no chart.

## Adding a chart

Add an entry to [`charts.yaml`](charts.yaml), nothing else:

```yaml
- name: platine                  # chart name
  repository: BaptGosse/Platine  # GitHub repository of the program
  path: charts/platine           # folder of the chart in that repository
  versions: tags                 # tags | releases
  tag_prefix: v                  # v2.0.5 -> 2.0.5
  min_version: 2.0.0             # nothing below is served
  app_version: tag               # tag: appVersion = version = the tag; chart: keep Chart.yaml's appVersion
  oci: published                 # published: the program already pushes its chart, serve that one; push: push it from here
  values: [image.repository]     # values shown on the page (optional)
  title: Platine                 # name shown on the page (optional); the commands keep `name`
  workflow: .github/workflows/ci.yml   # of that repository: signs its OCI chart and its image without a key (optional)
  image: ghcr.io/baptgosse/platine     # its image, whose check the page shows (optional)
  signed_from: 2.0.6             # first version signed in the registry by that workflow (optional)
```

`signing_key` at the top of the file is the fingerprint of the PGP key that signs every package.

`skip: ["1.2.3"]` leaves a version out for good. The tag is the version of the chart: the version written in
`Chart.yaml` is replaced by it when the chart is packaged, as the Platine pipeline does.

### Which mode

Platine already packages its chart at each `v*` tag and pushes it to `oci://ghcr.io/baptgosse/charts/platine`
(`helm package --version "$version" --app-version "$version"`, because `Chart.yaml` stays at 2.0.0). So its entry says
`oci: published`: this repository pulls that artifact, checks its digest and serves the very same `.tgz` in the
classic repository. Nothing is pushed over the program's artifact. A tag whose chart is not in the registry yet is
tried again at the next run.

A program that does not publish its own chart takes `oci: push` (the default): the chart is read at the tag,
packaged here and pushed to `ghcr.io/baptgosse/charts/<name>`. If a run stops between the two, the next one pushes
the file already served, never a new build.

## How it works

[`.github/workflows/publish.yml`](.github/workflows/publish.yml) runs by hand, on every push that touches the
configuration, and every hour. It does nothing, and publishes nothing, when no version is new.

1. For each entry it lists the tags (or releases), keeps the versions that are valid and not served yet.
2. It takes the chart at that version, packages it, runs `helm lint` and `helm template` with the default values,
   and signs the `.tgz` without a key (a Sigstore bundle beside it). A chart that fails is reported and the others go on; the run ends red.
3. It adds the packages to `index.yaml` with `helm repo index --merge` and checks that every entry already served is
   identical afterwards. A version already served is never replaced or removed: if its tag moved or its OCI
   digest changed, the run logs `REFUSED` and keeps what was served. A served package whose digest no longer matches
   `served.json` stops the run before anything is pushed.
4. It signs every package served, the old ones too, with the PGP key: `<name>-<version>.tgz.prov` is written beside
   it, in the format of Helm's provenance (the `Chart.yaml` of the archive, `...`, the `sha256` of the file, all
   clear-signed). The package is never written again, its bytes do not change. Each `.prov` is checked with
   `helm verify` before anything is committed; a failure stops the run there.
5. It commits to the branch `gh-pages` (the store), then deploys the page and the files to GitHub Pages.
6. It pushes to the registry the served versions that are not there yet (`oci: push` only) and signs them.

**The store is a branch, `gh-pages`, not release assets.** One push is atomic: a run that fails before the push
changes nothing, and each run is one commit that can be read, compared and reverted. The `.tgz` are small, so the
branch stays light. Release assets would need one API call per file and cannot be rolled back as a whole. The
Pages artifact is built from this branch and nothing else. `served.json` there records, for each version, its
tag, commit, chart folder hash (or OCI digest) and the digest of the file: this is how a changed content is spotted.

### The schedule

GitHub stops scheduled workflows of a repository without activity for 60 days. The `keepalive` job enables the
workflow again at each scheduled run, which restarts the counter. If it ever stops, run the workflow by hand once.

### The address

One setting: `address` in `charts.yaml`. The repository variable `REPOSITORY_ADDRESS`, when it is set, wins over it
(set it to `https://baptgosse.github.io/helm` until the DNS record exists, then delete it). The
`index.yaml` uses relative URLs, so Helm works under any address; only the page and the commands it shows depend on it.

### The page

`scripts/page.py` writes it, in English and in French: everything hangs from battens, as in the flies of a theatre, one batten
per chart. One chart or thirty, nothing to change: from four charts on, an index of their names comes first, and the values and
versions are folded as soon as there are two.

`site/house.css`, `house.js`, `signature.svg` and `manrope.woff2` are the house style of BaptGosse. They are the same files in
[BaptGosse/linux-packages](https://github.com/BaptGosse/linux-packages): change one, copy it to the other. Manrope is under the
[SIL Open Font License](site/manrope-OFL.txt); the signature is not free to reuse.

## Verifying what you install

Every package is signed with a PGP key, and Helm checks it by itself. The key has the fingerprint
`81F9 713F F802 032E 525D 7450 016A 2782 9811 841F`; it is served as text
(<https://helm.baptgosse.eu/baptgosse.asc>) and in the binary form that `--keyring` wants
(<https://helm.baptgosse.eu/baptgosse.gpg>).

```bash
curl -fsSLO https://helm.baptgosse.eu/baptgosse.gpg
helm pull platine --repo https://helm.baptgosse.eu --version 2.0.5 --verify --keyring baptgosse.gpg
helm install platine platine --repo https://helm.baptgosse.eu --version 2.0.5 --verify --keyring baptgosse.gpg
```

The secret subkey is in the secrets `REPOSITORY_SIGNING_KEY` (armored, `gpg --export-secret-subkeys --armor`) and
`REPOSITORY_SIGNING_PASSPHRASE`. They are imported in a temporary `GNUPGHOME` for one step of the workflow, never
printed, and absent on pull requests, where the signing is skipped with a clear line; on `main` the run fails
without them.

The packages and the OCI artifacts are also signed without a key (Sigstore, cosign, the identity of the workflow).
Nothing to trust or to rotate; the signature says which repository and which workflow produced the file.

```bash
curl -fsSLO https://helm.baptgosse.eu/platine-2.0.5.tgz
curl -fsSLO https://helm.baptgosse.eu/platine-2.0.5.tgz.sigstore.json
cosign verify-blob platine-2.0.5.tgz \
  --bundle platine-2.0.5.tgz.sigstore.json \
  --certificate-identity https://github.com/BaptGosse/helm/.github/workflows/publish.yml@refs/heads/main \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

For `oci: push` charts: `cosign verify ghcr.io/baptgosse/charts/<name>:<version>` with the same two options. A chart
with `oci: published` is signed in the registry by its own program, if that program does so; here the signature
covers the package served by this repository, which is byte for byte the same.

## What the owner does by hand

1. Create the public repository `BaptGosse/helm`, push `main`.
2. Settings, Pages: source **GitHub Actions**; custom domain `helm.baptgosse.eu`; enforce HTTPS once the certificate exists.
3. DNS: `helm` CNAME to `baptgosse.github.io`.
4. Repository variable `REPOSITORY_ADDRESS` = `https://baptgosse.github.io/helm` until the DNS record works.
5. After the first run that pushes an `oci: push` chart: make the package public (Packages, Package settings,
   Change visibility) and give this repository write access to it. Nothing to do for Platine.
6. Add the repository on <https://artifacthub.io>, copy its identifier into `artifacthub-repo.yml`, push.
7. Settings, Actions, General: workflow permissions can stay read-only; the workflow asks for what it needs.
8. Secrets `REPOSITORY_SIGNING_KEY` and `REPOSITORY_SIGNING_PASSPHRASE`: the secret signing subkey of the key named in
   `signing_key`, and its passphrase. The public key is `site/baptgosse.asc`.

## Tests

```bash
python3 -m unittest discover -s tests
```

They use local Git repositories, a small fake registry and a throwaway PGP key made for the tests. They need `helm`,
`gpg` and PyYAML (`python3-yaml`). Set `TMPDIR` and `TEST_TMP` to put their files elsewhere than `/tmp`.

## Licence

The scripts, the workflow and the page, without the font and the signature, are under the Mozilla Public License 2.0 (see [LICENSE](LICENSE)). Each
chart keeps the licence of its program.

---

## En français

Un dépôt Helm pour les charts de mes programmes, servi sur <https://helm.baptgosse.eu>, et les mêmes charts en artefacts OCI sur
`ghcr.io/baptgosse/charts/<nom>`. Un chart vit dans le dépôt de son programme ; ici on ne fait que rassembler et servir.

**Ajouter un chart.** Ajouter une entrée dans `charts.yaml` (voir les champs ci-dessus), rien d'autre. Le tag est la
version du chart : la version écrite dans `Chart.yaml` est remplacée à l'empaquetage. `oci: published` sert tel quel
l'artefact que le programme pousse déjà (c'est le cas de Platine) ; `oci: push` empaquette ici et pousse.

**Fonctionnement.** Le workflow `publish.yml` tourne à la main, à chaque modification de la configuration et toutes les
heures ; sans version nouvelle, il ne publie rien. Il vérifie (`helm lint`, `helm template` avec les valeurs par défaut),
signe, ajoute à `index.yaml` sans jamais modifier ni retirer ce qui est déjà servi (même version avec un autre contenu :
refusée et dite dans le journal), puis publie la page et les fichiers sur GitHub Pages. Un chart en échec n'arrête pas
les autres ; l'exécution finit en rouge. Les paquets déjà servis sont gardés sur la branche `gh-pages`, qui sert de
réserve : un push est atomique, chaque exécution est un commit relisible et annulable.

**Planification.** GitHub arrête les workflows planifiés d'un dépôt sans activité depuis 60 jours : le job `keepalive`
réactive le workflow à chaque passage. S'il s'arrête malgré tout, lancez le workflow une fois à la main.

**Adresse.** Un seul réglage, `address` dans `charts.yaml`. La variable de dépôt `REPOSITORY_ADDRESS` la remplace quand
elle existe. Les URL de `index.yaml` sont relatives : Helm fonctionne sous n'importe quelle adresse.

**Vérifier.** Chaque paquet est signé avec une clé PGP (empreinte `81F9 713F F802 032E 525D 7450 016A 2782 9811 841F`),
que Helm vérifie lui-même : `helm pull platine --repo https://helm.baptgosse.eu --verify --keyring baptgosse.gpg`, avec la
clé servie sur <https://helm.baptgosse.eu/baptgosse.gpg>. Les paquets et les artefacts OCI sont aussi signés sans clé
(Sigstore, cosign) : voir la commande `cosign verify-blob` ci-dessus.

**Ce que le propriétaire fait à la main.** Créer le dépôt public et pousser `main` ; Pages en source « GitHub Actions »
avec le domaine `helm.baptgosse.eu` ; l'enregistrement CNAME `helm` vers `baptgosse.github.io` ; la variable
`REPOSITORY_ADDRESS` jusqu'à ce que le DNS réponde ; rendre public le paquet ghcr.io d'un chart `oci: push` après
son premier envoi ; ajouter le dépôt sur Artifact Hub et copier son identifiant dans `artifacthub-repo.yml`.

**Licence.** Les scripts, le workflow et la page sont sous Mozilla Public License 2.0. Chaque chart garde la licence
de son programme.
