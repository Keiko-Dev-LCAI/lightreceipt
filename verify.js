/* Browser receipt check. Chain reads stay in the browser. Nothing is posted back. */
const FORMAT_ID = "lightreceipt.receipt/1";
const NOTICE = "The LightReceipt server saw this prompt while the job ran. The worker that ran the job read the prompt to answer it. The disputer received a wrapped copy of the session key. The chain keeps the hashes.";
const CHAIN_ID = 9200;
const REGISTRY = "0xfB15F90298e4CcD7106E76fFB5e520315cC42B0b";
const JOB_COMPLETED = "0xdb545db74bae046337ed01971cf61569fd1a1460ff8ed511ab19ceaac1326377";
const RPC_URL = "https://rpc.mainnet.lightchain.ai";

function hexNorm(value) {
  const text = String(value == null ? "" : value).toLowerCase();
  if (!text) return "0x";
  return text.indexOf("0x") === 0 ? text : "0x" + text;
}

function b64ToBytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function bytesToHex(bytes) {
  let out = "";
  for (let i = 0; i < bytes.length; i++) out += bytes[i].toString(16).padStart(2, "0");
  return out;
}

function checkReceipt(receipt, chain) {
  const reasons = [];
  if (!receipt || typeof receipt !== "object") {
    return { result: "FLAG", reasons: ["receipt is not an object"] };
  }
  if (receipt.format !== FORMAT_ID) reasons.push("format id");
  if (receipt.notice !== NOTICE) reasons.push("notice");
  if (reasons.length) return { result: "FLAG", reasons: reasons };
  let raw;
  try {
    raw = b64ToBytes(receipt.ciphertext.b64);
  } catch (err) {
    return { result: "NO MATCH", reasons: ["ciphertext"] };
  }
  const digest = ethers.keccak256(raw).toLowerCase();
  const fileHash = hexNorm(receipt.ciphertextHash);
  const chainHash = hexNorm(chain && chain.ciphertextHash);
  if (digest !== fileHash || digest !== chainHash) reasons.push("ciphertext hash");
  if (hexNorm(receipt.worker) !== hexNorm(chain && chain.worker)) reasons.push("worker");
  if (Number(receipt.chainId || 0) !== Number(chain && chain.chainId || 0)) reasons.push("chain id");
  if (reasons.length) return { result: "NO MATCH", reasons: reasons };
  return { result: "MATCH", reasons: [] };
}

async function decryptAnswer(sessionKeyHex, b64) {
  const keyHex = String(sessionKeyHex || "").trim().replace(/^0x/, "");
  if (keyHex.length !== 64) throw new Error("session key");
  const keyBytes = new Uint8Array(32);
  for (let i = 0; i < 32; i++) keyBytes[i] = parseInt(keyHex.slice(i * 2, i * 2 + 2), 16);
  const blob = b64ToBytes(b64);
  const key = await crypto.subtle.importKey("raw", keyBytes, "AES-GCM", false, ["decrypt"]);
  const plain = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: blob.slice(0, 12) },
    key,
    blob.slice(12)
  );
  return new TextDecoder().decode(plain);
}

async function readChain(receipt) {
  const flagged = checkReceipt(receipt, {
    ciphertextHash: "0x",
    worker: "0x",
    chainId: 0,
  });
  if (flagged.result === "FLAG") return flagged;
  const txHash = receipt.tx && receipt.tx.complete;
  if (!txHash) return { result: "NO MATCH", reasons: ["completion transaction"] };
  const provider = new ethers.JsonRpcProvider(RPC_URL, CHAIN_ID);
  const net = await provider.getNetwork();
  if (Number(net.chainId) !== CHAIN_ID) return { result: "NO MATCH", reasons: ["chain id"] };
  const mined = await provider.getTransactionReceipt(txHash);
  if (!mined) return { result: "NO MATCH", reasons: ["completion transaction"] };
  const jobTopic = ethers.zeroPadValue(ethers.toBeHex(BigInt(receipt.jobId)), 32).toLowerCase();
  const log = (mined.logs || []).find(function (item) {
    return String(item.address || "").toLowerCase() === REGISTRY.toLowerCase()
      && String(item.topics[0] || "").toLowerCase() === JOB_COMPLETED
      && String(item.topics[1] || "").toLowerCase() === jobTopic;
  });
  if (!log || !log.topics[2]) return { result: "NO MATCH", reasons: ["JobCompleted"] };
  const data = String(log.data || "0x").slice(2);
  if (data.length < 128) return { result: "NO MATCH", reasons: ["JobCompleted"] };
  return checkReceipt(receipt, {
    responseHash: "0x" + data.slice(0, 64),
    ciphertextHash: "0x" + data.slice(64, 128),
    worker: "0x" + log.topics[2].slice(-40),
    chainId: CHAIN_ID,
  });
}

window.LightReceiptVerify = {
  FORMAT_ID: FORMAT_ID,
  NOTICE: NOTICE,
  checkReceipt: checkReceipt,
  decryptAnswer: decryptAnswer,
  readChain: readChain,
  bytesToHex: bytesToHex,
};
