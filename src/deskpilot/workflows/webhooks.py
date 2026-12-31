"""HMAC-SHA256 signed webhook notifier for DeskPilot workflow events."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import hmac
import json
from typing import Any, Callable
import urllib.error
import urllib.request
import uuid

SIGNATURE_HEADER = "X-DeskPilot-Signature"
TIMESTAMP_HEADER = "X-DeskPilot-Timestamp"
EVENT_HEADER = "X-DeskPilot-Event"


@dataclass(frozen=True, slots=True)
class WebhookPayload:
    """Structured event payload serialized and sent to webhook subscribers."""

    event_type: str
    workflow_id: str
    data: dict[str, Any] = field(default_factory=dict)
    run_id: str | None = None
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_bytes(self) -> bytes:
        """Encode the payload deterministically as UTF-8 JSON bytes."""
        body = {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "workflow_id": self.workflow_id,
            "run_id": self.run_id,
            "timestamp": self.timestamp,
            "data": self.data,
        }
        return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")


@dataclass(slots=True)
class WebhookSubscription:
    """Registered webhook endpoint and event filter configuration."""

    subscription_id: str
    url: str
    secret: str
    events: frozenset[str] = frozenset({"*"})
    timeout_seconds: float = 10.0
    enabled: bool = True

    def matches(self, event_type: str) -> bool:
        """Return True when this subscription listens to ``event_type``."""
        return self.enabled and ("*" in self.events or event_type in self.events)


@dataclass(frozen=True, slots=True)
class DeliveryRecord:
    """Audit entry describing an outbound webhook delivery attempt."""

    subscription_id: str
    event_id: str
    url: str
    status_code: int | None
    succeeded: bool
    error: str | None = None
    signature: str = ""
    delivered_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class WebhookSigner:
    """Computes and verifies HMAC-SHA256 webhook signatures with timestamps."""

    @staticmethod
    def sign(secret: str, timestamp: str, body: bytes) -> str:
        """Return a ``sha256=<hex>`` HMAC signature over ``timestamp.body``."""
        message = timestamp.encode("utf-8") + b"." + body
        digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
        return f"sha256={digest}"

    @classmethod
    def verify(
        cls,
        secret: str,
        timestamp: str,
        body: bytes,
        provided_signature: str,
    ) -> bool:
        """Verify ``provided_signature`` in constant time to prevent timing leaks."""
        expected = cls.sign(secret, timestamp, body)
        return hmac.compare_digest(expected, provided_signature.strip())


TransportFunc = Callable[[str, bytes, dict[str, str], float], int]


def _default_urllib_transport(
    url: str,
    body: bytes,
    headers: dict[str, str],
    timeout: float,
) -> int:
    request = urllib.request.Request(url=url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.getcode() or 200)
    except urllib.error.HTTPError as exc:
        return int(exc.code)


class WebhookNotifier:
    """Dispatches signed workflow events to registered webhook subscriptions."""

    def __init__(self, *, transport: TransportFunc | None = None) -> None:
        self._transport = transport or _default_urllib_transport
        self._subscriptions: dict[str, WebhookSubscription] = {}
        self._history: list[DeliveryRecord] = []

    def add_subscription(self, subscription: WebhookSubscription) -> None:
        """Register or replace a webhook subscription."""
        self._subscriptions[subscription.subscription_id] = subscription

    def remove_subscription(self, subscription_id: str) -> bool:
        """Unregister a subscription by ID."""
        return self._subscriptions.pop(subscription_id, None) is not None

    def build_headers(
        self,
        subscription: WebhookSubscription,
        payload: WebhookPayload,
        body: bytes,
    ) -> dict[str, str]:
        """Build signed HTTP headers for a webhook delivery request."""
        signature = WebhookSigner.sign(subscription.secret, payload.timestamp, body)
        return {
            "Content-Type": "application/json",
            EVENT_HEADER: payload.event_type,
            TIMESTAMP_HEADER: payload.timestamp,
            SIGNATURE_HEADER: signature,
        }

    def notify(self, payload: WebhookPayload) -> list[DeliveryRecord]:
        """Send ``payload`` to every matching subscription and return delivery records."""
        body = payload.to_bytes()
        records: list[DeliveryRecord] = []
        for sub in self._subscriptions.values():
            if not sub.matches(payload.event_type):
                continue
            headers = self.build_headers(sub, payload, body)
            signature = headers[SIGNATURE_HEADER]
            try:
                status = self._transport(sub.url, body, headers, sub.timeout_seconds)
                succeeded = 200 <= status < 300
                record = DeliveryRecord(
                    subscription_id=sub.subscription_id,
                    event_id=payload.event_id,
                    url=sub.url,
                    status_code=status,
                    succeeded=succeeded,
                    error=None if succeeded else f"HTTP {status}",
                    signature=signature,
                )
            except Exception as exc:
                record = DeliveryRecord(
                    subscription_id=sub.subscription_id,
                    event_id=payload.event_id,
                    url=sub.url,
                    status_code=None,
                    succeeded=False,
                    error=f"{type(exc).__name__}: {exc}",
                    signature=signature,
                )
            records.append(record)
            self._history.append(record)
        return records

    @property
    def history(self) -> list[DeliveryRecord]:
        """Return a copy of recorded webhook deliveries."""
        return list(self._history)
