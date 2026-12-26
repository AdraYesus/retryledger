"""Use an isolated ledger and a simulated HTTPS service. No network access."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from retryledger.config.settings import Settings
from retryledger.infrastructure.providers._transport import Bearer
from retryledger.infrastructure.providers.generic import GenericHTTP
from retryledger.sdk import Client


def example() -> dict[str, object]:
    writes = 0

    def service(request: httpx.Request) -> httpx.Response:
        nonlocal writes
        writes += 1
        return httpx.Response(
            201,
            json={"status": "completed", "idempotency_key": request.headers["Idempotency-Key"]},
        )

    origin = "https://orders.example.org"
    with TemporaryDirectory() as folder:
        settings = Settings(path=Path(folder) / "orders.db")
        with (
            GenericHTTP(
                namespace="store",
                account="demo",
                url=origin + "/orders",
                credentials=lambda: Bearer(origin=origin, account="demo", token="offline"),
                mock=httpx.MockTransport(service),
            ) as provider,
            Client(settings, provider, create=True) as client,
        ):
            first = client.execute("order-42", {"quantity": 2})
            again = client.execute("order-42", {"quantity": 2})
            return {
                "state": first.state.name,
                "same_operation": first.operation_id == again.operation_id,
                "writes": writes,
            }


if __name__ == "__main__":
    print(json.dumps(example(), indent=2))
