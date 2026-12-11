# Handoff — 10 December 2026

This folder is the LightReceipt v1 code. It is a local git repo only.

Not done, and each one needs its own go:

- No deploy, no DNS change, no public repo, no push.
- No wallet has been created and no coin has moved.
- No AIVM job has been sent.

What the code does:

- Receipt format `lightreceipt.receipt/1`, with the notice, and an offline verifier.
- Payment check for native LCAI on chain 9200: signed wallet, receive address, whole rows at the llama3-8b price, and a used-tx list. The job call also checks the signature or a short-lived token. Until the receive address is set, the site rejects jobs.
- One draw, any worker, and a 0.049 LCAI delegate cap per job. The HTTP process does not call the gateway. `server/aivm.py` is covered by tests that pass a fake gateway. A later change can attach that client on the server. Do not attach it on a developer machine, and do not send a job from one.
- The browser saves each finished row before the next row starts, then downloads one bundle. Receipts and key files are in separate folders. Verify reads chain 9200 in the browser.

`LIGHTRECEIPT_LIVE_JOBS` is not a switch that sends jobs. The process refuses live jobs either way. Leave it unset.

The chain reader in `read_chain_payment` runs only when a deployed server checks a payment. The tests do not call it.
