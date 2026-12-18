"""One reading of the configuration for each request (effective.one_reading).

Everything a request prices, checks, offers or stores is worked out from the products and collateral rules as they
stood when the request first asked for them, however many modules ask. A version approved meanwhile is seen by the
next request. The endpoints that change the configuration itself, and read it again to answer, are left out."""
from .effective import one_reading

CHANGING = ("/api/v1/integrations/", "/api/v1/settings")


class OneReading:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(CHANGING):
            return self.get_response(request)
        with one_reading():
            return self.get_response(request)
