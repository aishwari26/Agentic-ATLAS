# IT-08 Incident Reporting

**Document ID:** IT-08
**Version:** 1.0
**Effective Date:** 2026-01-01
**Department:** IT
**Owner:** Security Operations Center (SOC), Acme Corp

## 1. What Constitutes an Incident
Reportable incidents include lost/stolen devices, suspected account compromise, exposed API keys or credentials, malware alerts, unauthorized data sharing, and major production outages.

## 2. Severity Levels and Reporting SLA
- **Severity 1 (Critical — breach, lost device, active credential leak):** Report immediately and no later than 1 hour after discovery.
- **Severity 2 (High — degraded critical service or phishing click):** Report within 4 hours.
- **Severity 3 (Medium/Low — minor policy bug or isolated workstation issue):** Report within 1 working day.

## 3. How to Report
Notify security@acme-demo.com and open an urgent IT ticket with affected systems, timestamps, and any observed indicators. Do not delete logs or wipe affected devices before SOC review.

## 4. Blameless Post-Mortems
Security and reliability incidents are reviewed in blameless post-mortems within 5 working days of resolution to prevent recurrence.
