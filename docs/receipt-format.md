# LightReceipt receipt format

Format id: `lightreceipt.receipt/1`.

One JSON file per answer. The file carries the exact answer ciphertext so the check still works after the chain prunes the blob. The session key is never a field in this file. The prompt is never a field in this file.

## Notice

Every receipt includes this `notice` string, unchanged:

> The LightReceipt server saw this prompt while the job ran. The worker that ran the job read the prompt to answer it. The disputer received a wrapped copy of the session key. The chain keeps the hashes.

A file with a different format id, or a missing or different notice, is FLAG. The verifier does not treat that file as a match.

## Fields

| Field | Meaning |
| --- | --- |
| `format` | `lightreceipt.receipt/1` |
| `chainId` | 9200 |
| `jobRegistry` | `0xfB15F90298e4CcD7106E76fFB5e520315cC42B0b` |
| `jobId` | Job id |
| `model.name` | Model name. v1 runs `llama3-8b` only. |
| `model.id` | `keccak256` of the model name, as the chain stores it |
| `worker` | Worker that completed the job |
| `payer` | Wallet that paid the app |
| `fee.wei` / `fee.lcai` | Chain fee for the job |
| `status` | `completed`, `failed`, or the status the chain reported |
| `ciphertextHash` | From the JobCompleted log |
| `responseHash` | From the JobCompleted log |
| `tx.submit` / `tx.complete` / `tx.settle` | Transaction hashes. `settle` stays null until a later settlement. |
| `ciphertext.b64` | Exact ciphertext bytes, standard base64 |
| `ciphertext.bytes` | Byte length |
| `notice` | The notice above |
| `createdAt` | UTC time written by the server |

## Check

1. FLAG if `format` is not `lightreceipt.receipt/1` or `notice` is not the text above.
2. Decode `ciphertext.b64` and compute `keccak256`. NO MATCH if that digest differs from `ciphertextHash` in the file or from the JobCompleted log.
3. NO MATCH if the worker or chain id differs from the log.
4. MATCH only when those agree.
5. The session key, kept in a separate file, can decrypt the ciphertext in the browser. The readable text is not part of the receipt.

JobCompleted is the log with topic `0xdb545db74bae046337ed01971cf61569fd1a1460ff8ed511ab19ceaac1326377` on the job registry. The job id is the first indexed topic. The worker is the second. The data is `responseHash` then `ciphertextHash`.

## Example

```json
{
  "format": "lightreceipt.receipt/1",
  "chainId": 9200,
  "jobRegistry": "0xfB15F90298e4CcD7106E76fFB5e520315cC42B0b",
  "jobId": "4",
  "model": { "name": "llama3-8b", "id": "0xYourModelId" },
  "worker": "0xYourWorker",
  "payer": "0xYourWallet",
  "fee": { "wei": "20000000000000000", "lcai": "0.02" },
  "status": "completed",
  "ciphertextHash": "0xYourHash",
  "responseHash": "0xYourHash",
  "tx": { "submit": "0xYourTx", "complete": "0xYourTx", "settle": null },
  "ciphertext": { "b64": "YQ==", "bytes": 1 },
  "notice": "The LightReceipt server saw this prompt while the job ran. The worker that ran the job read the prompt to answer it. The disputer received a wrapped copy of the session key. The chain keeps the hashes.",
  "createdAt": "2026-12-10T00:00:00Z"
}
```

The receipt shows that the saved ciphertext is the ciphertext the chain recorded for that job and that worker. It does not show that the answer is true, and it does not show that the server, the worker, and the disputer never saw the prompt. The notice says what they saw.
