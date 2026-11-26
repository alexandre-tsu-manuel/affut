"""Reference table of the keys of affut.toml, generated from the real schema and defaults.

    cd app && uv run python ../scripts/config_reference.py            # prints the table
    cd app && uv run python ../scripts/config_reference.py --write    # rewrites the block in docs/CONFIGURATION.md

Sources: app/appart/schema/affut.schema.json (keys, types, constraints) and app/appart/deploy.py (DEFAULTS,
MAIL_DEFAULTS, PROVIDER_PRESETS). The role column comes from ROLES below. The test app/tests/test_config_doc.py fails
when docs/CONFIGURATION.md and this output differ, or when a key of the schema has no role.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "app"))

from appart import deploy  # noqa: E402

DOC = REPO / "docs" / "CONFIGURATION.md"
BEGIN = "<!-- début du tableau généré par scripts/config_reference.py -->"
END = "<!-- fin du tableau généré -->"

ROLES = {
    "schema": "Version du schéma du fichier.",
    "server": "Serveur web.",
    "server.public_url": "URL vue par le navigateur, préfixe compris (`https://h/affut/`). Https obligatoire hors "
                         "`localhost`. Seule source des URL absolues (retour SSO, invitations, amorçage).",
    "server.host": "Adresse d'écoute (installation sans Docker).",
    "server.port": "Port d'écoute.",
    "server.trusted_proxies": "Adresses des reverse proxys dont les en-têtes `X-Forwarded-*` sont crus.",
    "server.internal_url": "URL par laquelle les commandes de `app/` appellent le serveur.",
    "paths": "Chemins. Relatifs : par rapport au dossier d'`affut.toml`.",
    "paths.var_dir": "Bases, journaux, cache, captures, photos, courrier, sauvegardes, `secret.key`, "
                     "`service.token`.",
    "paths.data_dir": "Données de référence construites pour la région.",
    "paths.routing_dir": "Graphe de routage et zones de temps de trajet.",
    "paths.db": "Base des annonces (reconstructible).",
    "paths.dashboard_db": "Base du foyer : membres, sessions, réglages, notes (non reconstructible).",
    "paths.captures_dir": "Pages envoyées par l'extension.",
    "paths.photos_dir": "Photos des annonces.",
    "paths.mail_dir": "Courriels d'alerte relevés.",
    "paths.log_dir": "Journaux des commandes.",
    "paths.cache_dir": "Cache.",
    "paths.backup_dir": "Sauvegardes faites par les migrations.",
    "paths.capture_config": "Configuration de capture de l'extension.",
    "paths.lock_file": "Verrou de `collect`.",
    "paths.criteria_dir": "Criteria written on the server (`<slug>/criterion.toml`), read by the scheduled tasks "
                          "only. Default: `criteria/` next to `affut.toml`.",
    "auth": "Sessions et invitations.",
    "auth.session_days": "Durée maximale d'une session.",
    "auth.session_idle_days": "Durée maximale sans activité.",
    "auth.bootstrap_ttl_hours": "Validité du lien d'amorçage du propriétaire.",
    "auth.invitation_ttl_hours": "Validité par défaut d'une invitation.",
    "auth.providers": "Fournisseurs SSO, un par sous-table. Au moins un si la table est présente.",
    "auth.providers.<clé>": "`<clé>` figure dans l'URL de retour `<public_url>auth/callback/<clé>`.",
    "auth.providers.<clé>.preset": "Préréglage du fournisseur.",
    "auth.providers.<clé>.client_id": "Identifiant client. Le secret vient de `AFFUT_AUTH_<CLÉ>_CLIENT_SECRET`.",
    "auth.providers.<clé>.label": "Texte du bouton de connexion.",
    "auth.providers.<clé>.issuer": "Émetteur OIDC (découverte par `<issuer>/.well-known/openid-configuration`). "
                                   "Obligatoire avec `oidc`.",
    "auth.providers.<clé>.scopes": "Scopes demandés.",
    "auth.providers.<clé>.tenant": "Microsoft seulement : `common`, `consumers`, `organizations` ou un identifiant "
                                   "de locataire.",
    "auth.providers.<clé>.base_url": "GitLab auto-hébergé.",
    "auth.providers.<clé>.team_id": "Apple seulement (obligatoire).",
    "auth.providers.<clé>.key_id": "Apple seulement (obligatoire).",
    "auth.providers.<clé>.private_key_file": "Apple : fichier `.p8`. Ou `AFFUT_AUTH_<CLÉ>_PRIVATE_KEY`.",
    "auth.providers.<clé>.trust_email": "Tient l'adresse pour vérifiée sans `email_verified`.",
    "auth.providers.<clé>.allow_http_issuer": "Accepte un émetteur en http, vers `localhost` seulement.",
    "auth.legacy_basic": "Transition depuis une installation protégée par mot de passe nginx.",
    "auth.legacy_basic.enabled": "Accepte l'accès basique vérifié par le proxy, sur `api/capture` seulement.",
    "auth.legacy_basic.logins": "Identifiant basique vers identifiant de membre.",
    "auth.legacy_basic.logins.<clé>": "Identifiant de membre (`p1`, `p2` ou `m_…`).",
    "region": "Région de recherche.",
    "region.preset": "Dossier de `regions/`, ou `custom`.",
    "region.packs": "Packs de pays actifs (`packs/<id>/`).",
    "region.timezone": "Fuseau horaire.",
    "region.custom": "Description de la région quand `preset = \"custom\"` (mêmes clés que `region.toml`).",
    "sources": "Sources d'annonces.",
    "sources.enabled": "Sources lancées par `collect`.",
    "sources.jinka": "Source Jinka. Jeton : `AFFUT_JINKA_TOKEN`.",
    "sources.jinka.token_file": "Ancien fichier `KEY=valeur` du jeton (accepté, avec un avertissement).",
    "sources.jinka.api": "URL de l'API.",
    "sources.jinka.recheck_hours": "Délai avant de redemander si une annonce sortie de la liste est en ligne.",
    "sources.jinka.assumed_geo_precision_m": "Précision supposée des coordonnées.",
    "sources.mail": "Boîte des alertes. Identifiants : `AFFUT_IMAP_USER`, `AFFUT_IMAP_PASSWORD`.",
    "sources.mail.host": "Serveur IMAP (IMAPS).",
    "sources.mail.port": "Port IMAPS.",
    "sources.mail.tls_hostname": "Nom attendu dans le certificat, s'il diffère de `host`.",
    "sources.mail.authserv_id": "Identifiant du serveur dans `Authentication-Results` (contrôle de l'expéditeur).",
    "sources.mail.folders": "Dossiers relevés.",
    "sources.mail.sites": "Sites dont les alertes sont lues.",
    "sources.mail.env_file": "Ancien fichier `KEY=valeur` des identifiants (accepté, avec un avertissement).",
    "enrich": "Complément des fiches par un modèle d'IA.",
    "enrich.enabled": "Faux : aucune commande n'appelle le modèle.",
    "enrich.backend": "`cli` : binaire `claude` sans interface. `api` : API Anthropic avec `ANTHROPIC_API_KEY`. "
                      "`openai` (ou `openai_compatible`) : tout serveur compatible OpenAI (chat completions), "
                      "y compris un serveur local Ollama, vLLM ou LM Studio.",
    "enrich.model": "Modèle. Obligatoire avec `api` et `openai` (identifiant complet).",
    "enrich.base_url": "Adresse du serveur du backend `openai` ; la requête part vers `<base_url>/chat/completions`.",
    "enrich.api_key_env": "Nom de la variable d'environnement qui contient la clé du backend `openai`. Sans clé, "
                          "aucun en-tête `Authorization` (serveur local) ; obligatoire avec l'adresse par défaut.",
    "enrich.claude_bin": "Binaire du backend `cli`, cherché dans le `PATH`.",
    "enrich.per_run_cap": "Annonces par passage.",
    "enrich.timeout_seconds": "Délai d'un appel.",
    "enrich.max_photos": "Photos envoyées par annonce.",
    "routing": "Moteur de routage local.",
    "routing.enabled": "Faux : estimation à vol d'oiseau.",
    "journeys": "Trajets en transports en commun.",
    "journeys.enabled": "Faux : pas de trajet porte à porte.",
    "household": "Graine du foyer : copiée en base au premier démarrage, ignorée ensuite.",
    "advanced": "Surcharges des paramètres d'algorithme.",
    "advanced.<clé>": "Section de `app/appart/defaults.toml`, de la région ou d'un pack.",
    "advanced.criteria": "Critères personnalisés décrits en une phrase (`python -m appart criteria`).",
    "advanced.criteria.max_active": "Critères personnalisés actifs par foyer (archivés et inactifs non comptés).",
    "advanced.criteria.batch_size": "Annonces par appel au modèle (`1` : une annonce par appel).",
    "advanced.criteria.per_run_cap": "Appels au modèle par passage de `python -m appart criteria`.",
    "advanced.criteria.timeout_seconds": "Délai d'un appel.",
    "advanced.criteria.min_confidence": "Sous ce seuil de confiance, la réponse compte comme inconnue.",
    "advanced.criteria.tests_per_day": "Essais par jour depuis la page Réglages (un appel chacun).",
    "advanced.criteria.test_sample": "Annonces d'un essai.",
    "advanced.criteria.max_description_chars": "Caractères de description envoyés par annonce.",
    "advanced.criteria.model": "Modèle du backend `cli` ; avec `api`, c'est `enrich.model`.",
    "advanced.criteria.photo_per_run_cap": "Model calls `photos` and `plan` per run.",
    "advanced.criteria.calls_per_day": "Every model call of the household's criteria in one day.",
    "advanced.criteria.max_photos": "Photos per `photos` call, at most.",
    "advanced.criteria.max_model": "Active criteria with a question read by a model (former name `max_active`).",
    "advanced.criteria.max_total": "Active criteria of the household, every origin.",
    "advanced.criteria.module_seconds": "Total run time of the local criterion modules per run.",
}

DERIVED = {
    "server.internal_url": "`\"http://127.0.0.1:<port>\"`",
    "auth.providers.<clé>.label": "nom du préréglage",
    "auth.providers.<clé>.issuer": "selon le préréglage",
    "auth.providers.<clé>.scopes": "`[\"openid\", \"email\", \"profile\"]` ; GitHub : `[\"read:user\", "
                                   "\"user:email\"]`",
    "auth.providers.<clé>.tenant": "`\"common\"`",
    "auth.providers.<clé>.base_url": "`\"https://gitlab.com\"`",
    "auth.providers.<clé>.trust_email": "`false`",
    "auth.providers.<clé>.allow_http_issuer": "`false`",
    "region.timezone": "celui du préréglage",
    "enrich.model": "`\"sonnet\"` avec `cli`",
    "enrich.base_url": "`\"https://api.openai.com/v1\"`",
    "enrich.api_key_env": "`\"OPENAI_API_KEY\"`",
    "sources.jinka.api": "`\"https://api.jinka.fr/apiv2\"`",
    "paths.criteria_dir": "`criteria/` next to `affut.toml`",
}
for _k, _v in deploy.read_toml(deploy.DEFAULTS_FILE)["criteria"].items():           # layer 1, overridable here
    DERIVED[f"advanced.criteria.{_k}"] = "`" + json.dumps(_v, ensure_ascii=False) + "`"
for _name, _file in deploy.UNDER_VAR.items():
    DERIVED[f"paths.{_name}"] = f"`<var_dir>/{_file}`"
for _k, _v in deploy.read_toml(deploy.DEFAULTS_FILE)["sources"]["jinka"].items():   # layer 1, overridable here
    DERIVED[f"sources.jinka.{_k}"] = "`" + json.dumps(_v, ensure_ascii=False) + "`"

TYPES = {"string": "texte", "integer": "entier", "number": "nombre", "boolean": "booléen", "object": "table",
         "array": "liste"}


def _code(v) -> str:
    return "`" + json.dumps(v, ensure_ascii=False) + "`"


def _default(path: str):
    if path in DERIVED:
        return DERIVED[path]
    node = deploy.DEFAULTS
    if path.startswith("sources.mail."):
        node = deploy.MAIL_DEFAULTS
        path = path.removeprefix("sources.mail.")
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return "—"
        node = node[part]
    if isinstance(node, dict):
        return ""
    return _code(node)


def _type_and_rule(node: dict, defs: dict) -> tuple[str, str]:
    rules = []
    if "$ref" in node:
        name = node["$ref"].rsplit("/", 1)[-1]
        node = {**defs[name], **{k: v for k, v in node.items() if k != "$ref"}}
        if name == "url":
            return "URL", "http(s)"
        if name == "path":
            return "chemin", ""
        if name == "member_id":
            return "texte", "`p1`, `p2` ou `m_…`"
    if "const" in node:
        return "entier", f"vaut {_code(node['const'])}"
    if "enum" in node:
        return "texte", " \\| ".join(_code(v) for v in node["enum"])
    t = TYPES.get(node.get("type"), node.get("type") or "table")
    if node.get("type") == "array":
        items = node.get("items") or {}
        if "enum" in items:
            rules.append("parmi " + ", ".join(_code(v) for v in items["enum"]))
        if items.get("pattern"):
            rules.append(f"éléments : `{items['pattern']}`")
        if node.get("minItems"):
            rules.append(f"au moins {node['minItems']}")
        if node.get("uniqueItems"):
            rules.append("sans doublon")
    for k, word in (("minimum", "≥"), ("maximum", "≤")):
        if k in node:
            rules.append(f"{word} {node[k]}")
    if node.get("pattern"):
        rules.append(f"`{node['pattern']}`")
    if node.get("maxLength"):
        rules.append(f"{node['maxLength']} caractères au plus")
    if node.get("required"):
        rules.append("exige " + ", ".join(f"`{r}`" for r in node["required"]))
    if node.get("propertyNames", {}).get("pattern"):
        rules.append(f"noms : `{node['propertyNames']['pattern']}`")
    if node.get("minProperties"):
        rules.append(f"au moins {node['minProperties']} entrée")
    return t, ", ".join(rules)


def rows() -> list[tuple[str, str, str, str, str]]:
    sch = deploy.schema("affut")
    defs = sch.get("$defs", {})
    out = []

    def walk(node: dict, path: str) -> None:
        if "$ref" in node and node["$ref"].endswith("/provider"):
            node = defs["provider"]
        t, rule = _type_and_rule(node, defs)
        if path:
            out.append((path, t, _default(path), rule, ROLES.get(path, "")))
        for k, v in (node.get("properties") or {}).items():
            walk(v, f"{path}.{k}" if path else k)
        ap = node.get("additionalProperties")
        if isinstance(ap, dict):
            walk(ap, f"{path}.<clé>")

    walk(sch, "")
    return out


def table() -> str:
    lines = ["| Clé | Type | Défaut | Contraintes | Rôle |", "|---|---|---|---|---|"]
    for path, t, default, rule, role in rows():
        key = f"**`[{path}]`**" if t == "table" else f"`{path}`"
        cells = [key, t, default, rule, role]
        lines.append("| " + " | ".join(c if c else " " for c in cells).replace("  ", " ") + " |")
    return "\n".join(lines) + "\n"


def block() -> str:
    return f"{BEGIN}\n\n{table()}\n{END}"


def write() -> None:
    text = DOC.read_text(encoding="utf-8")
    start, end = text.index(BEGIN), text.index(END) + len(END)
    DOC.write_text(text[:start] + block() + text[end:], encoding="utf-8")


if __name__ == "__main__":
    if "--write" in sys.argv[1:]:
        write()
        print(f"written: {DOC}")
    else:
        sys.stdout.write(table())
