/* Batch, ledger, and the one bundle. Rows run one at a time. Verify is verify.js. */
const LEDGER_KEY = "lightreceipt.ledger.v1";
const state = {
  config: null,
  wallet: "",
  signer: null,
  tx: "",
  signature: "",
  token: "",
  credited: 0,
  running: false,
  clearArmed: false,
  runRows: [],
};

const API_BASE = String(window.LIGHTRECEIPT_API_BASE || "").replace(/\/$/, "");
const MAX_PROMPT = 8000;
const TEMPLATES = [
  { group: "Agencies and ops", id: "product", name: "Product descriptions", line: "One sentence a client can check.", prompt: "Write one sentence describing this product: {row}", sample: "samples/agencies.csv" },
  { group: "Agencies and ops", id: "review", name: "Review summaries", line: "A short summary of one review.", prompt: "Summarize this review in one sentence: {row}", sample: "samples/agencies.csv" },
  { group: "Agencies and ops", id: "ticket", name: "Ticket tags", line: "A few tags for one support ticket.", prompt: "Suggest three short tags for this ticket: {row}", sample: "samples/agencies.csv" },
  { group: "Agencies and ops", id: "meeting", name: "Meeting-note summaries", line: "A short summary of one meeting note.", prompt: "Summarize this meeting note in one sentence: {row}", sample: "samples/agencies.csv" },
  { group: "Agencies and ops", id: "catalog", name: "Catalog cleanup", line: "A cleaned catalog line.", prompt: "Clean this catalog line into a short title: {row}", sample: "samples/agencies.csv" },
  { group: "Bookkeepers and finance", id: "category", name: "Transaction categories", line: "A category for one transaction line.", prompt: "Give this transaction a short category: {row}", sample: "samples/bookkeepers.csv" },
  { group: "Bookkeepers and finance", id: "invoice", name: "Invoice line summary", line: "A short note on one invoice line.", prompt: "Summarize this invoice line in one sentence: {row}", sample: "samples/bookkeepers.csv" },
  { group: "Bookkeepers and finance", id: "expense", name: "Expense line summary", line: "A short note on one expense line.", prompt: "Summarize this expense line in one sentence: {row}", sample: "samples/bookkeepers.csv" },
  { group: "Bookkeepers and finance", id: "statement", name: "Statement notes", line: "A first-pass note on one statement line.", prompt: "Write a first-pass note on this statement line: {row}", sample: "samples/bookkeepers.csv" },
  { group: "Legal", id: "clause", name: "Clause summary", line: "A short summary of one clause.", prompt: "Summarize this clause in one sentence: {row}", sample: "samples/legal.csv" },
  { group: "Legal", id: "document", name: "Document note", line: "A first-pass note on one document passage.", prompt: "Write a first-pass note on this passage: {row}", sample: "samples/legal.csv" },
  { group: "Insurance", id: "claim", name: "Claim-note summary", line: "A short summary of one claim note.", prompt: "Summarize this claim note in one sentence: {row}", sample: "samples/insurance.csv" },
  { group: "Insurance", id: "policy", name: "Policy-document summary", line: "A short summary of one policy passage.", prompt: "Summarize this policy passage in one sentence: {row}", sample: "samples/insurance.csv" },
  { group: "Compliance", id: "check", name: "Policy check", line: "A first-pass check of one text against the policy in the prompt.", prompt: "Policy: made-up shop rules. Say whether this text fits, in one sentence: {row}", sample: "samples/compliance.csv" },
  { group: "Your own", id: "own", name: "Write your own", line: "The row text is added at the end of your prompt.", prompt: "", sample: "samples/agencies.csv" },
];

function api(path) { return API_BASE + path; }

function currentTemplate() {
  const id = $("template") ? $("template").value : "";
  for (let i = 0; i < TEMPLATES.length; i++) {
    if (TEMPLATES[i].id === id) return TEMPLATES[i];
  }
  return TEMPLATES[0];
}

function fillTemplates() {
  const select = $("template");
  if (!select) return;
  select.innerHTML = "";
  let group = null;
  let box = null;
  TEMPLATES.forEach(function (item) {
    if (item.group !== group) {
      group = item.group;
      box = document.createElement("optgroup");
      box.label = group;
      select.appendChild(box);
    }
    const option = document.createElement("option");
    option.value = item.id;
    option.textContent = item.name;
    box.appendChild(option);
  });
}

function applyTemplate() {
  const item = currentTemplate();
  $("template-line").textContent = item.line;
  $("prompt").value = item.prompt;
}

function composePrompt(cell) {
  const prompt = ($("prompt").value || "").replace(/^\s+|\s+$/g, "");
  if (!prompt) return cell;
  if (prompt.indexOf("{row}") >= 0) return prompt.split("{row}").join(cell);
  return prompt + "\n" + cell;
}


function $(id) { return document.getElementById(id); }

function loadLedger() {
  try {
    const parsed = JSON.parse(localStorage.getItem(LEDGER_KEY) || "");
    if (parsed && Array.isArray(parsed.entries)) return parsed;
  } catch (err) { /* empty ledger */ }
  return { entries: [] };
}

function saveLedger(ledger) {
  localStorage.setItem(LEDGER_KEY, JSON.stringify(ledger));
  renderLedger();
}

function shortAddr(addr) {
  if (!addr) return "Not connected";
  return addr.slice(0, 6) + "…" + addr.slice(-4);
}

function setProgress(text) { $("progress").textContent = text; }

function setLine(id, text) {
  const el = $(id);
  if (!el) return;
  el.textContent = text || "";
}

function errorCode(err) {
  if (!err) return "";
  if (typeof err.code === "number") return err.code;
  if (err.code === "ACTION_REJECTED") return 4001;
  if (err.error && typeof err.error.code === "number") return err.error.code;
  if (err.info && err.info.error && typeof err.info.error.code === "number") return err.info.error.code;
  const msg = String(err.message || "");
  if (msg.indexOf("-32002") >= 0) return -32002;
  if (msg.indexOf("4001") >= 0) return 4001;
  return "";
}

function errorText(err) {
  const code = errorCode(err);
  if (code === -32002) return "MetaMask already has a connect request waiting. Click the MetaMask fox icon in your browser toolbar to approve it.";
  if (code === 4001) return "Connection cancelled.";
  const msg = String((err && (err.shortMessage || err.message)) || "").trim();
  if (!msg) return "Something went wrong.";
  return msg.length > 160 ? msg.slice(0, 160) : msg;
}

function clearStoredPayment() {
  [localStorage, sessionStorage].forEach(function (store) {
    if (!store) return;
    const keys = [];
    for (let i = 0; i < store.length; i++) keys.push(store.key(i));
    keys.forEach(function (key) {
      const low = String(key || "").toLowerCase();
      if (!low || low === LEDGER_KEY.toLowerCase() || low.indexOf("ledger") >= 0 || low.indexOf("terms") >= 0) return;
      const payment = low.indexOf("wallet") >= 0 || low.indexOf("signature") >= 0 || low.indexOf("token") >= 0 || /(^|[._-])tx($|[._-])/.test(low);
      if (payment && low.indexOf("lightreceipt") >= 0) store.removeItem(key);
    });
  });
}

function clearSession() {
  state.wallet = "";
  state.signer = null;
  state.tx = "";
  state.signature = "";
  state.token = "";
  state.credited = 0;
  clearStoredPayment();
  const connectBtn = $("connect");
  if (connectBtn) {
    connectBtn.hidden = false;
    connectBtn.disabled = false;
    connectBtn.textContent = "Connect Wallet";
  }
  setLine("wallet-status", "");
  refreshQuote();
}

async function disconnectWallet() {
  try {
    if (window.ethereum && window.ethereum.request) {
      await window.ethereum.request({ method: "wallet_revokePermissions", params: [{ eth_accounts: {} }] });
    }
  } catch (err) { /* wallet does not revoke, or the user dismissed it */ }
  clearSession();
}

function watchAccounts() {
  const eth = window.ethereum;
  if (!eth || eth.__lrWatch || !eth.on) return;
  eth.__lrWatch = true;
  eth.on("accountsChanged", async function (accounts) {
    const list = Array.isArray(accounts) ? accounts : [];
    if (!list.length) {
      clearSession();
      return;
    }
    const next = String(list[0] || "").toLowerCase();
    if (!next || next === state.wallet) return;
    state.tx = "";
    state.signature = "";
    state.token = "";
    state.credited = 0;
    clearStoredPayment();
    state.wallet = next;
    try {
      const provider = new ethers.BrowserProvider(window.ethereum);
      state.signer = await provider.getSigner();
    } catch (err) {
      state.signer = null;
      setLine("wallet-status", errorText(err));
    }
    refreshQuote();
  });
}

function parseCsv(text) {
  const rows = [];
  let row = [];
  let cell = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (quoted) {
      if (ch === '"') {
        if (text[i + 1] === '"') { cell += '"'; i += 1; }
        else quoted = false;
      } else cell += ch;
    } else if (ch === '"') quoted = true;
    else if (ch === ",") { row.push(cell); cell = ""; }
    else if (ch === "\n") { row.push(cell); rows.push(row); row = []; cell = ""; }
    else if (ch !== "\r") cell += ch;
  }
  if (cell.length || row.length) { row.push(cell); rows.push(row); }
  return rows.filter(function (item) { return item.some(function (value) { return String(value).trim(); }); });
}

function columnRows() {
  const parsed = parseCsv($("csv").value);
  if (parsed.length < 2) return [];
  const idx = Number($("column").value || 0);
  return parsed.slice(1).map(function (item) { return String(item[idx] || "").trim(); }).filter(Boolean);
}

function fillColumns() {
  const parsed = parseCsv($("csv").value);
  const select = $("column");
  select.innerHTML = "";
  const header = parsed[0] || ["column"];
  header.forEach(function (name, idx) {
    const option = document.createElement("option");
    option.value = String(idx);
    option.textContent = name || ("column " + (idx + 1));
    select.appendChild(option);
  });
  refreshQuote();
}

function refreshQuote() {
  const rows = columnRows();
  const asked = Math.max(0, Number($("rows-to-run").value || 0));
  const count = asked > 0 ? Math.min(asked, rows.length) : rows.length;
  $("row-count").textContent = String(rows.length);
  const price = state.config ? state.config.priceLcai : "0.025";
  $("price-line").textContent = price + " LCAI per row";
  const total = (Number(price) * count);
  const totalText = (Number.isFinite(total) ? total.toFixed(3) : "0.000") + " LCAI";
  $("total-line").textContent = totalText + " for " + count + " rows";
  $("pay").textContent = "Pay " + totalText;
  $("rows-left").textContent = state.credited + " rows left";
  $("wallet-label").textContent = shortAddr(state.wallet);
  const connectBtn = $("connect");
  const disconnectBtn = $("disconnect");
  const connected = !!state.wallet;
  if (connectBtn && connectBtn.textContent !== "Check MetaMask…") connectBtn.hidden = connected;
  if (disconnectBtn) disconnectBtn.hidden = !connected;
  const on = !!(state.config && state.config.paymentsOn);
  $("pay").disabled = !on || state.running || rows.length < 1;
  $("run").disabled = !on || state.running || !state.tx;
  $("use-tx").disabled = !on || state.running;
  $("payment-off").hidden = on;
  if (state.config) {
    $("chain-fee").textContent = "The server pays the " + state.config.chainFeeLcai + " LCAI chain fee.";
    $("model-line").textContent = state.config.model + (state.config.secondModel === "off" ? " only. Other models are off." : "");
  }
  const stepPay = $("step-pay");
  const stepRun = $("step-run");
  if (stepPay) stepPay.classList.toggle("is-locked", rows.length < 1);
  if (stepRun) stepRun.classList.toggle("is-locked", !state.tx);
}

function show(view) {
  document.querySelectorAll(".view").forEach(function (el) { el.hidden = true; });
  const panel = $("view-" + view);
  if (panel) panel.hidden = false;
  document.querySelectorAll(".nav-btn").forEach(function (btn) {
    btn.setAttribute("aria-current", btn.getAttribute("data-view") === view ? "page" : "false");
  });
}

async function loadConfig() {
  try {
    const res = await fetch(api("/api/config"));
    state.config = await res.json();
  } catch (err) {
    state.config = null;
    setProgress("The server did not answer.");
  }
  refreshQuote();
}

function onCsvText() { fillColumns(); }

async function onFile(event) {
  const file = event.target.files && event.target.files[0];
  if (!file) return;
  $("csv").value = await file.text();
  fillColumns();
}

async function loadSample() {
  const item = currentTemplate();
  const res = await fetch(item.sample);
  if (!res.ok) { setProgress("The sample did not load."); return; }
  $("csv").value = await res.text();
  fillColumns();
  setProgress("Sample rows are loaded. Nothing has been paid or run.");
}

async function connect() {
  const btn = $("connect");
  setLine("wallet-status", "");
  if (!window.ethereum) {
    setLine("wallet-status", "No wallet found. Install MetaMask, then reload.");
    return;
  }
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Check MetaMask…";
  }
  try {
    const provider = new ethers.BrowserProvider(window.ethereum);
    await provider.send("eth_requestAccounts", []);
    const net = await provider.getNetwork();
    if (Number(net.chainId) !== 9200) {
      try {
        await provider.send("wallet_switchEthereumChain", [{ chainId: "0x23f0" }]);
      } catch (err) {
        if (err && err.code === 4902) {
          await provider.send("wallet_addEthereumChain", [{
            chainId: "0x23f0",
            chainName: "Lightchain",
            nativeCurrency: { name: "LCAI", symbol: "LCAI", decimals: 18 },
            rpcUrls: ["https://rpc.mainnet.lightchain.ai"],
          }]);
        } else {
          setLine("wallet-status", "Switch the wallet to Lightchain.");
          return;
        }
      }
    }
    state.signer = await provider.getSigner();
    state.wallet = (await state.signer.getAddress()).toLowerCase();
    watchAccounts();
    setLine("wallet-status", "");
  } catch (err) {
    setLine("wallet-status", errorText(err));
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Connect Wallet";
    }
    refreshQuote();
  }
}

function payMessage(wallet, tx) {
  return "LightReceipt\nwallet:" + wallet.toLowerCase() + "\ntx:" + tx.toLowerCase();
}

async function signPayment(txHash) {
  const tx = txHash.toLowerCase();
  const signature = await state.signer.signMessage(payMessage(state.wallet, tx));
  const opened = await postJson(api("/api/pay"), { wallet: state.wallet, tx: tx, signature: signature });
  state.tx = opened.tx;
  state.signature = signature;
  state.token = opened.token || "";
  state.credited = Number(opened.rows || 0);
  refreshQuote();
  setProgress("Payment is open for " + state.credited + " rows.");
}

async function pay() {
  setLine("pay-status", "");
  const btn = $("pay");
  if (btn) btn.disabled = true;
  try {
    if (!state.config || !state.config.paymentsOn) { setLine("pay-status", "Payment check is not on."); return; }
    if (!state.signer) { setLine("pay-status", "Connect a wallet first."); return; }
    const count = Math.min(columnRows().length, Math.max(1, Number($("rows-to-run").value || 1)));
    if (count < 1) { setLine("pay-status", "Load a CSV and pick a column first."); return; }
    const value = ethers.parseUnits(state.config.priceLcai, 18) * BigInt(count);
    const sent = await state.signer.sendTransaction({ to: state.config.receive, value: value });
    const mined = await sent.wait();
    if (!mined || Number(mined.status) !== 1) { setLine("pay-status", "The payment did not confirm."); return; }
    try {
      await signPayment(sent.hash);
    } catch (err) {
      if (String(err.message || "").indexOf("already used") >= 0) {
        state.tx = sent.hash.toLowerCase();
        state.signature = await state.signer.signMessage(payMessage(state.wallet, state.tx));
        state.credited = count;
        setLine("pay-status", "This payment is already open. Remaining rows can still run.");
        return;
      }
      setLine("pay-status", errorText(err));
    }
  } catch (err) {
    setLine("pay-status", errorText(err));
  } finally {
    refreshQuote();
  }
}

async function useExisting() {
  setLine("pay-status", "");
  const btn = $("use-tx");
  if (btn) btn.disabled = true;
  try {
    if (!state.signer) { setLine("pay-status", "Connect a wallet first."); return; }
    const tx = ($("tx-existing").value || "").trim();
    if (!tx) { setLine("pay-status", "Paste the payment transaction."); return; }
    try {
      await signPayment(tx);
    } catch (err) {
      if (String(err.message || "").indexOf("already used") >= 0) {
        state.tx = tx.toLowerCase();
        state.signature = await state.signer.signMessage(payMessage(state.wallet, state.tx));
        state.token = "";
        state.credited = Math.max(1, Number($("rows-to-run").value || 1));
        setLine("pay-status", "This payment is already open. Remaining rows can still run.");
        return;
      }
      setLine("pay-status", errorText(err));
    }
  } catch (err) {
    setLine("pay-status", errorText(err));
  } finally {
    refreshQuote();
  }
}

async function postJson(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  let data = {};
  try { data = await res.json(); } catch (err) { data = {}; }
  if (!res.ok) {
    const error = new Error(data.error || "request failed");
    error.status = res.status;
    throw error;
  }
  return data;
}

function putEntry(entry) {
  const ledger = loadLedger();
  const idx = ledger.entries.findIndex(function (item) { return item.id === entry.id; });
  if (idx < 0) ledger.entries.push(entry);
  else ledger.entries[idx] = entry;
  saveLedger(ledger);
}

async function runBatch() {
  if (state.running) return;
  if (!state.config || !state.config.paymentsOn) { setProgress("Payment check is not on."); return; }
  if (!state.tx || (!state.signature && !state.token)) { setProgress("Pay for these rows first."); return; }
  const rows = columnRows().slice(0, Math.max(1, Number($("rows-to-run").value || 1)));
  const limit = Math.min(rows.length, state.credited || 0);
  if (limit < 1) { setProgress("No paid row remains."); return; }
  state.running = true;
  state.runRows = [];
  renderRun(state.runRows);
  refreshQuote();
  $("keep-open").hidden = false;
  for (let i = 0; i < limit; i++) {
    const entry = {
      id: String(Date.now()) + "-" + i,
      at: new Date().toISOString(),
      label: rows[i],
      model: state.config.model,
      fee: state.config.priceLcai,
      status: "waiting",
      receipt: null,
      sessionKey: "",
      answer: "",
    };
    putEntry(entry);
    state.runRows.push(entry);
    renderRun(state.runRows);
    setProgress("Row " + (i + 1) + " of " + limit + " is running. Keep this tab open.");
    try {
      const composed = composePrompt(rows[i]);
      if (composed.length > MAX_PROMPT) {
        entry.status = "failed";
        putEntry(entry);
        renderRun(state.runRows);
        setProgress("That row is longer than 8,000 characters.");
        break;
      }
      const body = await postJson(api("/api/jobs"), {
        wallet: state.wallet,
        tx: state.tx,
        signature: state.signature,
        token: state.token,
        prompt: composed,
        model: state.config.model,
      });
      entry.status = body.receipt && body.receipt.status ? body.receipt.status : "completed";
      entry.receipt = body.receipt || null;
      if (entry.receipt) {
        delete entry.receipt.sessionKey;
        delete entry.receipt.answer;
        delete entry.receipt.prompt;
      }
      entry.sessionKey = body.sessionKey || "";
      entry.answer = body.answer || "";
      state.credited = Math.max(0, state.credited - 1);
      putEntry(entry);
      renderRun(state.runRows);
    } catch (err) {
      entry.status = "failed";
      putEntry(entry);
      renderRun(state.runRows);
      if (err.status === 500) {
        setProgress("Row " + (i + 1) + " failed. That paid row was returned.");
        continue;
      }
      setProgress(err.message || "The run stopped.");
      break;
    }
  }
  downloadBundle(loadLedger().entries);
  state.running = false;
  refreshQuote();
  setProgress("The bundle has the receipts and the key files in separate folders.");
}

function csvCell(value) {
  const text = String(value == null ? "" : value);
  if (/[",\n]/.test(text)) return '"' + text.replace(/"/g, '""') + '"';
  return text;
}

function crc32(bytes) {
  let c = -1;
  for (let i = 0; i < bytes.length; i++) {
    c ^= bytes[i];
    for (let k = 0; k < 8; k++) c = (c >>> 1) ^ (0xedb88320 & -(c & 1));
  }
  return (~c) >>> 0;
}

function concatBytes(parts) {
  let len = 0;
  parts.forEach(function (part) { len += part.length; });
  const out = new Uint8Array(len);
  let offset = 0;
  parts.forEach(function (part) { out.set(part, offset); offset += part.length; });
  return out;
}

function storeZip(files) {
  const encoder = new TextEncoder();
  const localParts = [];
  const centralParts = [];
  let offset = 0;
  files.forEach(function (file) {
    const name = encoder.encode(file.name);
    const crc = crc32(file.data);
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint16(4, 20, true);
    local.setUint16(8, 0, true);
    local.setUint32(14, crc, true);
    local.setUint32(18, file.data.length, true);
    local.setUint32(22, file.data.length, true);
    local.setUint16(26, name.length, true);
    const central = new DataView(new ArrayBuffer(46));
    central.setUint32(0, 0x02014b50, true);
    central.setUint16(4, 20, true);
    central.setUint16(6, 20, true);
    central.setUint32(16, crc, true);
    central.setUint32(20, file.data.length, true);
    central.setUint32(24, file.data.length, true);
    central.setUint16(28, name.length, true);
    central.setUint32(42, offset, true);
    localParts.push(new Uint8Array(local.buffer), name, file.data);
    centralParts.push(new Uint8Array(central.buffer), name);
    offset += 30 + name.length + file.data.length;
  });
  const centralBytes = concatBytes(centralParts);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, files.length, true);
  end.setUint16(10, files.length, true);
  end.setUint32(12, centralBytes.length, true);
  end.setUint32(16, offset, true);
  return concatBytes(localParts.concat([centralBytes, new Uint8Array(end.buffer)]));
}

function bundleFiles(entries) {
  const encoder = new TextEncoder();
  const files = [];
  const lines = ["time,row,model,fee,status"];
  entries.forEach(function (entry, index) {
    const n = String(index + 1).padStart(3, "0");
    lines.push([entry.at, csvCell(entry.label), entry.model, entry.fee, entry.status].join(","));
    if (entry.receipt) {
      const copy = JSON.parse(JSON.stringify(entry.receipt));
      delete copy.sessionKey;
      delete copy.answer;
      delete copy.prompt;
      files.push({ name: "receipts/row-" + n + ".json", data: encoder.encode(JSON.stringify(copy, null, 2)) });
    }
    if (entry.sessionKey) {
      files.push({ name: "keys/row-" + n + ".sessionkey", data: encoder.encode(String(entry.sessionKey) + "\n") });
    }
  });
  files.push({ name: "ledger.csv", data: encoder.encode(lines.join("\n") + "\n") });
  return files;
}

function downloadBlob(name, bytes, type) {
  const blob = new Blob([bytes], { type: type || "application/octet-stream" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  URL.revokeObjectURL(link.href);
}

function downloadBytes(name, bytes) {
  downloadBlob(name, bytes, "application/zip");
}

function downloadRowReceipt(entry) {
  if (!entry.receipt) return;
  const copy = JSON.parse(JSON.stringify(entry.receipt));
  delete copy.sessionKey;
  delete copy.answer;
  delete copy.prompt;
  const name = "receipt-" + (copy.jobId || "row") + ".json";
  downloadBlob(name, new TextEncoder().encode(JSON.stringify(copy, null, 2)), "application/json");
}

function downloadRowKey(entry) {
  if (!entry.sessionKey) return;
  const jobId = entry.receipt && entry.receipt.jobId ? entry.receipt.jobId : "row";
  downloadBlob("key-" + jobId + ".sessionkey", new TextEncoder().encode(String(entry.sessionKey) + "\n"), "text/plain");
}

function renderRun(entries) {
  const body = $("run-rows");
  if (!body) return;
  body.innerHTML = "";
  const list = entries || [];
  if (!list.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 4;
    td.textContent = "Finished rows show up here.";
    tr.appendChild(td);
    body.appendChild(tr);
    return;
  }
  list.forEach(function (entry) {
    const tr = document.createElement("tr");
    const jobId = entry.receipt && entry.receipt.jobId ? String(entry.receipt.jobId) : "—";
    [entry.label, entry.status, jobId].forEach(function (value, idx) {
      const td = document.createElement("td");
      td.textContent = value == null ? "" : String(value);
      if (idx === 1) td.className = "status-" + (entry.status || "waiting");
      tr.appendChild(td);
    });
    const actions = document.createElement("td");
    if (entry.receipt) {
      const receiptBtn = document.createElement("button");
      receiptBtn.type = "button";
      receiptBtn.className = "ghost";
      receiptBtn.textContent = "Receipt";
      receiptBtn.addEventListener("click", function () { downloadRowReceipt(entry); });
      actions.appendChild(receiptBtn);
    }
    if (entry.sessionKey) {
      const keyBtn = document.createElement("button");
      keyBtn.type = "button";
      keyBtn.className = "ghost";
      keyBtn.textContent = "Key";
      keyBtn.addEventListener("click", function () { downloadRowKey(entry); });
      actions.appendChild(keyBtn);
    }
    tr.appendChild(actions);
    body.appendChild(tr);
  });
}

function downloadBundle(entries) {
  const files = bundleFiles(entries.filter(function (entry) { return entry && entry.at; }));
  if (!files.length) return;
  downloadBytes("lightreceipt-bundle.zip", storeZip(files));
}

function renderLedger() {
  const ledger = loadLedger();
  const body = $("ledger-rows");
  body.innerHTML = "";
  let completed = 0;
  let failed = 0;
  let spent = 0;
  ledger.entries.forEach(function (entry) {
    if (entry.status === "completed") {
      completed += 1;
      spent += Number(entry.fee || 0);
    } else if (entry.status === "failed") failed += 1;
    const tr = document.createElement("tr");
    [entry.at, entry.label, entry.model, entry.fee, entry.status].forEach(function (value, idx) {
      const td = document.createElement("td");
      td.textContent = value == null ? "" : String(value);
      if (idx === 4) td.className = "status-" + (entry.status || "waiting");
      tr.appendChild(td);
    });
    body.appendChild(tr);
  });
  if (!ledger.entries.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5;
    td.textContent = "No rows yet. Finished rows stay in this browser.";
    tr.appendChild(td);
    body.appendChild(tr);
  }
  $("stat-run").textContent = String(ledger.entries.length);
  $("stat-ok").textContent = String(completed);
  $("stat-bad").textContent = String(failed);
  $("stat-spent").textContent = spent.toFixed(3);
}

function exportCsv() {
  const lines = ["time,row,model,fee,status"];
  loadLedger().entries.forEach(function (entry) {
    lines.push([entry.at, csvCell(entry.label), entry.model, entry.fee, entry.status].join(","));
  });
  downloadBytes("lightreceipt-ledger.csv", new TextEncoder().encode(lines.join("\n") + "\n"));
}

function clearLedger() {
  const btn = $("clear-ledger");
  if (!state.clearArmed) {
    state.clearArmed = true;
    btn.textContent = "Click again to clear";
    return;
  }
  localStorage.removeItem(LEDGER_KEY);
  state.clearArmed = false;
  btn.textContent = "Clear this browser";
  renderLedger();
}

async function readFile(input) {
  const file = input.files && input.files[0];
  if (!file) return "";
  return file.text();
}

async function verifyNow() {
  const receiptText = await readFile($("receipt-file"));
  const keyText = (await readFile($("key-file"))).trim();
  if (!receiptText) { $("verify-result").textContent = "Choose a receipt file."; return; }
  let receipt;
  try { receipt = JSON.parse(receiptText); }
  catch (err) { $("verify-result").textContent = "That file is not a receipt."; return; }
  $("verify-result").textContent = "Reading chain 9200 in this browser.";
  $("answer-line").textContent = "";
  try {
    const outcome = await window.LightReceiptVerify.readChain(receipt);
    $("verify-result").textContent = outcome.result;
    $("verify-result").className = "result-word " + (outcome.result === "MATCH" ? "status-completed" : "status-failed");
    $("verify-reasons").textContent = (outcome.reasons || []).join(", ");
    if (outcome.result === "MATCH" && keyText && receipt.ciphertext) {
      const answer = await window.LightReceiptVerify.decryptAnswer(keyText, receipt.ciphertext.b64);
      $("answer-line").textContent = answer;
    }
  } catch (err) {
    $("verify-result").textContent = "The chain read failed.";
    $("verify-result").className = "result-word status-failed";
    $("verify-reasons").textContent = "Nothing was sent to the app server.";
  }
}

function seedLedger() {
  const body = $("ledger-rows");
  body.innerHTML = "";
  for (let i = 0; i < 40; i++) {
    const tr = document.createElement("tr");
    ["2026-12-10T00:00:00Z", "blue ceramic mug", "llama3-8b", "0.025", "completed"].forEach(function (value, idx) {
      const td = document.createElement("td");
      td.textContent = value;
      if (idx === 4) td.className = "status-completed";
      tr.appendChild(td);
    });
    body.appendChild(tr);
  }
  $("stat-run").textContent = "40";
  $("stat-ok").textContent = "40";
  $("stat-bad").textContent = "0";
  $("stat-spent").textContent = "1.000";
}

async function selftest() {
  const V = window.LightReceiptVerify;
  const known = crc32(new TextEncoder().encode("123456789")) === 0xcbf43926;
  const raw = new TextEncoder().encode("answer-bytes");
  const hash = ethers.keccak256(raw);
  let bin = "";
  raw.forEach(function (b) { bin += String.fromCharCode(b); });
  const receipt = {
    format: V.FORMAT_ID,
    notice: V.NOTICE,
    chainId: 9200,
    worker: "0x" + "ab".repeat(20),
    ciphertext: { b64: btoa(bin) },
    ciphertextHash: hash,
  };
  const chain = { ciphertextHash: hash, worker: receipt.worker, chainId: 9200 };
  const match = V.checkReceipt(receipt, chain).result === "MATCH";
  const flagged = V.checkReceipt(Object.assign({}, receipt, { format: "other" }), chain).result === "FLAG";
  const key = new Uint8Array(32);
  key.fill(7);
  const iv = new Uint8Array(12);
  iv.fill(3);
  const cryptoKey = await crypto.subtle.importKey("raw", key, "AES-GCM", false, ["encrypt"]);
  const sealed = new Uint8Array(await crypto.subtle.encrypt(
    { name: "AES-GCM", iv: iv },
    cryptoKey,
    new TextEncoder().encode("blue ceramic mug")
  ));
  const blob = new Uint8Array(12 + sealed.length);
  blob.set(iv, 0);
  blob.set(sealed, 12);
  let blobBin = "";
  blob.forEach(function (b) { blobBin += String.fromCharCode(b); });
  const opened = await V.decryptAnswer(V.bytesToHex(key), btoa(blobBin));
  const files = bundleFiles([{
    at: "2026-12-10T00:00:00Z",
    label: "blue ceramic mug",
    model: "llama3-8b",
    fee: "0.025",
    status: "completed",
    receipt: receipt,
    sessionKey: "ab",
    answer: "hidden",
  }]);
  const receiptText = new TextDecoder().decode(files[0].data);
  const zip = storeZip(files);
  return {
    crcOk: known,
    verifyOk: match && flagged,
    decryptOk: opened === "blue ceramic mug",
    zipOk: zip[0] === 0x50 && zip[1] === 0x4b && zip[8] === 0 && receiptText.indexOf("sessionKey") < 0 && receiptText.indexOf("hidden") < 0,
  };
}

function layoutReport(view) {
  const bad = [];
  const outside = [];
  const wide = [];
  document.querySelectorAll("body *").forEach(function (el) {
    if (el.id === "measure") return;
    if (el.closest && (el.closest("#measure") || el.closest("[hidden]") || el.closest("#terms-overlay") || el.closest("#terms-banner"))) return;
    const style = getComputedStyle(el);
    if (style.display === "none") return;
    const inScroll = el.id === "ledger-body" || el.id === "run-body" || el.id === "ask-log" || (el.closest && (el.closest("#ledger-body") || el.closest("#run-body") || el.closest("#ask-log")));
    if (!inScroll) {
      const oy = style.overflowY;
      if ((oy === "auto" || oy === "scroll" || oy === "hidden") && el.scrollHeight - el.clientHeight > 2) {
        bad.push(String(el.id || el.className || el.tagName).slice(0, 48));
      }
      const rect = el.getBoundingClientRect();
      if (!(rect.width === 0 && rect.height === 0)) {
        if (rect.bottom > window.innerHeight + 1 || rect.right > window.innerWidth + 1 || rect.top < -1 || rect.left < -1) {
          outside.push(String(el.id || el.className || el.tagName).slice(0, 48));
        }
      }
    }
    if (el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1) {
      wide.push(String(el.id || el.className || el.tagName).slice(0, 48));
    }
  });
  const table = $("ledger-body");
  const tableShown = table && !table.closest("[hidden]");
  return {
    view: view,
    w: window.innerWidth,
    h: window.innerHeight,
    pageOver: document.documentElement.scrollHeight - document.documentElement.clientHeight,
    bodyOver: document.body.scrollHeight - document.body.clientHeight,
    tableOver: tableShown ? table.scrollHeight - table.clientHeight : 0,
    bad: bad.slice(0, 8),
    outside: outside.slice(0, 8),
    wide: wide.slice(0, 8),
  };
}

async function boot() {
  function listen(id, type, fn) {
    const el = $(id);
    if (!el) {
      console.error("LightReceipt: missing #" + id);
      return;
    }
    el.addEventListener(type, fn);
  }
  async function step(name, fn) {
    try {
      return await fn();
    } catch (err) {
      console.error("LightReceipt: " + name + " failed", err);
    }
  }
  document.querySelectorAll(".nav-btn").forEach(function (btn) {
    btn.addEventListener("click", function () { show(btn.getAttribute("data-view")); });
  });
  listen("csv-file", "change", onFile);
  listen("load-sample", "click", loadSample);
  listen("already-paid", "click", function () {
    const box = $("tx-box");
    if (box) box.hidden = !box.hidden;
    else console.error("LightReceipt: missing #tx-box");
  });
  listen("template", "change", applyTemplate);
  listen("csv", "input", onCsvText);
  listen("column", "change", refreshQuote);
  listen("rows-to-run", "input", refreshQuote);
  listen("connect", "click", connect);
  listen("disconnect", "click", disconnectWallet);
  listen("pay", "click", pay);
  listen("use-tx", "click", useExisting);
  listen("run", "click", runBatch);
  listen("download-bundle", "click", function () { downloadBundle(loadLedger().entries); });
  listen("export-csv", "click", exportCsv);
  listen("clear-ledger", "click", clearLedger);
  listen("verify-now", "click", verifyNow);
  step("fillTemplates", fillTemplates);
  const params = new URLSearchParams(location.search);
  if (params.get("sample") === "1") {
    const template = $("template");
    if (template) template.value = TEMPLATES[0].id;
    else console.error("LightReceipt: missing #template");
  }
  step("applyTemplate", applyTemplate);
  step("fillColumns", fillColumns);
  step("renderLedger", renderLedger);
  step("renderRun", function () { renderRun([]); });
  const measuring = params.get("measure");
  step("show", function () { show(measuring || "batch"); });
  if (params.get("sample") === "1") await step("loadSample", loadSample);
  step("watchAccounts", watchAccounts);
  if (!measuring) step("loadConfig", loadConfig);
  else {
    state.config = { model: "llama3-8b", secondModel: "off", priceLcai: "0.025", chainFeeLcai: "0.02", paymentsOn: false, receive: "" };
    step("refreshQuote", refreshQuote);
    if (measuring === "ledger") step("seedLedger", seedLedger);
  }
  if (measuring && $("measure")) {
    $("measure").textContent = "pending";
    const checks = await selftest();
    const report = layoutReport(measuring);
    report.crcOk = checks.crcOk;
    report.verifyOk = checks.verifyOk;
    report.decryptOk = checks.decryptOk;
    report.zipOk = checks.zipOk;
    $("measure").textContent = JSON.stringify(report);
  }
}

boot();
