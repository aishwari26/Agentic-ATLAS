# IT-10 GPU and Compute Request Policy

**Document ID:** IT-10
**Version:** 1.0
**Effective Date:** 2026-01-01
**Department:** IT
**Owner:** Infrastructure & FinOps, Acme Corp
**Access Level:** internal

## 1. Purpose
This policy governs allocation, approval thresholds, and cost controls for GPU clusters and high-memory cloud compute at Acme Corp.

## 2. Standard Quotas
Engineers receive a default monthly sandbox budget of up to 40 GPU-hours (T4 or L4 equivalent) for experimentation without additional approval.

## 3. Approval Thresholds
- **41 to 150 GPU-hours/month (or A10G/A100 access):** Requires Engineering Manager approval via an IT ticket.
- **Above 150 GPU-hours/month or multi-node clusters:** Requires both IT Admin and Finance approval with an itemized project justification and expected completion date.

## 4. Auto-Shutdown and Idle Limits
Development notebooks and interactive GPU sessions auto-stop after 2 hours of zero utilization. Production training jobs must include checkpointing and tag a valid cost center before launch; untagged instances running longer than 24 hours are terminated by FinOps automation.

## 5. Escalation Contact
Submit quota requests through the IT Service Portal or contact infra-ops@acme-demo.com.
