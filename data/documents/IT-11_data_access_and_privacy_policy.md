# IT-11 Data Access and Privacy Policy

**Document ID:** IT-11
**Version:** 1.0
**Effective Date:** 2026-01-01
**Department:** IT
**Owner:** Information Security & Privacy, Acme Corp
**Access Level:** internal

## 1. Purpose
This policy establishes least-privilege access rules and personal data safeguards for datasets used across Acme Corp analytics and AI systems.

## 2. Data Classification
- **Public:** Press releases, public docs, and marketing assets.
- **Internal:** Standard HR, IT, and Finance policies approved for all employees.
- **Confidential:** Payroll records, performance reviews, and compensation bands restricted to authorized roles.
- **Restricted PII:** Raw customer or employee identifiers (phone numbers, government IDs, personal emails, bank details).

## 3. AI and LLM Handling Rules
Restricted PII must be tokenized or redacted before leaving Acme infrastructure or entering any third-party LLM API. Developers may never paste raw production customer tables into unmanaged chat tools or public repositories.

## 4. Access Reviews and Retention
Dataset access expires automatically after 90 days unless renewed by the data owner. Security audits role grants quarterly. Raw training snapshots containing personal data must be purged within 30 days of a verified deletion request.
