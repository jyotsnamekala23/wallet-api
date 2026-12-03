import argparse
import json
import re
import sqlite3
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4


MAX_BALANCE = 2**63 - 1
MAX_BODY_BYTES = 8192
ACCOUNT_ID_PATTERN = r"[0-9a-f]{32}"
ACCOUNT_ID = re.compile(ACCOUNT_ID_PATTERN)
ACCOUNT_PATH = re.compile(rf"/accounts/({ACCOUNT_ID_PATTERN})(/deposits)?")


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Wallet:
    def __init__(self, database):
        self.database = database
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY,
                    balance_paise INTEGER NOT NULL DEFAULT 0
                        CHECK (typeof(balance_paise) = 'integer' AND balance_paise >= 0)
                )"""
            )

    @staticmethod
    def _balance(connection, account_id):
        row = connection.execute(
            "SELECT balance_paise FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        if row is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "Account not found")
        return row[0]

    @staticmethod
    def _account(account_id, balance):
        return {"id": account_id, "balance_paise": balance}

    @staticmethod
    def _set_balance(connection, account_id, balance):
        if balance > MAX_BALANCE:
            raise ApiError(HTTPStatus.CONFLICT, "Balance limit exceeded")
        connection.execute(
            "UPDATE accounts SET balance_paise = ? WHERE id = ?", (balance, account_id)
        )

    def create_account(self):
        account_id = uuid4().hex
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("INSERT INTO accounts (id) VALUES (?)", (account_id,))
        return self._account(account_id, 0)

    def get_account(self, account_id):
        with closing(sqlite3.connect(self.database)) as connection:
            return self._account(account_id, self._balance(connection, account_id))

    def deposit(self, account_id, amount):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            balance = self._balance(connection, account_id) + amount
            self._set_balance(connection, account_id, balance)
        return self._account(account_id, balance)

    def transfer(self, sender_id, recipient_id, amount):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            sender_balance = self._balance(connection, sender_id) - amount
            recipient_balance = self._balance(connection, recipient_id) + amount
            if sender_balance < 0:
                raise ApiError(HTTPStatus.CONFLICT, "Insufficient funds")
            self._set_balance(connection, sender_id, sender_balance)
            self._set_balance(connection, recipient_id, recipient_balance)
        return {
            "from_account": self._account(sender_id, sender_balance),
            "to_account": self._account(recipient_id, recipient_balance),
            "amount_paise": amount,
        }


class WalletHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._handle_request()

    def do_POST(self):
        self._handle_request()

    def _handle_request(self):
        try:
            status, body = self._route()
        except ApiError as error:
            status, body = error.status, {"error": str(error)}
        response = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def _route(self):
        wallet = self.server.wallet
        if self.command == "POST" and self.path == "/accounts":
            return HTTPStatus.CREATED, wallet.create_account()
        if self.command == "POST" and self.path == "/transfers":
            data = self._read_object()
            sender_id = data.get("from_account_id")
            recipient_id = data.get("to_account_id")
            if not all(
                isinstance(value, str) and ACCOUNT_ID.fullmatch(value)
                for value in (sender_id, recipient_id)
            ):
                raise ApiError(HTTPStatus.BAD_REQUEST, "Two valid account IDs are required")
            if sender_id == recipient_id:
                raise ApiError(HTTPStatus.BAD_REQUEST, "Choose two different accounts")
            return HTTPStatus.OK, wallet.transfer(sender_id, recipient_id, self._amount(data))

        account_path = ACCOUNT_PATH.fullmatch(self.path)
        if account_path:
            account_id, deposit_path = account_path.groups()
            if self.command == "GET" and not deposit_path:
                return HTTPStatus.OK, wallet.get_account(account_id)
            if self.command == "POST" and deposit_path:
                return HTTPStatus.OK, wallet.deposit(account_id, self._amount(self._read_object()))
        raise ApiError(HTTPStatus.NOT_FOUND, "Route not found")

    def _read_object(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Invalid Content-Length") from None
        if length <= 0:
            raise ApiError(HTTPStatus.BAD_REQUEST, "A JSON object is required")
        if length > MAX_BODY_BYTES:
            raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request body is too large")
        try:
            data = json.loads(self.rfile.read(length))
        except (ValueError, RecursionError):
            raise ApiError(HTTPStatus.BAD_REQUEST, "Invalid JSON") from None
        if not isinstance(data, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "A JSON object is required")
        return data

    @staticmethod
    def _amount(data):
        amount = data.get("amount_paise")
        if type(amount) is not int or not 0 < amount <= MAX_BALANCE:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"amount_paise must be an integer from 1 to {MAX_BALANCE}")
        return amount


class WalletServer(ThreadingHTTPServer):
    def __init__(self, address, database):
        self.wallet = Wallet(database)
        super().__init__(address, WalletHandler)


def main():
    parser = argparse.ArgumentParser(description="Run the local wallet API")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", default="wallet.sqlite3", help="Path to the SQLite database file")
    args = parser.parse_args()
    with WalletServer(("127.0.0.1", args.port), args.db) as server:
        print(f"Wallet API listening on http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
