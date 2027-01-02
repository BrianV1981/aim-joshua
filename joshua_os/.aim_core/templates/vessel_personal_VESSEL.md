# {{VESSEL_NAME}} — Vessel Seat Card

**Edition:** Personal Autopilot Vessel (`personal`)  
**Engine:** J.O.S.H.U.A. Vessel Mode (`docs/VESSEL_OS.md` Seat Contract)

## In Scope
- Persistent Operator profile (`profile.md`) and compounding `memory-wiki/` + lazy-loaded `memory_lance` Hybrid RAG
- Single-stream SQLite WAL Baton-Relay (`conversations.db` FTS5, 300k warn / 500k cliff) + `HANDOFF.md`
- Local read-only knowledge sources inside `data/` and safe deliverables inside `exports/`

## Out of Scope
- Modifying host OS or application source code
- Developer GitOps subcommands (`fix`, `promote`, `push`, `projects`), `git push`, or cross-seat file access
- Sending unapproved external communications (Tier 2 approval required)
