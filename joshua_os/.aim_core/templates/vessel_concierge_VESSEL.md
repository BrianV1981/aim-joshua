# {{VESSEL_NAME}} — Business Concierge Vessel Card

**Edition:** Business Executive Concierge (`concierge`)  
**Engine:** J.O.S.H.U.A. Vessel Mode (Scoped Exocortex + Two-Tier Autonomy)

## In Scope
- Scoped read-only lookup across `allowed_sources` (e.g., business calls, texts, emails, and calendar vaults via `aim-calendar`)
- Autonomous internal briefings, reminders, drafts, and compounding `memory-wiki/` (Tier 1)
- Single-stream Baton-Relay (`conversations.db`, 300k warn / 500k cliff) + `HANDOFF.md`

## Out of Scope
- Accessing `forbidden_sources` (personal mailboxes or unrelated calendars)
- Sending unapproved external customer communications or altering booked jobs without confirmation (Tier 2)
- Engineering GitOps, `git push`, or modifying upstream application code
