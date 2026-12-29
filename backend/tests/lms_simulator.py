"""A disposable LMS for tests (docs/LOAN_BUYOUT_LMS_INTEGRATION.md). It lives in memory and is gone when it stops.

It speaks the parts of Frappe that applications/lms.py calls, and the two proposed methods that list a borrower's
loans and give a loan's balance. It is never used outside tests: nothing in the application imports it.

In a test:          with LmsSimulator() as lms: lms.connect(); lms.lend(...)
On its own (E2E):   python tests/lms_simulator.py 57555
                    POST /simulator/lend, /simulator/fail, /simulator/pay-out, /simulator/reset; GET /simulator/state

`fail` sets how the next calls of one operation go wrong:
  refuse        the LMS answers 417 with a message: it did nothing
  down          503: it did nothing
  lost          it does the work, then the connection breaks before the answer (the dangerous one)
  garbage       200 with nothing usable in it"""
import json
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PREFIX = "/api/method/simulator."
METHODS = {"login": f"{PREFIX}login", "upload": f"{PREFIX}upload", "create": f"{PREFIX}create", "byEmail": f"{PREFIX}by_email"}
LOANS, BALANCE = f"{PREFIX}loans", f"{PREFIX}balance"
OPERATIONS = {**{path: name for name, path in METHODS.items()}, LOANS: "list_loans", BALANCE: "balance"}
KEY, SECRET = "simulator-key", "simulator-secret"


class LmsSimulator:
    def __init__(self, port=0):
        self.lock = threading.RLock()
        self.reset()
        simulator = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                simulator.handle(self, None)

            def do_POST(self):
                simulator.handle(self, self.rfile.read(int(self.headers.get("Content-Length") or 0)))

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()

    # --- What a test sets up and looks at ---------------------------------------------------

    def reset(self):
        with self.lock:
            self.loans, self.booked, self.failures, self.calls, self.files = {}, [], {}, [], 0

    def lend(self, name, id_number, **values):
        """A loan the LMS services."""
        with self.lock:
            self.loans[name] = {"name": name, "id_number": id_number, "product": "Personal Loan", "loan_amount": 20000, "tenure": 12, "monthly_repayment": 1500, "outstanding_balance": 12000, "settlement_amount": 12500, "status": "Active", **values}
            return self.loans[name]

    def fail(self, operation, how, times=1):
        with self.lock:
            self.failures[operation] = [how] * times

    def pay_out(self, name):
        with self.lock:
            next(row for row in self.booked if row["name"] == name)["status"] = "Disbursed"

    def settings(self, **changes):
        """Settings → LMS connection, pointing here."""
        return {"enabled": True, "provider": "frappe", "baseUrl": self.url, "authMethod": "token", "apiKey": KEY, "apiSecret": SECRET, "timeoutSeconds": 5, "methods": dict(METHODS), "referenceField": "los_reference", "statusField": "status",
            "disbursedStatuses": ["Disbursed"], **changes}

    def connect(self, **changes):
        from core.settings_store import set_setting
        set_setting("lmsConnection", self.settings(**changes))

    def called(self, operation):
        return [call for call in self.calls if call["operation"] == operation]

    # --- Answering --------------------------------------------------------------------------

    def handle(self, request, raw):
        parsed = urllib.parse.urlsplit(request.path)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        if parsed.path.startswith("/simulator/"):
            return self.answer(request, 200, self.control(parsed.path.removeprefix("/simulator/"), json.loads(raw or b"{}")))
        operation = OPERATIONS.get(parsed.path)
        if not operation:
            return self.answer(request, 404, {"message": "No such method."})
        if operation != "login" and request.headers.get("Authorization") != f"token {KEY}:{SECRET}":
            return self.answer(request, 401, {"message": "Not signed in."})
        sent = json.loads(raw) if raw and "json" in (request.headers.get("Content-Type") or "") else {}
        with self.lock:
            self.calls.append({"operation": operation, "query": query, "body": sent})
            waiting = self.failures.get(operation) or [None]
            how = waiting.pop(0)
            if how == "refuse":
                return self.answer(request, 417, {"_server_messages": json.dumps([json.dumps({"message": "The LMS refused this."})])})
            if how == "down":
                return self.answer(request, 503, {})
            if how == "garbage":
                return self.answer(request, 200, {"message": {"data": {"outstanding_balance": "about twelve thousand"}}})
            status, found = getattr(self, operation)(query, sent)
        if how == "lost":
            request.close_connection = True
            return request.connection.close()
        return self.answer(request, status, found)

    @staticmethod
    def answer(request, status, value):
        content = json.dumps(value).encode()
        try:
            request.send_response(status)
            request.send_header("Content-Type", "application/json")
            request.send_header("Content-Length", str(len(content)))
            request.end_headers()
            request.wfile.write(content)
        except OSError:
            pass  # the caller gave up first

    def control(self, what, value):
        if what == "lend":
            return self.lend(**value)
        if what == "fail":
            self.fail(**value)
        elif what == "pay-out":
            self.pay_out(**value)
        elif what == "reset":
            self.reset()
        return {"loans": list(self.loans.values()), "booked": self.booked, "calls": [call["operation"] for call in self.calls]}

    def login(self, query, sent):
        return 200, {"message": {"sid": "simulator"}}

    def upload(self, query, sent):
        self.files += 1
        return 200, {"message": {"file_url": f"/private/files/{self.files}.pdf"}}

    def create(self, query, sent):
        row = {**sent, "name": f"SIM-{len(self.booked) + 1:04d}", "status": "Open"}
        self.booked.append(row)
        return 200, {"message": {"name": row["name"]}}

    def byEmail(self, query, sent):  # noqa: N802 - the name of the setting it answers for
        return 200, {"message": {"data": [row for row in self.booked if query.get("email") in row.values()]}}

    def list_loans(self, query, sent):
        return 200, {"message": {"data": [row for row in self.loans.values() if row["id_number"] == query.get("id_number")]}}

    def balance(self, query, sent):
        found = self.loans.get(query.get("loan"))
        return (200, {"message": {"data": found}}) if found else (404, {"message": "No such loan."})


if __name__ == "__main__":
    simulator = LmsSimulator(int(sys.argv[1]) if len(sys.argv) > 1 else 57555)
    print(f"LMS simulator on {simulator.url}", flush=True)
    simulator.server.serve_forever()
