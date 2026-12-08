"""Check approved standalone #4 additions without bypassing AI snapshot comparison."""
import copy

PATHS = {"/api/ai/analyze-document", "/api/ai/prescreen"}
NEW_CODES = {(405, "Method not allowed"): "method_not_allowed", (400, "A known docType and a file are required."): "invalid_input", (400, "loanType and loan are required."): "invalid_input"}


def checked(expected, exchanges):
    actual = copy.deepcopy(exchanges)
    for reference, exchange in zip(expected, actual):
        if exchange.get("request", {}).get("path") not in PATHS:
            continue
        assert exchange["headers"].get("cache-control") == "no-store", "AI responses must carry approved no-store (#4)"
        if "cache-control" not in reference["headers"]:
            exchange["headers"].pop("cache-control")
        body, old_body = exchange.get("body"), reference.get("body")
        if isinstance(body, dict) and isinstance(old_body, dict) and "code" not in old_body and exchange["status"] >= 400:
            code = NEW_CODES.get((exchange["status"], old_body.get("message")))
            assert code and body.get("code") == code, "Unexpected standalone AI error addition"
            body.pop("code")
    return actual
