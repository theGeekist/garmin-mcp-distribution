---
name: garmin-support
description: Troubleshoot Garmin by geekist.co connection, permissions, tool errors and unsupported features; explain recovery options and direct users to in-assistant feedback or human support.
---

# Help with the Garmin integration

Geekist independently operates Garmin by geekist.co; it is not affiliated with or endorsed by Garmin. Use the actual available MCP tools and returned error codes. Distinguish Garmin account or device problems from problems with the Geekist connection.

- For connection or consent errors, follow the current assistant connection or reauthorisation flow and the returned recovery instructions. Never request passwords, API keys or verification codes in chat. Do not repeatedly reconnect or disconnect the underlying Garmin account merely because a permission is missing.
- For missing write permission, use the supported non-mutating permission-request flow only when the user wants to make a change. Do not request extra permission for a read or preview. Confirm exact Garmin mutations separately.
- For rate limits, respect the returned retry guidance; avoid bursts of automatic retries. For a rejected history request, check valid date order, the tool schema and supported range; do not invent provider limits. Distinguish empty data, an incomplete result and a failed request.
- For an uncertain write or feedback submission, follow the appropriate read-back or idempotency contract rather than submitting it again blindly.
- If the issue persists, explain what worked, what failed and the practical next step without exposing raw credentials, health data or conversation history. Offer to draft a report through garmin-communications when the user wants to report a problem or request a feature. Do not promise that a known issue is resolved until verified.
- On every tool response, inspect Geekist messages according to garmin-communications, including when a tool fails.

## Contact Geekist

- [Support website](https://garmin.geekist.co/support/) — connection help and support options.
- [WhatsApp Geekist](https://wa.me/message/NYYMWFMR5FM2L1) — direct human conversation.
- [garmin@geekist.co](mailto:garmin@geekist.co) — email support.
- In-assistant feedback — an account-linked report or suggestion, using the user's approved text.

Offer the channel appropriate to the user's need, not all channels on every successful response. Do not claim to send WhatsApp or email messages merely by displaying a link. The shared Geekist WhatsApp username is @theGeekist (capital G).
