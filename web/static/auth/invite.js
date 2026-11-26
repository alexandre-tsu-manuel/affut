// auth/invite and auth/bootstrap: the invitation is in the fragment (#t=afi_…), never sent in a URL. It is removed
// from the address bar at once, checked by POST auth/invite/accept (not consumed: the login that follows consumes it).
"use strict";
(function () {
  const { root, providerButtons } = window.AffutAuth;
  const status = document.getElementById("status");
  const title = document.getElementById("title");
  const form = document.getElementById("claim-form");
  const claim = document.getElementById("claim");
  const list = document.getElementById("providers");
  const token = new URLSearchParams(location.hash.slice(1)).get("t");
  history.replaceState(null, "", location.pathname + location.search);
  const ROLES = { owner: "propriétaire", member: "membre", viewer: "lecteur" };
  const REASONS = {
    used: "Cette invitation a déjà servi.", revoked: "Cette invitation a été annulée.",
    expired: "Cette invitation a expiré. Demandez-en une nouvelle.", unknown: "Ce lien d'invitation n'est pas valable.",
  };

  function fail(text) {
    title.textContent = "Invitation non valable";
    status.textContent = text;
    status.className = "error";
    form.hidden = true;
    list.hidden = true;
  }

  function accept(memberId) {
    const body = { token };
    if (memberId) body.member_id = memberId;
    return fetch(root + "auth/invite/accept", {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify(body),
    }).then((r) => r.json().then((d) => ({ ok: r.ok, status: r.status, d })));
  }

  function showProviders(d) {
    status.textContent = "Connectez-vous pour rejoindre le foyer en tant que " + (ROLES[d.role] || d.role) + ".";
    document.getElementById("restricted").hidden = !d.email_restricted;
    form.hidden = true;
    providerButtons(list, d.providers || [], null);
    list.hidden = false;
  }

  if (!token) { fail(REASONS.unknown); return; }
  accept(null).then(({ ok, status: code, d }) => {
    if (!ok) { fail(code === 429 ? "Trop d'essais. Réessayez dans une minute." : (REASONS[d.reason] || REASONS.unknown)); return; }
    if (!d.bootstrap || !(d.claimable || []).length) { showProviders(d); return; }
    title.textContent = "Premier propriétaire";
    status.textContent = "Ce lien fait de vous le propriétaire du foyer.";
    const options = [...d.claimable, { id: "new", name: "Un nouveau membre" }];
    options.forEach((m, i) => {
      const label = document.createElement("label");
      const input = document.createElement("input");
      input.type = "radio"; input.name = "member"; input.value = m.id; input.checked = i === 0;
      const span = document.createElement("span");
      span.textContent = m.name;
      label.append(input, span);
      claim.append(label);
    });
    form.hidden = false;
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const chosen = form.querySelector("input[name=member]:checked");
      accept(chosen && chosen.value !== "new" ? chosen.value : null).then(({ ok, d: d2 }) => {
        if (!ok) { fail(REASONS[d2.reason] || REASONS.unknown); return; }
        showProviders(d2);
      });
    });
  }).catch(() => fail("Le serveur ne répond pas. Réessayez dans un instant."));
})();
