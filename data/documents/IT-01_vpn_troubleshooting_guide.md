# IT-01 VPN Troubleshooting Guide

**Document ID:** IT-01
**Version:** 1.0
**Effective Date:** 2026-01-01
**Department:** IT
**Owner:** IT Infrastructure & Helpdesk, Acme Corp

## 1. Overview
The Acme VPN client provides encrypted remote access to internal engineering, finance, and HR applications. Follow the steps below in order whenever your VPN disconnects or fails to connect.

## 2. Troubleshooting Steps
Step 1: Restart the Acme VPN client completely (quit from the system tray and relaunch).
Step 2: Check internet connectivity by opening an external website or running a quick ping test; reconnect Wi-Fi or restart your router if pages fail to load.
Step 3: Re-authenticate with SSO by signing out of the Acme VPN client and completing the fresh login plus MFA prompt.
Step 4: Switch gateway to the alternate region inside the VPN client dropdown (for example, switch from APAC Primary to APAC Secondary or EU Fallback).
Step 5: Raise a ticket if unresolved after completing steps 1 through 4 so IT Operations can inspect gateway logs and device certificates.

## 3. Common Error Messages
- **AUTH_TIMEOUT:** Usually resolved by Step 3 (re-authenticating with SSO and checking system clock sync).
- **GATEWAY_UNREACHABLE:** Check current service health via IT status checks or apply Step 4 to switch gateways.

## 4. Information Needed for a Ticket
Include your operating system, approximate failure time, selected gateway region, and exact error code when raising a support ticket.
