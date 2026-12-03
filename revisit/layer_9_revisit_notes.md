# Layer 9 — Items Flagged to Revisit Later

Short tracking list of design points explicitly marked for future revisit during Layer 9 review (`2026-12-03`).

| ID | Area | Current Baseline | What Might Change Later | Source Questions |
| :--- | :--- | :--- | :--- | :--- |
| **REV-9.1** | **Diagnosis Confidence Gate (`HIGH \| MEDIUM \| LOW`)** | PostgreSQL `diagnoses.confidence_rank` stores `HIGH \| MEDIUM \| LOW`; provisional gate uses `>= MEDIUM` + `ADR-11` rules + sandbox pass *(while `sre_fundamentals.md` mentions `>70%` and `WORKFLOW SPECIFICATION.md` mentions `>=60%`)*. | Calibrate and unify the exact confidence scale/threshold once empirical incident outcomes exist. | Q9.17, Q9.38, Q9.51 |
| **REV-9.2** | **Hypothesis Replacement During Revisions / Retries** | Up to `3 CANDIDATE + 1 OTHER_UNKNOWN` hypotheses are tracked and falsified; revisions update the diagnosis or collect targeted evidence against the active hypothesis pool. | Allow the agent to **generate fresh hypotheses replacing prior ones** when a Critic rejection or human rejection loops back to `Investigating`. | Q9.23, Q9.33, Q9.35 |
| **REV-9.3** | **`±30s` Deploy-to-Error Window Rule** | Approved ChatGPT's general causal-reasoning framework for Q9.26 (`component link + behavior fit + supporting/falsifying checks`, correlation-only if unproven); `ADR-11` currently uses a `t_deploy == t_error ± 30s` heuristic. | Revisit the `±30s` window threshold (e.g., slow rollouts, warm-up delays, or config-reload lag) during empirical tuning. | Q9.26, `ADR-11` |
