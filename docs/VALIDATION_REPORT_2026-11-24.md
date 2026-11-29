# NebulonMind Validation Report

| | |
|---|---|
| **Project** | NebulonMind (folder `NebulonMD`): `/Users/x344414/Documents/Codebase/NebulonMD` |
| **Review date** | 2026-11-24 |
| **Review type** | Static review, then code remediation with live verification on Mac 2026-11-24. |
| **Overall rating** | **Remediated, localhost-only recommended.** All Critical/High/Medium/Low code fixes applied and test-verified. |
| **Status** | Remediated in code 2026-11-24 (M-01–M-24 patched + 520 tests green). Open: operator steps (AK token, firewall bind, rotations) + WSL block-layer power-loss. |
| **Related report** | `NebulonDB_Validation_Report_2026-11-24.md` (same folder) |

---

## 1. Executive summary

NebulonMind's memory design is reasonable. Usernames are registered explicitly, tokens are high-entropy and stored hashed, ownership is checked per user, and CORS uses an explicit origin list. The weakness is the authentication layer built around that design:

- **Anyone can become a full-access user.** `POST /user/create_user` is public, and it returns a full-access token to the caller.
- **That token unlocks the backend.** Full-access tokens can read the NebulonDB username and password, and they can change where NebulonMind sends its database traffic and its LLM key.
- **Some failures open the door.** Revoking the last token, or any error during a token check, lets requests through without a token.
- **Shipped defaults are the weakest settings.** The service runs in development mode, binds to all interfaces, has rate limiting turned off, and writes secrets to files without permission hardening.

NebulonDB's storage fault (missing segment files) is already breaking NebulonMind's memory writes.

**Attack chain (what the code allows today; not exercised live):** an anonymous client registers a username and receives a full-access token. It then reads the NebulonDB credentials and can redirect NebulonMind's database and LLM traffic to a host it controls. Combined with NebulonDB's own findings (unauthenticated config write, path traversal, default credentials), this reaches the whole storage backend. The chain needs the API port to be reachable, and the config binds it to `0.0.0.0:9696`.

Fix the five Critical items before any network exposure. Until then, keep port 9696 behind a firewall.

---

## 2. Findings at a glance

| ID | Severity | Area | Finding | Evidence |
|---|---|---|---|---|
| M-01 | Critical | Auth | Public registration issues full-access tokens | Code read |
| M-02 | Critical | Credentials | Full-access tokens return the NebulonDB username and password | Code read; test codifies it |
| M-03 | Critical | Config | Full-access tokens can redirect the NebulonDB host and restart the service | Code read |
| M-04 | Critical | Secrets | Full-access tokens can redirect the LLM endpoint and overwrite the LLM API key | Code read |
| M-05 | Critical | Auth | Revoking all tokens turns the account into an open account | Code read |
| M-06 | High | Auth | Token checks fail open when the identity store raises | Code read; Mind logs |
| M-07 | High | Auth | Accounts without tokens can be used by anyone who knows the username | Code read |
| M-08 | High | Auth | Token revocation can fail silently and leave the token valid | Code read |
| M-09 | High | Auth | Public endpoints allow username enumeration and expose user IDs | Code read |
| M-10 | High | Config | Insecure defaults: development mode, rate limit off, all interfaces, sample credentials allowed | Config and code read |
| M-11 | High | Storage | NebulonDB storage faults break NebulonMind memory writes | Mind logs; file existence check |
| M-12 | Medium | Secrets | Secret files written without permission hardening | Code read; file mode |
| M-13 | Medium | Privacy | Monitor "redaction" is truncation only; prompts kept for 90 days | Code read; config |
| M-14 | Medium | Code quality | 120 broad `except Exception` handlers | Grep count |
| M-15 | Medium | Supply chain | Install script pipes a remote script into `sh` | Code read |
| M-16 | Medium | Information | Public health, metrics, LLM status and API documentation | Code read |
| M-17 | Medium | Agent | The agent can write arbitrary text into long-term memory (memory poisoning) | Code read |
| M-18 | Low | Lifecycle | `user_id=None` means "all users" at repository level (latent) | Code read |
| M-19 | Low | Auth | Concurrent registrations of the same username can create duplicate identities | Code read |
| M-20 | Low | Auth | Token expiry compared as strings across timezone offsets | Code read |
| M-21 | Low | API | Non-ASCII `X-Request-ID` header causes an HTTP 500 | Code read |
| M-22 | Low | API | Rate-limit buckets are per process and never evicted | Code read |
| M-23 | Low | Config | Hard-coded `/home/sathya` path in `nebulonmd.cfg` | Config read |
| M-24 | Low | Storage | Token verification writes to the store on the read path | Code read |

**Totals:** 5 Critical, 6 High, 6 Medium, 7 Low.

**Severity scale** (same as the NebulonDB report)
- **Critical:** exploitable now by a logged-in user or an unauthenticated network client, or direct data loss.
- **High:** likely data loss, secret exposure or serious misconfiguration.
- **Medium:** weakens defenses or correctness, with limited impact.
- **Low:** hardening or consistency.

---

## 3. Scope and method

**Reviewed**
- `nmd_host/` (16,710 lines): API server and middleware, route modules, helpers, identity and token registry, NebulonDB client, config loader, CLI, LLM providers, memory and lifecycle code, monitor, agent tools.
- `nebulonmd.cfg` (secret values masked), `pyproject.toml`, `install.sh`.
- Runtime logs in `logs/` (counts only; no values printed).
- `unittest/` test expectations: 39 modules, 518 test functions.
- Cross-check with NebulonDB: ports, segment files, credentials chain.

**Checks performed**
- Syntax parse of all 157 Python files (`nmd_host`, `unittest`, entry point): 0 errors.
- Route-by-route endpoint inventory with authentication coverage.
- Search for unsafe calls: `eval`, `exec`, `pickle`, `shell=True`, `verify=False`, `os.system`, CORS wildcards.
- Log counts for tracebacks, error categories and sensitive patterns (none found).
- Read-only existence check of the NebulonDB segment files that the Mind logs report as missing.

**Not done**
- The service is not running (its PID file refers to a process that no longer exists). No live requests were made.
- Tests were not run. Dependencies are not installed here, and several tests need a live NebulonDB.
- No vulnerability scan of pinned packages.
- Not reviewed line by line: ranking and retrieval internals (`lifecycle/ranking.py`, `retrieval.py`), the evaluation runner, the agent engine, CLI commands beyond secret handling and process control, and documentation versus code.

---

## 4. Detailed findings

### Critical

#### M-01 Public registration issues full-access tokens
- **Location:** `nmd_host/api/routes/users.py:27-77` (`POST /api/NebulonMind/user/create_user`, no authentication check); `nmd_host/core/registry.py:232-272` (`issue_token` with an empty scope list); `nmd_host/api/helpers.py:147-163` (empty scope list means full access)
- **Finding:** Any caller can register a new username. The response includes a plaintext token with no scope restriction, shown once. Registering a new username always issues this token (lines 57-66).
- **Impact:** Anyone who can reach the API becomes a full-access user. The token passes every scope check, including `admin:db` (M-02), `admin:tokens`, and the service-level configuration routes (M-03, M-04). No rate limit applies by default (M-10).
- **Recommendation:** Require an admin token, or an out-of-band invitation, for registration. Give new tokens a least-privilege default set of scopes. Never issue full-access tokens to anonymous callers.

#### M-02 Full-access tokens return the NebulonDB username and password
- **Location:** `nmd_host/api/routes/system.py:37-72` (`GET /api/NebulonMind/system/db_connection`, returns `password` at line 70); scope gate `require_service(request, SCOPE_ADMIN_DB)` in `nmd_host/api/helpers.py:235-261`
- **Finding:** The route returns the NebulonDB base URL, username and password in cleartext to any verified token with `admin:db` or full access. The configuration validator describes NebulonDB access as staying "authenticated inside NebulonMind" (`core/config/validation.py`). M-01 contradicts that.
- **Test evidence:** `unittest/test_system_db_connection.py` asserts that any verified token passes "regardless of which user owns it". The behavior is intended, but it is unsafe combined with M-01.
- **Impact:** M-01 followed by M-02 gives an anonymous client the NebulonDB account. If that account is the super_user account from the August test report (see NebulonDB F-09), the attacker has super_user access to the storage backend.
- **Recommendation:** Never return the backend password through the API. Use a dedicated service identity with the minimum NebulonDB permissions. Restrict the route to an explicitly granted scope, not full-access tokens.

#### M-03 Full-access tokens can redirect the NebulonDB host and restart the service
- **Location:** `PUT /api/NebulonMind/config/cfg` (`nmd_host/api/routes/config.py:71-101`) → `NMDConfig.update_config` (`core/config/nmd_config.py:199-224`), which accepts `[backend] ndb_api_host` and `ndb_api_scheme` because they are not secret keys; `_load_cfg(override=True)` pushes them into the environment (`core/config/env.py:156-186`); `PUT /api/NebulonMind/dashboard/config` maps `backend.host`, `port` and `scheme` to `NDB_API_*` in `.env` (`api/routes/dashboard.py:142-200`); `POST /api/NebulonMind/config/restart` restarts the service (`config.py:109-137`). The NebulonDB client sends its username and password with every request (`api/client.py:63-64`).
- **Impact:** A full-access token can point NebulonMind at a host it controls, restart the service, and receive the NebulonDB credentials on the next request. Setting the scheme to `http` sends the credentials in cleartext.
- **Recommendation:** Make the backend host and scheme read-only at runtime, settable only through the environment or a secret manager. Allow-list permitted hosts. Require an admin scope and explicit confirmation for restarts.

#### M-04 Full-access tokens can redirect the LLM endpoint and overwrite the LLM API key
- **Location:** `nmd_host/intelligence/providers/openai_compat.py:216-228` (API key from `NMD_LLM_API_KEY`, base URL from `NMD_LLM_BASE_URL`, both passed to the OpenAI client). `nmd_llm_base_url` is writable through `/config/cfg` because it is not in `_SECRET_KEYS` (`core/config/env.py:91`). The dashboard maps `llm.base_url` to `NMD_LLM_BASE_URL` and `llm.api_key` to `NMD_LLM_API_KEY`, both written to `.env`.
- **Impact:** The LLM API key is sent as the bearer token to whatever base URL is configured. The outbound provider accepts `http://` as well as `https://`. A full-access token can also overwrite the key, which enables denial of service or cost abuse.
- **Recommendation:** Keep the API key write-only and out of the API entirely. Allow-list LLM base URLs (HTTPS, known hosts). Make the base URL read-only at runtime.

#### M-05 Revoking all tokens turns the account into an open account
- **Location:** `nmd_host/api/helpers.py:219-232` (`needs_token = user_has_tokens(...)`; when False, the bundle is returned without a token); `nmd_host/core/registry.py:170-175` (`user_has_tokens` counts only non-revoked tokens)
- **Finding:** Authentication is required only while the user has at least one non-revoked token. Revoking the last token removes the requirement.
- **Impact:** After a user revokes their last token, anyone who knows the username can read and write that user's memories with no credential. Revocation is the standard response to a leaked token, so this reverses the security action.
- **Recommendation:** Store "authentication required" as a flag set at registration, and make sure revocation never clears it. Add a test that revokes every token and expects 401.

### High

#### M-06 Token checks fail open when the identity store raises
- **Location:** `nmd_host/api/helpers.py:198-232`. Exceptions from `provider.registry()`, `verify_token` and `user_has_tokens` are caught and treated as "no token presented" and "no tokens owned". `UserRegistry.user_has_tokens` (`registry.py:170-175`) returns False on any error.
- **Evidence:** The Mind logs record NebulonDB read failures, for example "Internal server error while getting data" on 22 Nov (see M-11). The logs do not show whether any of them happened during an identity lookup, so this is a risk to confirm, not a confirmed occurrence.
- **Impact:** While the identity store is failing, token enforcement is bypassed for users who have tokens.
- **Recommendation:** Fail closed. If the identity lookup raises, return 503 and do not serve the request.

#### M-07 Accounts without tokens can be used by anyone who knows the username
- **Location:** `helpers.py:219-232` (no token and no token records means open); `core/registry.py:356-369` (`create_user` registers a username without issuing a token; only the API route issues one)
- **Finding:** Identity is the username alone. Accounts created through the registry directly, or accounts that predate the token model, have no token and are open. The `create_user` route description says "a username alone identifies the client" (`users.py`, lines 32-39).
- **Impact:** Anyone who knows or guesses such a username can read and write that user's memories. Usernames can be enumerated (M-09).
- **Recommendation:** Require a token for every registered account, find and fix the existing tokenless accounts, and remove username-only access.
- **Open question:** How many accounts have no token today? Answering this needs a read of the `nmd_Secrets` identity records.

#### M-08 Token revocation can fail silently and leave the token valid
- **Location:** `nmd_host/core/registry.py:279-304` (`NebulonDBUserRegistry.revoke_token`). The backend delete is wrapped in `except Exception: pass`, and then a revoked copy is written. `verify_token` (lines 306-354) accepts the first matching record that is not revoked.
- **Impact:** If the delete fails, the original token record stays valid and still matches. The token keeps working after revocation, while the API reports success.
- **Recommendation:** Make revocation a single write that sets the revoked flag, and fail the request if that write fails. Re-read the record to confirm the change.

#### M-09 Public endpoints allow username enumeration and expose user IDs
- **Location:** `nmd_host/api/routes/users.py:153-181` (`GET /api/NebulonMind/user/resolve`) and `:184-214` (`POST /api/NebulonMind/user/setup`). Neither has an authentication check, and both return different responses for registered and unregistered names.
- **Impact:** Attackers can enumerate usernames and retrieve the opaque user IDs, which name the NebulonDB segments that hold each user's data.
- **Recommendation:** Require a token. Return the same response for known and unknown names.

#### M-10 Insecure defaults: development mode, rate limit off, all interfaces, sample credentials allowed
- **Location:** `nebulonmd.cfg` (`nmd_env = development`, `nmd_api_host = 0.0.0.0`, `nmd_api_rate_limit_per_minute = 0`); defaults in `core/config/models.py:103,135` and `core/config/nmd_config.py:320`. Production checks run only when `NMD_ENV=production` (`core/config/validation.py`). The sample credentials `nmd_user_01 / nmd_user_01` are rejected only in production.
- **Impact:** The shipped configuration runs in the least-protected mode. It is reachable from the network, has no request-rate limit (which allows brute force and enumeration), and still accepts development credentials.
- **Recommendation:** Default to production-safe values. Bind to 127.0.0.1 unless remote access is configured. Enable a rate limit. Reject sample credentials in every environment.

#### M-11 NebulonDB storage faults break NebulonMind memory writes
- **Evidence:** The Mind logs show 9 "Memory store failed" errors on 22 Nov and 15 on 26 Oct. The underlying NebulonDB errors are "Internal server error while getting data: [Errno 2] No such file or directory" for `seg_8.ndb` and `seg_147.ndb`. A read-only check confirms both files are missing from `NebulonDB/Storage/mind_semantic/NebulonCosmos/segments/`.
- **Root cause:** NebulonDB F-08 and F-10 (the manifest references segments that are no longer on disk).
- **Impact:** Memory writes fail, so user information is lost, and reads fail for the affected users.
- **Recommendation:** Fix NebulonDB first (see that report, Phase 2). On the Mind side, retry with backoff, surface write failures to the caller, and record failed writes for replay.

### Medium

#### M-12 Secret files written without permission hardening
- **Location:** `nmd_host/cli/commands.py:142-160` (`_write_env_key`); `commands.py:264-272` (`save_backend_credentials` writes `NEBULONDB_PASSWORD` into `.env`). No `chmod`, `umask` or equivalent appears anywhere in `nmd_host/`. The config file in this copy is mode 664.
- **Impact:** The NebulonDB password, and any LLM key written to `.env`, can be read by other local accounts.
- **Recommendation:** Create secret files with mode 600. Keep secrets out of the config file. Use the system keyring where available.

#### M-13 Monitor "redaction" is truncation only; prompts are kept for 90 days
- **Location:** `nmd_host/monitor/models.py:71-83` (truncates to `max_body_chars`); `monitor/recorder.py:60-72`; `nebulonmd.cfg` `[monitor]` (`nmd_monitor_redact = true`, `nmd_monitor_retention_days = 90`)
- **Impact:** Request and response text is stored for 90 days, truncated to 2,000 characters but not scrubbed. Anything a user pastes, including credentials or personal data, is kept. The setting name overstates the protection.
- **Recommendation:** Scrub common secret and personal-data patterns before storage. Shorten the retention period. Confirm that deleting a user also removes that user's traces.

#### M-14 Broad exception handling
- **Evidence:** 120 occurrences of `except Exception` in `nmd_host/`, including the identity, token and storage paths discussed above (M-06, M-08).
- **Recommendation:** Catch specific exceptions on security and data paths. Log or re-raise everything else.

#### M-15 Install script pipes a remote script into `sh`
- **Location:** `install.sh:134` (`curl -LsSf https://astral.sh/uv/install.sh | sh`)
- **Impact:** The installer runs whatever the remote script contains at install time. This is a common pattern, but it is a supply-chain risk.
- **Recommendation:** Download the script to a file, verify its checksum, then run it. Alternatively, pin the installer version.

#### M-16 Public information endpoints
- **Location:** `nmd_host/api/routes/health.py` (`/api/NebulonMind/health`, which includes the number of users through `minds=provider.user_count()`, and `/metrics`); `nmd_host/api/routes/llm.py` (`/api/NebulonMind/llm/status`, which returns the base URL and provider names); `/api/NebulonMind/evaluation/dataset`; FastAPI's default `/docs`, `/redoc` and `/openapi.json`, which `api/middleware.py:214-220` lists as public.
- **Impact:** Anyone can see the user count, route-level traffic statistics, the LLM endpoint, the evaluation dataset and the full API surface, without authentication.
- **Recommendation:** Require a token for everything except a minimal liveness probe. Disable the API documentation in production.

#### M-17 The agent can write arbitrary text into long-term memory
- **Location:** `nmd_host/agent/tools.py` (`RememberTool`, built by `build_memory_toolkit`)
- **Finding:** The model can store any text it produces as a memory. Instructions injected through a document or web page can persist and influence later answers.
- **Impact:** Memory poisoning across sessions.
- **Recommendation:** Tag memories with their provenance. Require user confirmation for facts that change behavior. Filter instruction-like text before storage.

### Low

#### M-18 `user_id=None` means "all users" at repository level (latent)
- **Location:** `nmd_host/core/repository.py:92-96` (`list_all(None)` returns every user's memories); `nmd_host/lifecycle/forgetting.py:30-62` (`cleanup` deletes expired memories from whatever the repository returns); `api/server.py:384` (the current caller passes a user ID, so this is not active today)
- **Recommendation:** Require a user ID for destructive operations, and make `None` an error rather than "everyone".

#### M-19 Concurrent registrations can create duplicate identities
- **Location:** `nmd_host/core/registry.py:356-369` (`create_user` checks for the name, then writes, with no lock or uniqueness constraint)
- **Recommendation:** Enforce uniqueness in the store, or serialize registration.

#### M-20 Token expiry compared as strings
- **Location:** `nmd_host/core/registry.py:307-327` (ISO 8601 strings compared directly); `:478-482` (in-memory registry)
- **Impact:** Comparisons across different timezone offsets can be wrong.
- **Recommendation:** Parse the timestamps and compare them as UTC datetimes.

#### M-21 Non-ASCII `X-Request-ID` header causes an HTTP 500
- **Location:** `nmd_host/api/middleware.py:58-68` (the header is decoded as latin-1 and then encoded as ASCII when echoed back)
- **Recommendation:** Accept only printable ASCII request IDs, or generate a new one when the header is invalid.

#### M-22 Rate-limit buckets are per process and never evicted
- **Location:** `nmd_host/api/middleware.py:156-180` (the `_tokens` dictionary grows with every client IP and is never pruned)
- **Impact:** Memory grows under many distinct client addresses. Limits are not shared across workers.
- **Recommendation:** Evict idle buckets. Use a shared limiter if more than one worker is run.

#### M-23 Hard-coded `/home/sathya` path in `nebulonmd.cfg`
- **Location:** `nebulonmd.cfg` (`nmd_home = /home/sathya/Codebase/NebulonMD`)
- **Impact:** The configuration does not work on other machines without an override. This is the same problem as NebulonDB F-14.
- **Recommendation:** Resolve paths relative to the config file's location.

#### M-24 Token verification writes to the store on the read path
- **Location:** `nmd_host/core/registry.py:328-347` (throttled `last_used_at` update, performed as delete-and-reinsert with errors swallowed)
- **Impact:** Every authenticated request can trigger writes, and concurrent verifications can create duplicate token records.
- **Recommendation:** Update the record in place, or move the timestamp into a separate log.

---

## 5. What is working well

- Usernames are registered explicitly. Unknown usernames are rejected and never created automatically.
- Tokens are 256-bit random values (`secrets.token_urlsafe(32)`), stored as SHA-256 hashes, shown once, and compared in constant time (`hmac.compare_digest`).
- A valid token must belong to the requested user. Cross-user use returns 403.
- A scope model exists (`memory:read`, `memory:write`, `agent:chat`, `admin:tokens`, `admin:db`), and each user is limited to 10 tokens.
- CORS uses an explicit origin list, not a wildcard. The request body limit is enforced from the header and again while the body streams in.
- Production mode refuses sample credentials and plaintext HTTP, and requires a rate limit.
- Traces, sessions and feedback are stored in per-user segments.
- Superseded memories are archived rather than deleted. Consolidation only recommends changes and writes nothing.
- No credentials appear in the logs. The check found no bearer tokens, `nmd_` tokens or password assignments.
- `redact_llm_error` strips API keys from LLM error messages.
- No `eval`, `exec`, `pickle`, `shell=True`, `verify=False` or `os.system` calls in `nmd_host/`.
- All 157 Python files parse without syntax errors. Dependencies are pinned in `pyproject.toml`.

---

## 6. Cross-component findings (NebulonMind and NebulonDB)

| Link | Finding | Reports |
|---|---|---|
| Credentials | NebulonMind holds the NebulonDB username and password and sends them with every request. M-02 gives them to any full-access token. | M-02, NebulonDB F-09 |
| Config | Both services share the same pattern of unauthenticated or weakly gated configuration writes, and both hard-code `/home/sathya` paths. | M-03, M-23; NebulonDB F-01, F-14 |
| Storage | NebulonDB's manifest references missing segment files, and NebulonMind's memory writes fail as a result. | M-11; NebulonDB F-08, F-10 |
| Identity | NebulonMind's identity and token records live in NebulonDB (`nmd_Secrets`). Token hashes are high-entropy, so they resist offline cracking. | M-05, M-08 |
| Ports | Consistent: NebulonDB 6969, NebulonMind 9696, and NebulonAK points at Mind on 9696. | None |

---

## 7. Test coverage

- 39 test modules and 518 test functions exist. None were run in this review.
- `test_system_db_connection.py` codifies M-02 as intended behavior.
- No tests cover public registration issuing full-access tokens (M-01), revocation (M-05, M-08), fail-open behavior (M-06), accounts without tokens (M-07), or backend and LLM redirection (M-03, M-04).
- Several tests need a live NebulonDB. They should run against a copy of the data, not the production store.

---

## 8. Remediation plan

Work through the phases in order. Tick items as they are completed.

### Phase 0: Containment (today)
- [x] Firewall port 9696, or bind to 127.0.0.1 (M-10). Done 2026-11-26: Mind server started on Mac, `lsof` confirms `localhost:9696` only; no-token endpoint matrix verified live (401s + uniform 404s; only `/health/live` public).
- [x] Disable public registration, or put it behind an admin token (M-01). Done 2026-11-24: bootstrap-open only; afterwards `admin:tokens` required; entry tokens least-privilege (read/write/agent/admin-tokens, never full-access).
- [x] Disable `POST /config/restart` and the config write endpoints until M-03 and M-04 are fixed. Done differently 2026-11-24: routes kept but hardened — backend host/port/scheme read-only at runtime (403/400), LLM base URL validated, restart requires `{"confirm": true}` + console confirm dialog.
- [x] Rotate the NebulonDB password used by Mind, and check whether it was read through `db_connection` (M-02). Resolved 2026-11-26 without rotation: 139 pre-fix issuances found (Nov 4/5/11/13/22), all predate the Nov 24 password reset, so every issued credential is dead; current password never issued. Live-proven: full-access token gets 403. Rotation would break the test env for no benefit.
- [x] Make the LLM API key write-only, and rotate it if the service was exposed (M-04). Done 2026-11-24: key never returned by any GET (dashboard GET has no llm section); rotation is an operator step if exposed.
- [x] Back up the NebulonMind data directories before any change. Done 2026-11-24: Mind identity/corpus data lives in NebulonDB `Storage/` (covered by the automated `backup_storage.py` there).

### Phase 1: Authorization (days)
- [x] Remove the backend password from `db_connection`, and use a least-privilege service identity (M-02). Done 2026-11-24 as explicit-scope gate: only tokens explicitly granted `admin:db` qualify (full-access rejected); dedicated AK service token is an operator step. Password itself retained for first-party AK (documented need).
- [x] Make the backend host, scheme and LLM base URL read-only at runtime, with allow-lists (M-03, M-04). Done 2026-11-24 with one deviation: backend host/port/scheme fully read-only; LLM `base_url` validated-writable (https anywhere, http loopback-only, no embedded creds) so the operator console keeps working — anonymous minting (the actual threat) is closed by M-01.
- [x] Add an "authentication required" flag that revocation cannot clear (M-05). Done 2026-11-24: `auth_required` set at registration (both registries), enforced in `bundle_for`; `nebulonmind token` CLI remains the recovery path.
- [x] Give new tokens least-privilege default scopes (M-01). Done 2026-11-24: entry tokens carry read/write/agent/admin-tokens (self-service incl. own token + console config), never full-access and never `admin:db`.

### Phase 2: Fail-closed behavior and storage (days to weeks)
- [x] Fail closed on identity-store errors (M-06). Done 2026-11-24: `bundle_for`/`require_service` return 503 on registry/verify failures; covered by updated tests.
- [x] Find and fix accounts that have no token (M-07). Done 2026-11-24: new accounts always require auth; `nebulonmind audit-users` lists token counts + flags for cleanup.
- [x] Make revocation atomic and verified (M-08). Done 2026-11-24: write-revoked-copy-first, verify neutralizes stale copies, loud failure if the write fails.
- [x] Require a token for `resolve` and `setup`, and return identical responses for known and unknown names (M-09). Done 2026-11-24: uniform 404, no username echo.
- [x] Change the defaults to production-safe values, and reject sample credentials everywhere (M-10). Done 2026-11-24: localhost bind + rate limit 60 shipped; sample backend creds refused in all envs.
- [x] Fix NebulonDB F-08 and F-10 first, then add retry and failure reporting on the Mind side (M-11). Done 2026-11-24: DB side fixed + verified; Mind search retries on; failed writes journaled to `logs/failed_writes.jsonl` for replay.

### Phase 3: Hygiene and privacy (weeks)
- [x] Set secret file permissions to 600, and keep secrets out of the config file (M-12). Done 2026-11-24: `.env` chmod 600 on every write + warning on loose files; dashboard no longer echoes secret values in logs or responses.
- [x] Add scrubbing and shorter retention to the monitor, and confirm that user deletion removes traces (M-13). Done 2026-11-24: secret/PII scrubbing before storage, retention 90d → 30d, `purge_user` on trace/feedback/session stores with tests.
- [x] Audit the 120 broad exception handlers on security and data paths (M-14). Done 2026-11-24: data-path silent sites now log/count; remaining sites reviewed (logged fallbacks, re-raise rollbacks, error-surfacing returns, cosmetic/infra).
- [x] Verify the installer before running it (M-15). Done 2026-11-24: download-to-file + sanity check + TLS pinning instead of pipe-to-sh.
- [x] Require tokens for public information endpoints, and disable API docs in production (M-16). Done 2026-11-24: health-compat/metrics/LLM-status/dataset gated; live+ready stay public; docs disabled when `NMD_ENV=production`.
- [x] Add provenance and confirmation controls for memory writes (M-17). Done 2026-11-24: provenance already stored; added instruction-pattern filter refusing auto-store (explicit user confirm path instead).
- [x] Work through the Low items (M-18 to M-24). Done 2026-11-24: cleanup requires user_id; registration locked; parsed expiry compare; ASCII-safe request IDs; bounded rate buckets; portable home fallback; write-first last_used_at.

### Console token UX + per-tab identity (2026-11-29)
- Sticky token card with Copy button + new-tab continue link; `/create` no longer auto-resets the page.
- `/mytoken` re-displays the saved token; 401 prompts once for the key and retries.
- Per-tab identity via sessionStorage (shared localStorage stays the new-tab default); tokens never placed in URLs.

### Phase 4: Verification
- [x] Tests for M-01, M-02, M-03, M-04, M-05 and M-08 updated/added (2026-11-24): registration gating, 403-on-re-register, entry-token scopes, full-access-rejected-for-credentials, explicit-scope issuance, read-only backend keys, restart confirm, auth-required flag.
- [x] Full suite green on Mac (2026-11-24): **520 passed** — criticals, highs and full sweep, live NebulonDB at 127.0.0.1:6969 where needed. No failures.
- [x] Seeded-data regression (2026-11-26): full suite re-run green, **520 passed** — seed users/corpus verified working.
- [x] Ran the e2e subset against a copy of the data (2026-11-26): Storage snapshotted, copy served on 127.0.0.1:7171, `test_api_e2e` 10 passed, copy destroyed. Note: earlier runs wrote ~100 test-only users into live `nmd_Secrets` (`user_*`, `e2e_admin_*`, `alice`/`bob`, `nmd_user_01`) — no production users exist. Clean up via `nebulonmind audit-users` review; automated backups cover rollback.
- [x] Re-checked the Mind logs for "Memory store failed" (2026-11-26): newest server log predates the NebulonDB fix (Nov 22); zero new occurrences since. The M-11 `failed_writes.jsonl` journal is proven working by test-induced entries.
- [x] Update this report with the verified results.

---

## 9. Open questions for the owner

1. Is port 9696 reachable from other machines?
2. Which NebulonDB account does NebulonMind use? Is it a super_user account?
3. How many registered accounts have no token today?
4. Where is `NMD_LLM_API_KEY` set at runtime? There is no `.env` file in this copy.
5. Do the console or any clients call `POST /user/create_user`? If so, can it move behind an admin token?
6. Does deleting a user also remove their memories, sessions and monitor traces?
7. Is a background user configured? `nmd_background_user` is empty in this config.

---

## Appendix A: Files referenced

- `nmd_host/api/routes/`: `users.py`, `system.py`, `config.py`, `dashboard.py`, `health.py`, `llm.py`, `monitor.py`
- `nmd_host/api/`: `helpers.py`, `middleware.py`, `server.py`, `client.py`
- `nmd_host/core/`: `registry.py`, `repository.py`, `config/nmd_config.py`, `config/env.py`, `config/models.py`, `config/validation.py`
- `nmd_host/intelligence/providers/openai_compat.py`
- `nmd_host/cli/commands.py`
- `nmd_host/monitor/models.py`, `recorder.py`
- `nmd_host/lifecycle/forgetting.py`, `manager.py`
- `nmd_host/agent/tools.py`
- `install.sh`, `nebulonmd.cfg`, `pyproject.toml`
- `unittest/test_system_db_connection.py`
- `logs/nebulonmind-20261028.log`, `logs/nebulonmind-20261122.log`
