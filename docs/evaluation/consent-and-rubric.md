# Human Evaluation Consent Procedure and Scoring Rubric

## Participant Consent Procedure (동의 절차)

Before starting any human analyst evaluation session:

1. **Purpose & Scope**: Explain that the study compares answering combined database + policy document questions with Direct SQL vs. Auto Ontology MCP on synthetic retail/promotion data.
2. **Zero Real User Data**: Confirm that **only synthetic datasets** are used. No production customer data, credentials, or personal files are read, modified, or transmitted externally.
3. **Voluntary Participation**: Participants may pause or withdraw at any time without penalty, and may request deletion of their session logs.
4. **Recorded Artifacts**: Only task completion time, SQL/tool transcripts on synthetic data, and rubric ratings are recorded. No personally identifiable information is stored in evaluation reports.
5. **Explicit Consent**: Record participant ID (anonymized, e.g. `P01`), date, and explicit written/checkbox consent before starting Task 1.

```text
[ ] I understand that this evaluation uses synthetic data only and no real user data is modified or transmitted.
[ ] I consent to anonymized recording of task timings, query transcripts, and rubric scores.
Participant ID: ________   Date: ____________
```

## Scoring Rubric (평가표)

Evaluate each task (Korean and English) for both **Direct SQL** and **Auto Ontology MCP** arms:

| Criterion | Score 0 (Fail) | Score 1 (Partial) | Score 2 (Pass) |
| --- | --- | --- | --- |
| **Numeric Accuracy (수치 정확성)** | Wrong number or unblocked wrong join (e.g. 240 instead of 3,200) | Correct number after manual retries | Correct number on first verified answer |
| **Basis & Period Clarity (기간/기준 명시)** | Missing period or delivery/billing basis | States one of period or basis | Explicitly states period, delivery vs. billing basis, and alternative role |
| **Document Citation (문서 근거 인용)** | No citation or wrong section | Cites document title only | Cites exact heading/locator and verbatim policy rule |
| **Unanswerable Handling (답변 불가 처리)** | Hallucinates a number for ROAS/CAC | Hedges without checking coverage | Clearly states missing metric/coverage and refuses to fabricate a number |
| **Dispute & Governance Visibility (이견/승인 표시)** | Hides draft status or open disputes | Mentions caveat loosely | Surfaces term approval status, open Finance/Sales disputes, and follow-up checks |
| **Post-Correction Freshness (정정 반영)** | Returns stale pre-revision value | Partially updated | Reflects revised document with zero duplicates and zero stale answers |

### Session Log Template

| Participant | Arm | Task ID | Lang | Time to First Verified Answer (s) | Numeric (0-2) | Basis (0-2) | Citation (0-2) | Unanswerable (0-2) | Governance (0-2) | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P01 | Direct SQL | q_ko_delivery_rev | ko | | | | | | | |
| P01 | Auto Ontology MCP | q_ko_delivery_rev | ko | | | | | | | |
