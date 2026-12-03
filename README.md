# Wallet API

This local HTTP service creates accounts, accepts deposits, transfers funds between accounts, and reads balances. All amounts and balances are integers in paise. For example, ₹12.50 is `1250` paise.

## Run

From this folder, with Python 3.11 or newer installed, run:

```sh
python wallet.py
```

The service listens at `http://127.0.0.1:8000` and creates `wallet.sqlite3` in the current folder. Balances persist across restarts. Use `--port` or `--db` to choose a different port or database file. There are no packages to install.

## API

| Method and path | Request JSON | Success |
| --- | --- | --- |
| `POST /accounts` | No body | `201` with the new account and a zero balance |
| `POST /accounts/{id}/deposits` | `{"amount_paise": 1500}` | `200` with the updated account |
| `POST /transfers` | `{"from_account_id": "…", "to_account_id": "…", "amount_paise": 500}` | `200` with both updated accounts and the amount transferred |
| `GET /accounts/{id}` | No body | `200` with the account and its balance |

An account response contains `id` and `balance_paise`. A transfer response contains `from_account`, `to_account`, and `amount_paise`. Deposits and transfers require positive integer amounts. The maximum balance is `9223372036854775807` paise.

Invalid input returns `400`, and an unknown account ID returns `404`. An insufficient-funds transfer returns `409` with `{"error":"Insufficient funds"}` and leaves both balances unchanged. A deposit or transfer that would exceed the maximum balance also returns `409`.

## Example requests

Run these PowerShell commands in a second terminal while the service is running:

```powershell
$base = 'http://127.0.0.1:8000'
$sender = Invoke-RestMethod -Method Post -Uri "$base/accounts"
$recipient = Invoke-RestMethod -Method Post -Uri "$base/accounts"

Invoke-RestMethod -Method Post -Uri "$base/accounts/$($sender.id)/deposits" `
  -ContentType 'application/json' -Body '{"amount_paise":1500}'

$transfer = @{
  from_account_id = $sender.id
  to_account_id = $recipient.id
  amount_paise = 500
}
Invoke-RestMethod -Method Post -Uri "$base/transfers" `
  -ContentType 'application/json' -Body ($transfer | ConvertTo-Json)

Invoke-RestMethod -Uri "$base/accounts/$($sender.id)"
Invoke-RestMethod -Uri "$base/accounts/$($recipient.id)"
```

The final requests return balances of `1000` and `500` paise. To see a refused transfer, set `$transfer.amount_paise = 1001` and repeat the POST to `/transfers`. The two balance requests will return the same amounts.

## Test

```sh
python -m unittest -v
```

The tests use an isolated temporary database and exercise the API over HTTP.
