# IT-07 Wi-Fi and Network Guide

**Document ID:** IT-07
**Version:** 1.0
**Effective Date:** 2026-01-01
**Department:** IT
**Owner:** IT Infrastructure & Helpdesk, Acme Corp

## 1. Corporate Wi-Fi Networks
Employees must connect corporate laptops and phones to the **Acme-Corp** Wi-Fi network using SSO/certificate authentication (WPA3-Enterprise).

## 2. Guest Network
Visitors and personal devices must use **Acme-Guest**. The guest network provides internet-only access and is strictly isolated from internal servers, printers, and engineering environments.

## 3. Troubleshooting Office Connectivity
1. Confirm you are connected to **Acme-Corp** rather than **Acme-Guest**.
2. Toggle Wi-Fi off and back on, or forget and re-join the SSID.
3. Renew DHCP lease if assigned a self-assigned `169.254.x.x` address.
4. Check office Wi-Fi status via IT status tools or raise a support ticket specifying floor and meeting room name.
