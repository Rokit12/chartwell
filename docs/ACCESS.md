# Access separation enforced by Meko

Chartwell keeps sensitive context in separate datapacks: clinical notes, pharmacy and billing. Each agent may touch only some of them.

Enforcement happens in two places:

1. **The app.** Every agent works through a `Scope` that lists the datapacks it may read and write. A call outside the scope is refused before it is sent, and the attempt is written into the decision trace.
2. **Meko.** `mekokit.access.provision()` gives each agent its **own Meko identity**: its own API key, for a Meko user invited to each datapack with only the role the agent needs (Viewer to read, Contributor to add memories). Meko then refuses anything outside those roles, even if the app check is skipped or has a bug.

One API key reaches every datapack its user can see; Meko's API keys are per account, not per datapack. So the boundary has to come from separate users with datapack roles. Without per-agent keys, only layer 1 applies, and the trace and `verify_access` say so.

## Role plan

### Chartwell

| Agent (Meko user) | env var for its key | `chartwell-billing` | `chartwell-clinical` | `chartwell-pharmacy` |
|---|---|---|---|---|
| `chartwell:clerk` | `MEKO_API_KEY_CHARTWELL_CLERK` | Contributor | Contributor | Contributor |
| `chartwell:summariser` | `MEKO_API_KEY_CHARTWELL_SUMMARISER` | — | Viewer | Viewer |
| `chartwell:medrec` | `MEKO_API_KEY_CHARTWELL_MEDREC` | — | — | Contributor |
| `chartwell:careplan` | `MEKO_API_KEY_CHARTWELL_CAREPLAN` | — | Contributor | Viewer |
| `chartwell:billing` | `MEKO_API_KEY_CHARTWELL_BILLING` | Viewer | — | — |


The datapack owner (your own `MEKO_API_KEY`) runs setup: creating datapacks and seeding the knowledge base (`memory_promote` needs Maintainer). Agents never need more than Contributor.

## Set it up on hosted Meko

1. Create the datapacks once with your owner key (`python -m chartwell.headless`). Datapack names get your `MEKO_DATAPACK_PREFIX`.
2. For each agent in the table, create a Meko user (any email you control). In the Meko portal, open each datapack → **Share → Invite People**, invite that user with the role in the table, and leave the "—" cells uninvited.
3. Sign in as each user, create an API key, and export it under the env var in the table, e.g. `export MEKO_API_KEY_CHARTWELL_BILLING=mko_...`.
4. Check it: `python -m mekokit.verify_access chartwell`. For every agent and datapack it skips the app check and calls Meko directly as that agent. It passes when Meko allows exactly the datapacks in the agent's roles and refuses the rest. Any agent without a key is reported as `NOT ENFORCED (app (shared key; …))`.

`MEKO_ENFORCE=app` turns layer 2 off (every agent uses the owner key).

## What has been verified

| | Status |
|---|---|
| App-layer scopes and denial traces | tested (`chartwell`), and verified on hosted Meko in earlier live runs |
| Meko-side roles, offline | the local stand-in models Meko's Viewer/Contributor/Maintainer/Owner roles per datapack and per user. `verify_access` passes 15/15; a direct call that skips the app check gets `PERMISSION_DENIED` (`tests/test_core.py`) |
| Meko-side roles, hosted | **not verified**. It needs one Meko user per agent (5 users) invited to datapacks, and this account is a single Free-tier user with datapacks mapped onto one shared datapack. The code path is the same one the stand-in exercises; only the key differs |
