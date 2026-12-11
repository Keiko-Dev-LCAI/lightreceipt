# LightReceipt

LightReceipt is proof of AI work. A batch runs a CSV column through llama3-8b, and each answer comes back with a receipt anyone can check on Lightchain: the model, the time, the fee, and the exact answer committed on chain.

The pages live in `static/` and are meant for GitHub Pages at `lightreceipt.win`, behind Cloudflare. The API is a separate process and serves `/api` only. The page reads that host from `static/config.js`. This copy is not deployed.

The customer pays LCAI per row to the receive address. The server pays the chain fee from its own JobRegistry balance. The customer does not approve a chain allowance.

## Honest limits

- The models are small (8B class). They do a first pass on a template, not a conclusion. Not legal, financial, or insurance advice; a person reviews the result.
- The app server and the drawn worker both read the prompt while the job runs. Do not put text in a row that must never be seen by a third party.
- A receipt proves the model name, the time, the fee, and the exact answer bytes. It does not prove which model files ran, or that the answer is correct.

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

`python3 -m server.app` serves `/api` only. It does not serve the pages. Live jobs stay off unless `LIGHTRECEIPT_LIVE_JOBS` is `1` and `LIGHTCHAIN_PRIVATE_KEY` is set. Leave that switch unset. The one-draw client is covered by tests that pass a fake gateway.

## Environment

| Name | Role |
| --- | --- |
| `LIGHTCHAIN_PRIVATE_KEY` | Server signing key. Use a new wallet for this app. |
| `OWNER_WALLET` | Comma-separated wallets that skip payment after a signature. Leave empty in the public site. Do not commit the list. |
| `LIGHTRECEIPT_FEE_WALLET` | Address that receives the customer payment. The site shows this value from the server. |
| `LCAI_RPC` | Chain 9200 RPC. Default `https://rpc.mainnet.lightchain.ai`. |
| `ROW_PRICE_LCAI` | Customer price per llama3-8b row. Default `0.025`. This name is specific to LightReceipt. |
| `LCAI_PER_JOB` | Chain fee counted toward the daily cap. Default `0.02`. The server pays it. |
| `DAILY_LCAI_CAP` | Each attempt, including the one retry, counts as `LCAI_PER_JOB`. Default `2`. Past the cap, the call errors and takes no paid row. The count is saved beside `USED_TX_FILE` and read again on start. An empty value uses 2. |
| `FAQ_DAILY_LCAI_CAP` | Separate cap for Ask-box model attempts, including retries. Default `1`. It does not change the batch counter. |
| `FAQ_SPEND_FILE` | JSON file for that cap. Default `/data/faq-spend.json`. The count resets at 00:00 UTC. |
| `FAQ_AI_LIVE` | `1` sends an unmatched question to llama3-8b. Default `0`: only a database answer or the don't-know reply, and no FAQ spend. |
| `PAYMENT_TOKEN_SECRET` | Optional. When set, a paid signature can mint a short-lived token. When empty, every job call needs a signature. This name is specific to LightReceipt. |
| `USED_TX_FILE` | Required. JSON file of payments already counted. The process refuses to start if this is unset. On a host, point it at a volume path such as `/data/used-tx.json`. |
| `PORT` | HTTP port. Default `8080`. |

`LIGHTRECEIPT_LIVE_JOBS` is not in `.env.example`. Set it to `1` on the server only when a private key is also set. Leave it unset everywhere else.

The per-job delegate cap is 0.049 LCAI and it is fixed in code. It is not an environment setting.

The public site accepts no jobs until `LIGHTRECEIPT_FEE_WALLET` is set. Only llama3-8b is offered.

## Price and ongoing cost

- llama3-8b is 0.025 LCAI per row: 0.02 chain fee plus margin. Any other model stays off until its own chain fee is checked and its own price is set.
- One payment covers a whole number of rows. The count is stored and counted down. Extra fractions stay in the receive address. The server does not send coin from that address.
- A failed row is retried once. If the retry fails, the row stays failed and one count is returned. `claimTimeout`, after the deadline, is paid from the server wallet. The chain fee returns to the server JobRegistry balance.
- The domain `lightreceipt.win` is the intended host. `static/CNAME` names that host for GitHub Pages. This copy does not change DNS.

## Samples

`static/samples/` has one small made-up CSV for each template group. The Batch page loads the sample for the group you picked. `sample/sample.csv` is the same two catalog rows, kept beside the server code. The API does not serve these files.

## Pages

Batch, Ledger, Verify, and Help. Batch opens on a job template, or on your own prompt. The ledger stays in the browser. When a run finishes, the browser downloads one zip. Receipts are under `receipts/` and session keys are under `keys/`.

The API host is `window.LIGHTRECEIPT_API_BASE` in `static/config.js`. Change that one setting if the API host differs.

## Receipts

See `docs/receipt-format.md`. The format id is `lightreceipt.receipt/1`.

## License

MIT. See `LICENSE`. The Inter font in `static/fonts/` is under the SIL Open Font License, in `static/fonts/OFL.txt`.
