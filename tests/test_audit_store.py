import tempfile
import unittest
from pathlib import Path

from ai_sre.audit.store import LocalAuditStore, load_artifact_json


class LocalAuditStoreTests(unittest.TestCase):
    def test_persists_sequential_events_and_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = LocalAuditStore(root)
            ref = store.save_artifact(incident_id="INC-1", name="evidence.json", content='{"ok": true}')
            e1 = store.record(org_id="default-org", incident_id="INC-1", event_type="incident.opened", artifact_refs=[ref])
            e2 = store.record(org_id="default-org", incident_id="INC-2", event_type="incident.opened")

            self.assertEqual((e1.seq, e2.seq), (1, 2))
            self.assertEqual(load_artifact_json(root, ref), {"ok": True})

            reloaded = LocalAuditStore(root)
            e3 = reloaded.record(org_id="default-org", incident_id="INC-1", event_type="human.approved")
            self.assertEqual(e3.seq, 3)
            self.assertEqual(len(reloaded.list_events("INC-1")), 2)

            with self.assertRaises(ValueError):
                reloaded.save_artifact(incident_id="INC-1", name="..", content="bad")


if __name__ == "__main__":
    unittest.main()
