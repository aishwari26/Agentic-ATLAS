# IT-09 AI Model Release Process

**Document ID:** IT-09
**Version:** 1.0
**Effective Date:** 2026-01-01
**Department:** IT
**Owner:** AI Platform Engineering, Acme Corp
**Access Level:** internal

## 1. Purpose
This policy defines mandatory release gates before any machine learning or LLM-powered system is deployed to production at Acme Corp.

## 2. Release Tiers
- **Tier 1 (Internal Pilot):** Read-only prototypes restricted to internal test users; requires peer code review and an evaluation scorecard.
- **Tier 2 (Employee Production):** Tools serving Acme employees; requires regression evaluation, citation and accuracy baseline checks, a rollback plan, and AI Platform lead sign-off.
- **Tier 3 (Customer-Facing):** Automated workflows visible to external clients; additionally requires Security review, Legal sign-off, and red-team testing.

## 3. Mandatory Evaluation Gates
Every production release must document: benchmark dataset version, accuracy or faithfulness score, p95 latency, cost per 1,000 requests, and known failure modes. Releases dropping more than 2 percentage points against the prior baseline require explicit waiver approval from the Head of AI Engineering.

## 4. Rollback and Monitoring
All production models must maintain a tested fallback version for 30 days after cutover. Teams must monitor error rate, latency spikes, and user feedback flags weekly during the first month.
