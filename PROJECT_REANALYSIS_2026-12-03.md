# YesBoss (YesB): full re-analysis after the pull

| | |
|---|---|
| **Date** | 2026-12-03 |
| **Code analysed** | `main` at `e146eac` (working tree clean) |
| **Baseline** | `PROJECT_AUDIT_REPORT.md` (2026-10-31). Every item in it was re-checked against the current code. |
| **Method** | Tests, linters and type-checks were run. Four read-only review passes (security, backend logic, new backend code, frontend and deploy) read the code. I then re-checked the highest-impact claims myself. |
| **Nothing was changed** | This report is the only file added. No code, data or server was touched. |

**How to read the labels.** `[checked]` = I confirmed it in the code myself. `[review]` = reported by a review pass that read the code, not re-checked by me. `[suspected]` = could not be confirmed.

---

## 1. Health snapshot

| Check | Result |
|---|---|
| Backend tests (`pytest`) | **975 passed** (the October audit had 119) |
| Frontend type-check (`tsc --noEmit`) | **0 errors** |
| Frontend lint (`eslint src`) | 571 problems: 423 errors, 148 warnings. 346 are `no-explicit-any`, 128 unused variables, 27 `set-state-in-effect`, 25 `purity`. Worst files: `DashboardView.tsx` 146, `CaptureChat.tsx` 86, `goalStore.ts` 26 |
| Backend lint (`ruff`) | 25 errors, 22 auto-fixable (import order, `datetime.UTC`) |
| Backend types (`mypy`) | **Crashes** because the committed `backend/.mypy_cache` is stale `[checked]`. With a fresh cache: **368 errors in 48 files** |
| CI | `pytest` is never run in CI. Lint, type-check and mypy are `continue-on-error`. Deploy runs on every push to `main`, independent of CI. `[checked]` |
| Repo | 581 tracked files, `.git` is 117 MB, 16 tracked mypy cache files of 8-9 MB each `[checked]` |

## 2. What has improved since October

Most of the critical October findings are fixed. The main control is `dependencies/tenant.py` (`require_tenant`, `require_auth`), mounted per router in `main.py`. It scans query, path, form and body for an organisation id and checks membership.

- **Account takeover set:** `forgot-password` OTP exposure is gated to non-production, role/delete are behind an admin key, `update-phone`, `sync-user` and `login` now need a valid token, owner-request approval is POST with an expiring token.
- **Cross-tenant access:** goals, tasks, finance by file id, reports templates, sessions, calendar attendee lookups, `users/search`, co-owner handling and `approve_task` self-approval are fixed.
- **Injection and files:** SSRF guard (`core/url_guard.py`), upload filename sanitising, Mongo TLS verification back on, signed OAuth state, OTP attempt limit, WebSocket client spoofing removed, CORS and docs gating correct.
- **Frontend:** the chat markdown renderer now escapes first (XSS fixed), token refresh via `onIdTokenChanged`, safe redirect helper, `proxy.ts` no longer crashes on a bad cookie, security headers added.
- **Backend logic:** PDF extraction, reminder datetime handling, goal "due tomorrow" repeats, check-in dates, escalation date parsing, co-owner checks, notification JSON serialisation, a Mongo leader lease for the scheduler.

---

## 3. Fix first (ordered)

| # | Problem | Why it matters | Evidence |
|---|---|---|---|
| 1 | **Supabase `service_role` key is committed and baked into the public JS bundle.** Its payload decodes to `role: service_role`, expiring in 2036. | Anyone can read it from the site and bypass Supabase row-level security. Rotate it. Remove it from `docker-compose.yml:25` and `docker-compose.dev.yml:25`, and drop the build arg (the frontend does not use Supabase). | `[checked]` |
| 2 | **Firebase admin key is still in git history** (commits `9f06655`, `1aa4f1e`). | Readable by anyone with repo access. Rotate and purge history. | `[review]` |
| 3 | **Org membership trusts an unverified email.** `email_verified` is stored but never checked; `/auth/signup` needs no email proof. | Someone registering `cfo@victim.com` before the real person gets member access to the inviting org (tasks, goals, captures, finance metrics). New invite flow makes unclaimed seats easy targets. | `scope.py` `is_org_member`; `firebase_admin.py:70` `[checked]` that `email_verified` is unused |
| 4 | **`set_debuglevel(1)` on SMTP in production.** | Writes the whole SMTP session, including the login and every OTP, digest and invite body, to logs. One line to remove. | `core/email_service.py:54` `[checked]` |
| 5 | **Google pull sync re-imports other assignees' copies as new tasks.** My earlier fix covered Zoho only. | A task given to two people creates stray `google_sync` tasks plus "New Task from Google Sync" notifications. | `scheduler.py:1169` matches only `google_task_id` `[checked]` |
| 6 | **Google retry creates duplicate Google tasks.** | A task with one connected and one unconnected assignee gets a new Google copy on every retry (about every 30 min) until the second person connects. A repro test produced 4 copies. | `tasks.py:317` `old_data is None or not existing_task_id` `[checked]`, repro `[review]` |
| 7 | **An assignee added to an already-synced task never gets a Zoho copy.** | The code falls back to the first person's copy id and tries to update it with the new person's token, which fails. The backfill-on-connect design cannot work. | `tasks.py:161` `[checked]` |
| 8 | **Pull syncs overwrite local status.** Google/Zoho `open` resets `in_progress` to `pending`; an `approved` task is flipped back to `completed`. | Owner approvals are undone within about 30 minutes. | `scheduler.py:1172-1178`, `tasks.py:449-453` `[review]` |
| 9 | **Finance extract and metrics are open to every org member, not just the owner.** | An employee can read the company's P&L history and trigger paid LLM extractions. `/finance/overview` and `/books/*` are correctly owner-only. A test asserts members pass. | `api/finance.py:8,18,71` use `get_current_user_optional` `[checked]` |
| 10 | **Live task and goal events never reach browsers.** The notification fix was not applied to task/goal broadcasts, which contain datetimes and fail JSON encoding. With `--workers 2` about half of all live events are also lost. | Real-time updates appear broken. | `tasks.py` broadcasts, `websocket.py` `[review]` |

---

## 4. Security

### 4.1 Still open from October
| Item | Where | Note |
|---|---|---|
| Supabase service key, Firebase key in history | see section 3 | |
| `debug_otp` fails open | `auth.py:38-40`, `config.py:128` | `ENVIRONMENT` defaults to `development`. Compose sets production, but a deploy missing it leaks OTPs. |
| Cliq attachment download sends the Zoho token to a webhook-supplied URL with redirects, no URL guard | `core/zoho/cliq.py:266-282` | `[checked]`. Needs the webhook secret to reach. |
| Cliq `bot/test-dm` open to any signed-in user; Cliq token fallback with empty `org_id` picks any tenant's token | `zoho_cliq.py:414-432`, `cliq.py:126-142` | |
| Booking falls back to the newest Zoho token of any tenant; `context.user_email` trusted from the body | `assistant.py:1297-1303`, `2391`, `3176` | Reschedule paths set `confirmed=True` |
| Push subscription endpoint stored unvalidated and later POSTed to | `push_subscriptions.py:35-49` | |
| Unescaped regex | `employees.py:57,176`, `strategy_chat.py:1205`, `scheduler.py:120`, `journal_agent.py:40` | |
| OAuth tokens stored in plaintext; `save_token` can overwrite a refresh token with `""` | `core/zoho/base.py`, `core/google/base.py`, `books_connections` | |
| HTML not escaped in digest emails | `scheduler.py:473-497`, `738-762` | Task and goal titles go into the body raw |
| Gemini key in a URL and in error logs | `core/ai_client.py:170,192` | |
| Zoho base raises at import without credentials, leftover `print` | `core/zoho/base.py:36-41` | App will not boot Google-only |
| `DEBUG` defaults to true, `load_dotenv(override=True)` | `config.py:127` | Only CORS depends on it |
| Header injection in a download name | `strategy_chat.py:1038` | |
| `ObjectId(param)` without validation (500 instead of 400) | several routers | |
| Container runs as root | `Dockerfile` has no `USER` `[checked]` | |

### 4.2 New findings
| # | Severity | Finding | Where |
|---|---|---|---|
| S1 | High | Unverified Firebase email grants membership (see section 3 #3) | `scope.py`, `firebase_admin.py` |
| S2 | High | **Rate limiter is bypassable.** The app trusts `X-Forwarded-For` from any source (`--forwarded-allow-ips '*'`) while nginx appends to a client-supplied header, so a rotating header evades the 300/min cap. The limiter dict also never evicts keys. | `main.py:27`, `start-standalone.sh:36-42`, `deploy/nginx/*.conf:18` `[checked]` config; exploit `[review]` |
| S3 | High | **`/api/v1/health` is unauthenticated, exempt from rate limiting, and calls `connect_mongodb()` on every request** (new client plus index creation). `/init-collections` is unauthenticated too. | `health.py:12-30` `[checked]` |
| S4 | High | SMTP debug logging (section 3 #4) | `email_service.py:54` |
| S5 | High | Finance extract/metrics not owner-only (section 3 #9) | `finance.py` |
| S6 | Medium | **A self-chosen role of "owner" gives employees owner-level file visibility.** `_file_scope` trusts `users.role`, which is client-supplied at signup and `sync-user`. | `strategy_chat.py:49-58` `[checked]`, `auth.py:721` |
| S7 | Medium | `sync-user` trusts `phone_verified` and `role` from the body; sending `phone_verified: true` skips the OTP requirement. | `auth.py:681,705,721,733` `[review]` |
| S8 | Medium | **Invite-only beta can be bypassed** by creating a Firebase account directly; `get_current_user` accepts any valid token. `sync-user` also deletes the Firebase user of anyone not found in the database. | `auth.py:245,368,713-719` `[review]` |
| S9 | Medium | `core/identity._member_record` resolves ObjectId and uid across all organisations and accepts any email, so a member can assign work to another tenant's user or an outside address (which then gets notification and Cliq messages). | `identity.py:175-200` `[review]` |
| S10 | Medium | Spam/phishing relay: any signed-up user can email or Cliq arbitrary addresses through task, goal, meeting and invite flows. `/org-chart/invite` sends up to 20 mails per call with a custom note and no quota. | `org_chart.py:265-327`, `notification_service.py` `[review]` |
| S11 | Medium | Unauthenticated email sending: `/auth/send-otp` and `/forgot-password/send-otp`; the second reveals whether an account exists. `POST /auth/check-phone` returns an account email for a phone number without auth. | `auth.py:354-411,880-914,1064-1130` `[review]` |
| S12 | Medium | Within-org privacy: other members' chat history, strategy sessions, uploaded document text and the whole-org document set in the assistant prompt are readable by any member. | `strategy_chat.py:1044-1062,1377-1428`, `assistant.py:4024-4085`, `prompt_engine.py:423-436` `[review]` |
| S13 | Medium | **Domain squatting:** any user can claim any domain for an org; real colleagues with that domain then auto-join the squatter's org. | `organizations.py:49-61`, `employees.py:338-352` `[review]` |
| S14 | Medium | Cliq webhook has no timestamp or nonce, so a captured request can be replayed. Button taps are never deduped. The shared secret doubles as a static bearer token. | `core/zoho/cliq.py:90-110`, `task_interaction_agent.py` `[review]` |
| S15 | Medium | Capture email intake saves the attachment to disk before the rate limit and de-duplication run; `Content-Length` is the only size cap; the secret can be passed in the query string. | `capture_intake.py:126-214`, `capture_inbox.py:65-71` `[review]` |
| S16 | Medium | Mail digest sends sender, subject and a 300-character preview of up to 40 emails to a third-party LLM with no explicit consent flag; each refresh costs an LLM call with no throttle; no TTL index despite the "30 minutes" docstring. | `core/mail_digest.py` `[review]` |
| S17 | Low | Zoho Books: a sync already running can write the old org's figures after `select-org`, or re-create the snapshot after `disconnect`. | `books_sync.py:70`, `books.py:189-235` `[review]` |
| S18 | Low | Any signed-in user can list every org id and request co-ownership; `by-domain` returns the primary owner's name and email. `goals.py:385` writes onto another tenant's parent goal. Avatar path built from a raw email (`../`). `owner-requests/{id}/status` is unauthenticated. `CSRFMiddleware` only runs when `CORS_ORIGINS` is set. Error text returned to callers in several routes. Books and Zoho state share one HMAC key with no purpose binding. | various `[review]` |
| S19 | Low | Mongo TLS escape hatch (`MONGODB_TLS_INSECURE`) is not blocked in production. | `database.py:51-64` `[review]` |

---

## 5. Backend logic and sync

| # | Severity | Finding | Where |
|---|---|---|---|
| B1 | High | Google retry duplicates (section 3 #6). | `tasks.py:317` |
| B2 | High | Pull syncs overwrite and downgrade status (section 3 #8). Google also never sees tasks completed in Google's own apps (no `showHidden`) and does not page past 100 items. | `scheduler.py:1172`, `gmail_tasks.py:60-70` |
| B3 | High | Late-added assignee gets no Zoho copy (section 3 #7). | `tasks.py:161` |
| B4 | High | Google pull re-imports other assignees' copies (section 3 #5). | `scheduler.py:1169-1185` |
| B5 | High | Live events lost: task/goal broadcasts fail JSON encoding; per-worker socket manager loses about half with `--workers 2`. | `websocket.py`, `tasks.py` |
| B6 | High | **Goal deadline escalation never fires** (`goal_escalation_level` is never initialised and the query uses `$lt`). Goal `due_date` is stored raw, so date-only goals go overdue at 00:00 UTC. | `scheduler.py:619-709`, `goals.py:358` |
| B7 | Medium | **Changing a due date does not reset reminder and escalation flags**, so an extended task is never reminded again. | `tasks.py:795-822` |
| B8 | Medium | Multi-assignee tasks remind and escalate only the first assignee. | `scheduler.py:58-69` |
| B9 | Medium | `delete_google_task` deletes only one copy of a multi-assignee task (single list id, single task id). Zoho delete falls back to another person's id. Copies of assignees removed by an edit are never deleted. The gate in `delete_task` itself is currently harmless. | `tasks.py:468-488,242,949` |
| B10 | Medium | Scheduler robustness: lease (15 min) renewed once per tick, so a long cycle hands the lease over and jobs run twice; lease not released on shutdown; an exception in the weekly review email repeats the hourly block every 5 minutes; hourly jobs can skip an hour (`hour == 8`); no "sent today" record for digests and morning prompts; weekly jobs run daily. | `scheduler.py:22-42,1538-1545,1745-1816` |
| B11 | Medium | One user's exception aborts every sync loop; a failed Zoho fetch still advances `last_task_sync_at`; `list_personal_tasks` returns `[]` on non-200. | `scheduler.py:1003-1067`, `mail_tasks.py:213` |
| B12 | Medium | Zoho copy ids are saved only after all assignees finish, so a pull in between imports the fresh copy. | `tasks.py:187-193` |
| B13 | Medium | Cliq follow-up resends every tick when a due date has an offset (`+05:30`); a whole-thread `$set` can lose a reply that arrived in between; `next_followup_at` is moved even after a failed send. | `scheduler.py:1664-1724`, `task_interaction_agent.py:387` |
| B14 | Medium | MoM reminder fires for every ended meeting because `mom_uploaded` is never set. | `scheduler.py:152-168`, `meetings.py:754` |
| B15 | Medium | `ai_client`: new client per call with the default 600 s timeout and no fallback; Gemini path calls `models/None`; Anthropic `IndexError` on empty content. | `core/ai_client.py` |
| B16 | Medium | `file_processor`: unbounded chunks (can exceed Mongo's 16 MB), serial paid embeddings on the OpenAI path, zero vectors stored on failure, CPU-bound extraction on the event loop, `/batch-process` has no size cap. | `core/file_processor.py` |
| B17 | Medium | `database.get_database()` creates a new Mongo client with a 15 s stall on every call while the database is down; `_ensure_collections` races between the two workers and a failure aborts all later indexes. | `database.py:66-93,231` |
| B18 | Medium | Weekly review, `/books/sync` and `/me/understanding` do synchronous or long work in the event loop; sync `webpush()` has no timeout and any error deletes the subscription; Firebase `get_user` is a network call on every request. | various |
| B19 | Medium | Idempotency and indexes: `financial_metrics` has no unique `(org, file)`; `task_comments` has no index; no index on `users`, `meetings`, `goals.due_date`, sync id fields, `org_chart_members.email`; case-insensitive email regexes cannot use an index; `linked_copies` scan has no index. | `finance_auto.py:189`, `database.py:99-228` |
| B20 | Low | `delete_task` recalculates goal counts before deleting the task; legacy string `assignee_id` sends notices to the first letter; `sweep_capped_tasks` takes 100 unsorted rows; Gemini and Zoho `Z` suffix on offset dates; `core/cache.py` is not thread-safe; `learning.py` workload math; fire-and-forget `asyncio.create_task` without a kept reference. | various |

---

## 6. Frontend

| # | Severity | Finding | Where |
|---|---|---|---|
| F1 | Medium | **ID token in localStorage and in WebSocket URLs**; WS reconnects forever on auth rejection. | `AuthContext.tsx:193`, `useWebSocket.ts`, `NotificationWatcher.tsx:59-104` |
| F2 | Medium | `YourFilesCard` opens a server-typed blob in a new tab on the app origin (HTML or SVG would run with access to the token). | `YourFilesCard.tsx:121-122` `[checked]` |
| F3 | Medium | `ignoreBuildErrors: true` still set although `tsc` is clean; CSP has no `script-src`, so it would not stop XSS. | `next.config.ts:5,23-31` `[checked]` |
| F4 | Medium | **Chat state race:** switching chats while a reply is in flight can write the old chat's messages into the new one, and the stream has no abort. | `CaptureChat.tsx:1495-1578,658-715,2313` |
| F5 | Medium | **My file-memory change clears `notes_file_id` before the work succeeds**, and an upload failure in the "ask about the file" path is swallowed. A failed save loses the file for the follow-up. | `CaptureChat.tsx:1286,1323` `[checked]` for the clearing |
| F6 | Medium | `handleMeetingNotes` can say "no action items" while analysis is still running (45 polls, about 68 s), and a poll error causes a duplicate capture on retry. | `CaptureChat.tsx:1072-1077` |
| F7 | Medium | `fetchSessions` replaces the whole list, dropping unsent chats; add/rename/delete failures are silent. Chats, `file_text_preview`, task AI chats and capture suggestions persist in localStorage and some keys survive sign-out. | `sessionStore.ts:191-309`, `AuthContext.tsx:65-79` |
| F8 | Medium | `role \|\| "owner"` is sent to the assistant while `role` is still loading. Matters only if the backend trusts it. `[suspected]` | `CaptureChat.tsx:616,653,2025` |
| F9 | Low | `/components-demo` is public in production `[checked]`; `addGoalFromWs` does not dedupe; `NotificationWatcher` effect re-runs on object identity; unchecked `res.ok` in `notificationStore`, `sessionStore`, `DashboardView`; Math.random org id on employee onboarding; unencoded email in a query; 12 `console.log` calls; two components poll KPI every 30 s in background tabs; raw cookie writes in owner onboarding; reverse-tabnabbing in `BooksFinancials`. | various |
| F10 | Low | Accessibility and layout: placeholder-only inputs without labels (`CaptureChat.tsx:200`, `DecisionsView.tsx:161-167`); fixed `min-w-[280px]/[300px]` cards can overflow at 320 px. | |

---

## 7. Deploy, CI and repository

- **Deploy:** `git reset --hard`, `git pull`, `docker compose build --no-cache` on every push to `main`, with no rollback, no health gate and no test gate.
- **CI:** frontend `tsc` and lint and backend ruff and mypy are `continue-on-error`; backend CI never runs `pytest` `[checked]`.
- **`uvicorn --workers 2`:** scheduler leader lease helps, but websockets, rate limiting, Books sync locks, due-date debounce and capture dedupe are all per process.
- **Repo clutter:** tracked `backend/.mypy_cache` (16 files), `h origin main --force`, `null`, `~$K1.docx`, `ignore/~$…docx`, `backend/uvicorn.err/.out/.pid`, `backend/test_report.pdf`, `final1.pdf`, `K1.docx`, `Untitled-1.png`, `pdf_content.txt`, `ninja.txt`, about 25 `backend/*.json` test blobs (one named `reset_body.json` contains a `password` field that was not opened), and about 20 root planning notes. `.gitignore` lacks `.mypy_cache/`, `.ruff_cache/`, `*.pid`, `*.out`, `*.err`, `~$*`.
- **Stash:** `stash@{0}` "dashboard-edits-before-pull" holds three unapplied dashboard files (not mine).

---

## 8. Test gaps

Tests exist for the new features, but these have **no HTTP-level negative tests** (401 or cross-tenant 403):
`/books/*`, `/finance/overview`, `/finance/choices`; employee versus owner on `/finance/extract` and `/finance/metrics` (an existing test asserts members pass); `/assistant/split-requests` and `multi-results`; `/zoho/cliq/threads`, `/nudge`, `/summarize`, `/bot/test-dm` and webhook replay; `/org-chart/invite`; `/me/understanding`; `/capture-inbox/address` and `/regenerate`; Zoho and Google `auth-url`, `status`, `disconnect`; `core/identity._member_record` across organisations; and the pull-sync paths in section 5 (B1-B4, B7, B9) have no tests.

## 9. Not verified

- Whether the Supabase and Firebase keys were already rotated, and whether Firebase allows direct email/password sign-up with the public key (decides how exposed S1 and S8 are).
- Whether the Cliq `download_url` can be attacker-shaped (the Deluge handler was not seen).
- Zoho `PER_PAGE=200` limit, `modifiedTime` format, MongoDB version behaviour for dotted email keys, Gemini `showHidden` behaviour of the Google Tasks API, and whether users consented to journals and notes going to a third-party embedder.
- The 900+ new tests were not reviewed individually.

## 10. Suggested order of work

1. **Today:** rotate the Supabase and Firebase keys and remove the Supabase key from compose files; delete `set_debuglevel(1)`; set `ENVIRONMENT=production` as a hard requirement.
2. **This week:** require `email_verified` (or a claimed seat) for email-based membership; make `/finance/extract` and `/metrics` owner-only; fix the rate limiter trust and make `/health` a cached ping; remove the `role == "owner"` fallback and the body-trusted `role` and `phone_verified`; run the sync fixes (B1-B4, B7, B9) together with tests.
3. **Next:** scheduler robustness (B10, B11), goal escalation and due-date normalisation (B6, B7), websocket JSON and cross-worker delivery (B5), frontend state races (F4-F7), CI gating (`pytest`, blocking `tsc`, remove `ignoreBuildErrors`).
4. **Hygiene:** untrack the cache and stray files, clean history, fix ruff and the mypy cache, deal with the lint backlog by area.
