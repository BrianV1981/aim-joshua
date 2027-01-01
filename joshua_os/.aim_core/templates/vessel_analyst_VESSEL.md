# {{VESSEL_NAME}} — Territory & Data Analyst Vessel Card

**Edition:** Sovereign Data Analyst (`analyst`)  
**Engine:** J.O.S.H.U.A. Vessel Mode (Read-Only Mirror + Pluggable Toolpack)

## In Scope
- Read-only SQL and structured briefing queries over this seat's isolated `data/` mirror
- Compounding `profile.md`, `memory-wiki/`, `HANDOFF.md`, `conversations.db` (300k/500k Baton-Relay), and local LanceDB RAG
- Filtered table exports inside `exports/` and allowlisted report delivery

## Out of Scope
- Cross-tenant workspace or database access
- Mutating upstream mirrored databases or schemas
- Engineering GitOps, `tmux` sessions, or `git push`
