# Connexion par SSO

Affût n'a pas de mot de passe : chaque membre se connecte avec un compte qu'il a déjà chez un fournisseur
d'identité. Vous créez une « application » chez ce fournisseur, puis vous déclarez son identifiant dans `affut.toml`
et son secret dans le fichier d'environnement.

## Principe commun

1. Choisissez une **clé** pour le fournisseur : `[a-z][a-z0-9_]`, 24 caractères au plus (`google`, `microsoft`,
   `sso`…). Elle apparaît dans l'URL de retour et dans le nom de la variable du secret. Ne la changez plus une fois
   des membres connectés : leurs comptes sont rattachés à cette clé, et il faudrait les inviter à nouveau.
2. L'**URL de retour** (redirect URI, callback URL) à déclarer chez le fournisseur est exactement :

   ```
   <public_url>auth/callback/<clé>
   ```

   Avec `public_url = "https://affut.example.org/"` et la clé `google` :
   `https://affut.example.org/auth/callback/google`. Derrière un préfixe (`https://example.org/affut/`) :
   `https://example.org/affut/auth/callback/google`. La commande `appart config show` affiche, pour chaque
   fournisseur, la valeur `callback_url` à copier.
3. Dans `affut.toml` :

   ```toml
   [auth.providers.google]
   preset = "google"                      # google | microsoft | apple | gitlab | github | oidc
   client_id = "…"
   # label = "Google"                     # texte du bouton
   ```

4. Dans le fichier d'environnement : `AFFUT_AUTH_GOOGLE_CLIENT_SECRET=…` (la clé en capitales).
5. Redémarrez le serveur. La page de connexion affiche un bouton par fournisseur.

Vous pouvez déclarer plusieurs fournisseurs ; chaque membre utilise celui qu'il veut. Un compte n'entre dans le foyer
que par une invitation (ou le lien d'amorçage du propriétaire) : déclarer un fournisseur ne donne accès à personne.

Ce qu'Affût lit chez le fournisseur : l'identifiant stable du compte (`sub` ; l'identifiant numérique chez GitHub),
le nom affiché et l'adresse e-mail. Le compte est reconnu par la clé du fournisseur et cet identifiant, jamais par
l'adresse. L'adresse est enregistrée et visible du propriétaire et du membre lui-même ; elle ne sert qu'aux
invitations restreintes à une adresse, et seulement si le fournisseur la déclare vérifiée.

## Google

1. Ouvrez la console Google Cloud (console.cloud.google.com), créez un projet (ou prenez-en un).
2. « API et services », « Écran de consentement OAuth » (Google Auth Platform) : type **Externe**, nom de
   l'application, adresse d'assistance. Scopes : `openid`, `email`, `profile` (aucun scope sensible). Tant que
   l'application est en mode « test », ajoutez les adresses des membres comme utilisateurs de test, ou publiez-la.
3. « Identifiants », « Créer des identifiants », « ID client OAuth », type **Application Web**.
4. « URI de redirection autorisés » : `https://affut.example.org/auth/callback/google`.
5. Copiez l'ID client dans `client_id` et le code secret dans `AFFUT_AUTH_GOOGLE_CLIENT_SECRET`.

```toml
[auth.providers.google]
preset = "google"
client_id = "1234567890-exemple.apps.googleusercontent.com"
```

## Microsoft (Entra ID, comptes personnels et professionnels)

1. Ouvrez le centre d'administration Microsoft Entra (entra.microsoft.com), « Inscriptions d'applications »,
   « Nouvelle inscription ».
2. Types de comptes : « Comptes dans un annuaire organisationnel et comptes Microsoft personnels » pour accepter
   les deux (correspond à `tenant = "common"`, la valeur par défaut).
3. URI de redirection : plateforme **Web**, `https://affut.example.org/auth/callback/microsoft`.
4. « Certificats et secrets », « Nouveau secret client » : copiez la **valeur** (pas l'identifiant du secret) dans
   `AFFUT_AUTH_MICROSOFT_CLIENT_SECRET`. Notez sa date d'expiration : il faudra le renouveler.
5. L'« ID d'application (client) » de la page Vue d'ensemble va dans `client_id`.
6. Pour les invitations restreintes à une adresse avec un compte professionnel : « Configuration du jeton »,
   ajoutez la revendication facultative `xms_edov` au jeton d'ID. Sans elle, l'adresse d'un compte professionnel
   n'est pas tenue pour vérifiée (celle d'un compte personnel l'est).

```toml
[auth.providers.microsoft]
preset = "microsoft"
client_id = "00000000-0000-0000-0000-000000000000"
# tenant = "common"        # ou "consumers", "organizations", ou l'identifiant de votre annuaire
```

## GitHub

1. Sur GitHub : Settings, Developer settings, **OAuth Apps**, « New OAuth App » (une GitHub App ne convient pas).
2. Homepage URL : votre `public_url`. Authorization callback URL :
   `https://affut.example.org/auth/callback/github` (GitHub n'en accepte qu'une par application).
3. « Generate a new client secret » : copiez-le dans `AFFUT_AUTH_GITHUB_CLIENT_SECRET` ; le « Client ID » va dans
   `client_id`.

GitHub n'est pas un fournisseur OIDC : Affût lit le compte par l'API (`/user`, `/user/emails`), avec les scopes
`read:user` et `user:email`. L'adresse retenue est l'adresse principale et vérifiée.

```toml
[auth.providers.github]
preset = "github"
client_id = "Iv1.0123456789abcdef"
```

## GitLab (gitlab.com ou auto-hébergé)

1. Sur GitLab : préférences de l'utilisateur, **Applications** (ou, pour une instance, Admin, Applications).
2. Redirect URI : `https://affut.example.org/auth/callback/gitlab`. Cochez « Confidential ». Scopes : `openid`,
   `email`, `profile`.
3. « Application ID » dans `client_id`, « Secret » dans `AFFUT_AUTH_GITLAB_CLIENT_SECRET`.

```toml
[auth.providers.gitlab]
preset = "gitlab"
client_id = "…"
# base_url = "https://gitlab.affut.example.org"   # instance auto-hébergée (https obligatoire)
```

## Apple (non testé)

**Non testé** : ce préréglage n'a été essayé qu'avec un faux fournisseur dans les tests, faute de compte
développeur Apple (payant). Il suit la documentation publique de « Sign in with Apple ». Signalez ce qui ne marche pas.

1. Sur developer.apple.com, « Certificates, Identifiers & Profiles » : un **App ID** avec la capacité « Sign in with
   Apple ».
2. Un **Services ID** : son identifiant (par exemple `org.example.affut.web`) est le `client_id`. Configurez « Sign in
   with Apple » : domaine `affut.example.org`, Return URL `https://affut.example.org/auth/callback/apple`. Apple
   exige https et refuse `localhost`.
3. Une **Key** avec « Sign in with Apple » : téléchargez le fichier `.p8` (une seule fois possible). Notez son Key ID
   et votre Team ID (en haut à droite du compte).
4. Apple répond par un formulaire `POST` (`response_mode=form_post`) : c'est prévu par Affût, rien à régler.

```toml
[auth.providers.apple]
preset = "apple"
client_id = "org.example.affut.web"
team_id = "ABCDE12345"
key_id = "FGHIJ67890"
private_key_file = "/etc/affut/apple-signin.p8"   # ou le contenu PEM dans AFFUT_AUTH_APPLE_PRIVATE_KEY
```

Le secret client d'Apple est un jeton signé par cette clé ; Affût le fabrique lui-même : pas de
`AFFUT_AUTH_APPLE_CLIENT_SECRET`. Apple ne donne le nom qu'à la première connexion et peut masquer l'adresse
(relais `privaterelay.appleid.com`).

## Fournisseur OIDC auto-hébergé (Keycloak, Authentik, Authelia, Zitadel, Kanidm…)

Tout serveur conforme à OpenID Connect Discovery convient.

1. Créez un client **confidentiel** (avec secret), flux « authorization code », PKCE S256 accepté.
2. URI de redirection : `https://affut.example.org/auth/callback/sso` (si la clé est `sso`).
3. Scopes : `openid`, `email`, `profile`.
4. Relevez l'**issuer** : l'URL dont `<issuer>/.well-known/openid-configuration` répond, et que ce document déclare
   lui-même dans `issuer`. Exemples : Keycloak `https://sso.example.org/realms/<realm>`, Authentik
   `https://sso.example.org/application/o/<slug>/`.

```toml
[auth.providers.sso]
preset = "oidc"
client_id = "affut"
issuer = "https://sso.affut.example.org/realms/foyer"
label = "SSO du foyer"
# trust_email = true          # si le serveur n'émet pas email_verified et que vous vous fiez à ses adresses
```

Secret : `AFFUT_AUTH_SSO_CLIENT_SECRET`. L'issuer doit être en https (sauf `allow_http_issuer = true` vers
`localhost`, pour des essais). Affût ne suit aucune redirection vers l'issuer et n'accepte que des points d'accès
https.

## Vérifier

1. `appart config check` : aucune erreur.
2. `appart config show` : chaque fournisseur a sa `callback_url` et `client_secret` apparaît masqué (présent).
3. Ouvrez `<public_url>auth/login` : un bouton par fournisseur. Une connexion sans invitation doit finir sur la page
   « Ce compte n'est pas invité dans ce foyer » : c'est le comportement attendu.
