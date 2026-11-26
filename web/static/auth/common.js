// Shared by the login pages: the relative root of the application and a list of provider buttons.
// Text is always inserted with textContent (never markup).
"use strict";
window.AffutAuth = (function () {
  const root = document.body.dataset.root || "";
  function providerButtons(list, providers, next) {
    list.replaceChildren();
    for (const p of providers) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.className = "btn";
      let href = root + "auth/login/" + encodeURIComponent(p.id);
      if (next) href += "?next=" + encodeURIComponent(next);
      a.href = href;
      a.textContent = "Continuer avec " + p.label;
      li.append(a);
      list.append(li);
    }
  }
  return { root, providerButtons };
})();
