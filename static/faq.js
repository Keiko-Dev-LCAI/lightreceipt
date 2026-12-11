(function () {
  var openBtn = document.getElementById("ask-open");
  var overlay = document.getElementById("ask-overlay");
  var closeBtn = document.getElementById("ask-close");
  var form = document.getElementById("ask-form");
  var input = document.getElementById("ask-q");
  var log = document.getElementById("ask-log");
  var sendBtn = document.getElementById("ask-send");
  if (!openBtn || !overlay || !form || !input || !log) return;

  var allowed = {
    "https://x.com/KeikoDevLCAI": true,
    "https://orcamail.ai": true
  };

  function openPanel() {
    overlay.hidden = false;
    input.focus();
  }

  function closePanel() {
    overlay.hidden = true;
  }

  function addText(className, text) {
    var line = document.createElement("p");
    line.className = className;
    line.textContent = text;
    log.appendChild(line);
    return line;
  }

  function addAnswer(payload) {
    var block = document.createElement("div");
    block.className = "ask-answer";
    var source = payload && payload.source;
    var tag = source === "faq" ? "From the FAQ" : (source === "ai-from-faq" ? "AI answer from the FAQ" : "");
    if (tag) {
      var mark = document.createElement("p");
      mark.className = "ask-tag";
      mark.textContent = tag;
      block.appendChild(mark);
    }
    var body = document.createElement("p");
    body.textContent = (payload && payload.answer) || "The Ask box could not get an answer.";
    block.appendChild(body);
    var links = (payload && payload.links) || [];
    links.forEach(function (item) {
      if (!item || !allowed[item.href]) return;
      var anchor = document.createElement("a");
      anchor.href = item.href;
      anchor.target = "_blank";
      anchor.rel = "noopener";
      anchor.textContent = item.label || item.href;
      block.appendChild(anchor);
    });
    log.appendChild(block);
    log.scrollTop = log.scrollHeight;
  }

  openBtn.addEventListener("click", openPanel);
  if (closeBtn) closeBtn.addEventListener("click", closePanel);
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !overlay.hidden) closePanel();
  });

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    var text = input.value.trim();
    if (!text) return;
    input.value = "";
    addText("ask-user", text);
    var base = String(window.LIGHTRECEIPT_API_BASE || "").replace(/\/$/, "");
    if (!base) {
      addText("ask-answer", "The Ask box is not configured.");
      return;
    }
    if (sendBtn) sendBtn.disabled = true;
    fetch(base + "/api/faq", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: text })
    }).then(function (res) {
      return res.json().then(function (payload) {
        return { ok: res.ok, status: res.status, payload: payload };
      });
    }).then(function (result) {
      if (!result.ok) {
        var message = (result.payload && result.payload.error) || "The Ask box could not get an answer.";
        addText("ask-answer", message);
        return;
      }
      addAnswer(result.payload);
    }).catch(function () {
      addText("ask-answer", "The Ask box could not reach the server.");
    }).then(function () {
      if (sendBtn) sendBtn.disabled = false;
    });
  });
})();
