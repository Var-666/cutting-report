from io import BytesIO
import json


class OpenerStub:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        self.timeouts = []

    def open(self, request, **kwargs):
        self.requests.append(request)
        self.timeouts.append(kwargs.get("timeout"))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return BytesIO(response if isinstance(response, bytes) else json.dumps(response).encode())


def login(token="private-test-token"):
    return {"IsSuccess": True, "Content": {"CompanyId": "company-test", "AuthId": token}}
