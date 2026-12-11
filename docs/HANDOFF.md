# Handoff — 10 December 2026

This folder is the LightReceipt v1 code. It is a local git repo only.

Not done, and each one needs its own go:

- No deploy, no DNS change, no public repo, no push.
- No wallet has been created and no coin has moved.
- No AIVM job has been sent.

What the code does:

- Receipt format `lightreceipt.receipt/1`, with the notice, and an offline verifier.
- Payment check for native LCAI on chain 9200: signed wallet, receive address, whole rows at the llama3-8b price, and a used-tx list. The job call also checks the signature or a short-lived token. Until `LIGHTRECEIPT_FEE_WALLET` is set, the site rejects jobs.
- `USED_TX_FILE` is required. The process refuses to start if it is unset. On a host, point it at a volume path such as `/data/used-tx.json`.
- The pages in `static/` are for GitHub Pages at lightreceipt.win (`static/CNAME`). The API process serves `/api` only. CORS allows only `https://lightreceipt.win`. The page reads the API host from `static/config.js`. Change that one setting if the API host differs.
- GitHub Pages on a private repo needs a paid GitHub plan, so the front end goes live when the repo goes public, or on Keiko's go if his plan allows private Pages.
- One draw, any worker, and a 0.049 LCAI delegate cap per job. The process can send a job only when `LIGHTRECEIPT_LIVE_JOBS=1` and `LIGHTCHAIN_PRIVATE_KEY` is set. Leave both unset on this PC. The tests do not set them and do not call the gateway.
- `DAILY_LCAI_CAP` defaults to 2. Each attempt, including the one retry, counts against `LCAI_PER_JOB`. The count is saved beside `USED_TX_FILE` and read again on start. Past the cap, the call errors and takes no paid row.
- The browser saves each finished row before the next row starts, then downloads one bundle. Receipts and key files are in separate folders. Verify reads chain 9200 in the browser.

The chain reader in `read_chain_payment` runs only when a deployed server checks a payment. The tests do not call it.
