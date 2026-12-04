# Layer 7 — Conflicts & Resolutions Log

Short, traceable log of cross-layer conflicts and overrides resolved during Layer 7.

| Timestamp (UTC+05:45) | Question | Conflict | Resolution |
| :--- | :--- | :--- | :--- |
| 2026-11-28 12:47 | Q7.2 | Layer 2 § 2.3 / Layer 5 § 5 restrict MVP to 1 app (`403` others) vs. Q7.2 multi-app support. | Enforce 1-app MVP allow-list via `services.is_active`, while keeping `services` + `environment` schema multi-app ready. |
| 2026-11-28 12:47 | Q7.5 | User proposed TypeScript + 5–6 probability classes/calibration vs. Layer 2/4/6 Python + `High/Medium/Low`. | Kept Python 3.11+/Pydantic and `HIGH/MEDIUM/LOW` + mandatory `OTHER_UNKNOWN`; deferred calibration post-MVP. |
| 2026-11-28 12:47 | Q7.9 | User proposed DB changes vs. Layer 5 § 3 ("Zero direct AI SQL in MVP"). | Mediated strictly via **Alembic migration file diff in Git**, human-approved, executed by CI/CD (zero AI SQL connection). |
| 2026-11-28 13:47 | Q7.16 | User proposed Kafka for state events vs. Layer 6 Q6.33 (Kafka deferred in MVP). | Use broker-agnostic JSON event schema emitted atomically via PostgreSQL Outbox/Timeline (Kafka only at `>1k events/min` or `5+` consumers). |
| 2026-11-28 13:47 | Q7.17 | User wanted artifacts never removed vs. Layer 4 § 4.15 (90-day online retention). | Store 90 days online in `ArtifactStorage`, then **archive** to cold storage (never overwrite/delete). |
| 2026-11-28 14:36 | Q7.29, Q7.31 | User suggested Kafka + `POST` for reading state/patches vs. ADR-10 (PostgreSQL) & ADR-13 (`GET`). | Read endpoints use `GET` querying PostgreSQL (`incidents`, `patches`). |
| 2026-11-28 18:35 | Q7.33 | Layer 6 ADR-14 (`AwaitingDeployApproval -> Cancelled` on reject) vs. Layer 4 line 1142 & user loop-back. | **User override of ADR-14:** On rejection, loop back to evidence $\rightarrow$ sandbox within `$20 / 500k / 2h` caps; halt & escalate to human after **3 rejections**. |
| 2026-11-28 21:35 | Q7.52 | User proposed WebSockets for real-time timeline vs. Layer 7 Deliverable Spec (`SSE timeline design`). | Use one-way HTTP **SSE** (`text/event-stream`) with native `Last-Event-ID` catch-up; user actions use REST `POST`. |
| 2026-11-28 21:35 | Q7.54 | User proposed waiting 1–60m on intake when Temporal is down vs. Layer 4 § 4.28 (`200 OK <= 500ms`) & § 4.29 (`15s` publish SLA). | Commit `incidents` + `outbox_events(PENDING)` in 1 TX (`<= 500ms`), then retry Temporal asynchronously via Outbox Dispatcher. |
