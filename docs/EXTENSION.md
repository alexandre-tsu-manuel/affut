# Chrome extension

The extension (folder [`extension/`](../extension), Manifest V3, version 0.6.0) copies to **your** Affût server the
listing and search pages that you open yourself on the supported sites: text, data embedded in the page, and photos.
It complements the listings that arrive through e-mail alerts, which give few details. Nothing is sent anywhere but
your server.

Supported sites: Leboncoin and SeLoger from installation; PAP and other sites only after you click
« Autoriser … » ("Allow …") in the extension's popup, then grant the permission Chrome asks for.

## Installing

1. Open the `ext/` page of your Affût (`https://affut.example.org/ext/`) and download the `.zip` file. It is produced
   by `python3 extension/build.py` (done by the Docker image; run it once yourself without Docker).
2. Unzip it: you get an `affut-extension` folder, which you keep.
3. In Chrome, at `chrome://extensions`, turn on "Developer mode", then "Load unpacked" and choose that folder. The
   extension is not published on the Chrome Web Store.
4. In Affût, create an **API token** for the extension (your account, « Jetons d'API », "API tokens"). It starts with
   `afm_`, is 47 characters long and is shown only once. It requires the `member` or owner role: a read-only member
   (`viewer`) has none.
5. In the extension's settings (they open by themselves on installation): enter the address of your server (your
   `public_url`, without `ext/`), paste the token, click « Tester la connexion » ("Test the connection"). Chrome asks
   for access to that address: accept. The extension then shows the name under which Affût recognises you.

Updating: download the `.zip` again, replace the folder, then click the extension's reload arrow in
`chrome://extensions`.

## What the token does

- It is used to send captures and to read what the extension needs (scope `capture`): capture configuration and
  state, your name, and the names and colours of the household members. It gives no access to listings, notes,
  settings or e-mail addresses, and can neither create nor list tokens.
- It is sent in the `Authorization: Bearer` header, never in a URL. The server keeps only a hash of it, plus its first
  12 characters so that you can recognise it in the list.
- Each member has their own (at most twenty active); the server attributes each capture to its author.
- Lifetime: unlimited by default, or a number of days chosen at creation.
- Revocation at any time from Affût; the extension then shows « Jeton refusé » ("Token refused"). The owner can revoke
  the tokens of every member. Deactivating a member, or switching them to `viewer`, also revokes their tokens.

## What is captured and what is not

- Captured: the listing and results pages of the supported sites, at the moment you display them.
- Never captured: private pages (account, messages, payment). This list is built into the extension; the
  configuration sent by the server can only extend it.
- The capture configuration (address patterns, selectors, stop rules) comes from the server
  (`GET api/capture/config`). It is data checked by the extension, not code; an invalid configuration is ignored. It
  can neither change the server's address nor make the extension act on a site you have not allowed.

## Automatic browsing ("autopilot")

Off by default. It turns on for a site only when both of the following conditions are met:

1. the household's owner has declared, in Affût's Réglages (settings) page, section « Parcours automatique de
   l'extension », that the household has the **site's permission** for automated browsing; the server then serves
   `autopilot.allowed = true` for that site;
2. you have ticked, in the extension's settings, your own declaration for that site. It is sent to the server and can
   be unticked at any time (browsing of that site stops at once).

Even then, you start it yourself, site by site, from the extension's popup; it never starts on its own. It keeps to a
pace and to caps per session and per day, and stops without trying anything if the site asks for a verification. Use
this mode only if the site expressly allows you to ([SOURCES.md](SOURCES.md)).

## Developing

```sh
cd extension && node --test              # unit tests, no network
python3 extension/build.py               # rebuilds the .zip served by ext/
python3 extension/build.py --builtin     # copies the built-in configuration again from web/dash/capture_config.json
```

The end-to-end test (`extension/tests/e2e/`) starts a local test server and Chrome; continuous integration does not
run it.
