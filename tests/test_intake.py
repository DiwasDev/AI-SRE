import tempfile
import unittest
from pathlib import Path

from ai_sre.audit.store import LocalAuditStore
from ai_sre.intake.router import IntakeRouter


class IntakeRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.audit = LocalAuditStore(Path(self._tmp.name))
        self.router = IntakeRouter(self.audit, min_error_count=3)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_drops_invalid_and_noise_alerts(self) -> None:
        invalid = self.router.ingest({"service": "shop"})
        self.assertEqual(invalid.action, "dropped_invalid")

        noise = self.router.ingest(
            {
                "service": "shop",
                "environment": "prod",
                "symptom": "http_500",
                "route": "/checkout",
                "timestamp": "2026-12-05T10:00:00Z",
                "error_count": 1,
            }
        )
        self.assertEqual(noise.action, "dropped_noise")
        events = [e.event_type for e in self.audit.list_events()]
        self.assertEqual(events, ["alert.dropped_invalid", "alert.dropped_noise"])

    def test_opens_and_deduplicates_active_incidents(self) -> None:
        base = {
            "service": "shop",
            "environment": "prod",
            "symptom": "http_500",
            "route": "/checkout",
            "timestamp": "2026-12-05T10:00:00Z",
            "deploy_id": "dep-42",
            "error_count": 5,
        }
        first = self.router.ingest({**base, "alert_id": "ALT-1"})
        second = self.router.ingest({**base, "alert_id": "ALT-2"})
        other_route = self.router.ingest({**base, "alert_id": "ALT-3", "route": "/cart"})

        self.assertEqual(first.action, "opened")
        self.assertEqual(second.action, "deduplicated")
        assert first.incident is not None and second.incident is not None
        self.assertEqual(first.incident.incident_id, second.incident.incident_id)
        self.assertEqual(second.incident.linked_alert_ids, ["ALT-1", "ALT-2"])

        self.assertEqual(other_route.action, "opened")
        assert other_route.incident is not None
        self.assertNotEqual(first.incident.incident_id, other_route.incident.incident_id)


if __name__ == "__main__":
    unittest.main()
