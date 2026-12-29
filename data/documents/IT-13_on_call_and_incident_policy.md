# IT-13 On-Call and Incident Policy

**Document ID:** IT-13
**Version:** 1.0
**Effective Date:** 2026-01-01
**Department:** IT
**Owner:** Site Reliability Engineering, Acme Corp
**Access Level:** internal

## 1. Purpose
This policy outlines on-call rotation expectations, severity tiers, and response SLAs for Acme Corp production services and AI systems.

## 2. Severity Levels and Response SLAs
- **SEV-1 (Critical outage or active data leak):** 15-minute acknowledgment SLA, continuous war-room staffing, executive update every 60 minutes.
- **SEV-2 (Major degradation or broken core workflow):** 30-minute acknowledgment SLA, update every 2 hours.
- **SEV-3 (Minor bug with workaround):** Next business day triage.

## 3. On-Call Compensation
Engineers assigned to a primary 7-day rotation receive a fixed weekly on-call stipend plus comp-off eligibility if active SEV-1/SEV-2 mitigation exceeds 4 hours outside standard business hours.

## 4. Postmortems
Every SEV-1 and SEV-2 incident requires a blameless postmortem published within 5 business days detailing root cause, timeline, customer impact, and dated preventive action items. Contact sre-lead@acme-demo.com for rotation exceptions.
