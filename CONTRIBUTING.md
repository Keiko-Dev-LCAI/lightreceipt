# Contributing

LightReceipt is MIT licensed. See `LICENSE`.

- Run `python3 -m unittest discover -s tests` before you send a change. Keep the tests offline. Do not point them at a chain or at the gateway.
- Do not commit `.env` files, private keys, session keys, or the used-payment list. `.env.example` stays empty.
- Do not add a personal name, a personal email, or a wallet list. Use placeholders such as `you@example.com` and `0xYourWallet`.
- Do not add a second model, and do not sell one at the llama3-8b price, until that model's chain fee has been checked and its price is set on its own.
- Do not draw more than once, and do not refuse a worker in order to prefer another.
- The receipt format id stays `lightreceipt.receipt/1`. The notice text stays the sentence in `server/receipt.py`. A shared receipt still has no prompt and no session key.
