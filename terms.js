(function () {
  var KEY = "lightreceipt_terms_accepted";
  function $(id) { return document.getElementById(id); }
  function openTerms() {
    var el = $("terms-overlay");
    if (el) el.classList.add("open");
  }
  function closeTerms() {
    var el = $("terms-overlay");
    if (el) el.classList.remove("open");
  }
  function acceptTerms() {
    try { localStorage.setItem(KEY, "1"); } catch (err) { /* keep the gate closed for this visit */ }
    var bar = $("terms-banner");
    if (bar) bar.classList.remove("open");
    closeTerms();
  }
  function init() {
    var openBtn = $("terms-open");
    if (openBtn) openBtn.addEventListener("click", function (event) {
      event.preventDefault();
      openTerms();
    });
    var readBtn = $("terms-read");
    if (readBtn) readBtn.addEventListener("click", openTerms);
    var readBar = $("terms-read-bar");
    if (readBar) readBar.addEventListener("click", openTerms);
    var got = $("terms-got");
    if (got) got.addEventListener("click", acceptTerms);
    var agree = $("terms-agree");
    if (agree) agree.addEventListener("click", acceptTerms);
    var overlay = $("terms-overlay");
    if (overlay) overlay.addEventListener("click", function (event) {
      if (event.target === overlay) closeTerms();
    });
    if (new URLSearchParams(location.search).get("measure")) return;
    var accepted = false;
    try { accepted = localStorage.getItem(KEY) === "1"; } catch (err) { accepted = false; }
    if (!accepted) {
      if (overlay) overlay.classList.add("open");
      var bar = $("terms-banner");
      if (bar) bar.classList.add("open");
    }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
