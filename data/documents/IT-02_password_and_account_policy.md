# IT-02 Password and Account Policy

**Document ID:** IT-02
**Version:** 1.0
**Effective Date:** 2026-01-01
**Department:** IT
**Owner:** Identity & Access Management, Acme Corp

## 1. Purpose
Establishes minimum credential strength, rotation schedules, multi-factor authentication (MFA), and reset governance for all Acme Corp accounts.

## 2. Password Requirements
- Passwords expire every 90 days across corporate SSO, VPN, and laptop login accounts.
- Minimum 12 characters required, combining uppercase, lowercase, numbers, and symbols (passphrases encouraged).
- Reuse of the last 10 passwords is blocked automatically.

## 3. Multi-Factor Authentication
MFA is mandatory for all employees, contractors, and administrators on email, SSO, VPN, cloud consoles, and source control. Hardware security keys or authenticator apps are supported; SMS OTP is disabled for privileged roles.

## 4. Password Reset Approval
Self-service resets using verified MFA can be completed in the SSO portal. However, any password reset requires admin approval when done by an automated agent or IT helpdesk representative on behalf of an employee.

## 5. Account Lockout
Accounts automatically lock for 15 minutes after 5 consecutive failed sign-in attempts. Contact it-support@acme-demo.com if lockouts persist.
