# LightReceipt

LightReceipt runs a column of CSV cells as llama3-8b jobs and keeps a receipt for each answer. The page is meant to be served with the API on the same host. The page calls `/api` on that host. This copy is not deployed.

The customer pays LCAI per row to the receive address. The server pays the chain fee from its own JobRegistry balance. The customer does not approve a chain allowance.

## Tests

From this folder:

```bash
python3 -m unittest discover -s tests
```

The tests are offline. They do not start a job and they do not call a chain.

## Run a copy

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
python3 -m server.app
```

Copy `.env.example` to the server environment and fill the values there. Do not commit that file. Do not put a private key in the front end or in git.

`python3 -m server.app` serves the pages and the payment check. It does not send AIVM jobs. The one-draw client is in `server/aivm.py` and the tests drive it with a fake gateway. Wiring that client to the live gateway is a later change, and it belongs on the server, not on a developer machine.

## Environment

| Name | Role |
| --- | --- |
| `LIGHTCHAIN_PRIVATE_KEY` | Server signing key. Use a new wallet for this app. |
| `OWNER_WALLET` | Comma-separated wallets that skip payment after a signature. Leave empty in the public site. Do not commit the list. |
| `KEIKO_RECEIVE_WALLET` | Address that receives the customer payment. The site shows this value from the server. |
| `KEIKO_RPC_URL` | Chain 9200 RPC. Default `https://rpc.mainnet.lightchain.ai`. |
| `ROW_PRICE_LCAI` | Customer price per llama3-8b row. Default `0.025`. This name is specific to LightReceipt. |
| `LCAI_PER_JOB` | Chain fee shown for llama3-8b. Default `0.02`. The server pays it. |
| `PAYMENT_TOKEN_SECRET` | Optional. When set, a paid signature can mint a short-lived token. When empty, every job call needs a signature. This name is specific to LightReceipt. |
| `USED_TX_FILE` | JSON file of payments already counted. This name is specific to LightReceipt. |
| `AIVM_GATEWAY` | Not read. The gateway used by the one-draw client is fixed in code. |
| `PORT` | HTTP port. Default `8080`. |

The per-job delegate cap is 0.049 LCAI and it is fixed in code. It is not an environment setting.

The public site accepts no jobs until `KEIKO_RECEIVE_WALLET` is set. Only llama3-8b is offered.

## Price and ongoing cost

- llama3-8b is 0.025 LCAI per row: 0.02 chain fee plus margin. Any other model stays off until its own chain fee is checked and its own price is set.
- One payment covers a whole number of rows. The count is stored and counted down. Extra fractions stay in the receive address. The server does not send coin from that address.
- A failed row is retried once. If the retry fails, the row stays failed and one count is returned. `claimTimeout`, after the deadline, is paid from the server wallet. The chain fee returns to the server JobRegistry balance.
- The domain `lightreceipt.win` is the intended host. This copy does not change DNS.

## Sample

`sample/sample.csv` has a made-up header and two rows. The Batch page can load it from `/sample.csv`.

## Pages

Batch, Ledger, Verify, and Help. The ledger stays in the browser. When a run finishes, the browser downloads one zip. Receipts are under `receipts/` and session keys are under `keys/`.

## Receipts

See `docs/receipt-format.md`. The format id is `lightreceipt.receipt/1`.

## License

MIT. See `LICENSE`. The Inter font in `static/fonts/` is under the SIL Open Font License, in `static/fonts/OFL.txt`.
