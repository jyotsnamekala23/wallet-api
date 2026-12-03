import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

from wallet import MAX_BALANCE, WalletServer


class WalletApiTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.server = self.enterContext(
            WalletServer(("127.0.0.1", 0), Path(directory) / "test.sqlite3")
        )
        thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, data=None):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            body = None if data is None else json.dumps(data)
            connection.request(method, path, body=body, headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, json.load(response)
        finally:
            connection.close()

    def create_account(self):
        status, account = self.request("POST", "/accounts")
        self.assertEqual(status, 201)
        self.assertEqual(account["balance_paise"], 0)
        return account["id"]

    def deposit(self, account_id, amount):
        status, account = self.request(
            "POST", f"/accounts/{account_id}/deposits", {"amount_paise": amount}
        )
        self.assertEqual(status, 200)
        self.assertEqual(account["balance_paise"], amount)

    def balance(self, account_id):
        status, account = self.request("GET", f"/accounts/{account_id}")
        self.assertEqual(status, 200)
        return account["balance_paise"]

    def transfer(self, sender, recipient, amount):
        return self.request(
            "POST", "/transfers",
            {"from_account_id": sender, "to_account_id": recipient, "amount_paise": amount},
        )

    def test_successful_transfer_can_spend_entire_balance(self):
        sender = self.create_account()
        recipient = self.create_account()
        self.deposit(sender, 1500)
        self.deposit(recipient, 200)

        status, transfer = self.transfer(sender, recipient, 1500)

        self.assertEqual(status, 200)
        self.assertEqual(transfer["from_account"], {"id": sender, "balance_paise": 0})
        self.assertEqual(transfer["to_account"], {"id": recipient, "balance_paise": 1700})
        self.assertEqual(transfer["amount_paise"], 1500)
        self.assertEqual((self.balance(sender), self.balance(recipient)), (0, 1700))

    def test_insufficient_funds_leaves_both_balances_unchanged(self):
        sender = self.create_account()
        recipient = self.create_account()
        self.deposit(sender, 100)
        self.deposit(recipient, 200)

        status, error = self.transfer(sender, recipient, 101)

        self.assertEqual(status, 409)
        self.assertEqual(error, {"error": "Insufficient funds"})
        self.assertEqual((self.balance(sender), self.balance(recipient)), (100, 200))

    def test_credit_overflow_rolls_back_debit(self):
        sender = self.create_account()
        recipient = self.create_account()
        self.deposit(sender, 100)
        self.deposit(recipient, MAX_BALANCE)

        status, error = self.transfer(sender, recipient, 1)

        self.assertEqual(status, 409)
        self.assertEqual(error, {"error": "Balance limit exceeded"})
        self.assertEqual((self.balance(sender), self.balance(recipient)), (100, MAX_BALANCE))

    def test_concurrent_transfers_cannot_overspend(self):
        sender = self.create_account()
        first = self.create_account()
        second = self.create_account()
        self.deposit(sender, 100)

        with ThreadPoolExecutor(max_workers=2) as pool:
            transfers = [pool.submit(self.transfer, sender, recipient, 75)
                         for recipient in (first, second)]
            statuses = [transfer.result()[0] for transfer in transfers]

        self.assertCountEqual(statuses, [200, 409])
        self.assertEqual(self.balance(sender), 25)
        self.assertCountEqual([self.balance(first), self.balance(second)], [0, 75])
