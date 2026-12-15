# Google Chat test checklist

Goal: confirm that a task assigned to a Google-connected person is announced in Google Chat, from the assigner's own account, and that everything else still falls back safely.

Use test accounts only (for example the DEMO TEST Industries company). Do not use real team members as recipients.

## 0. What you need

- [ ] Two **Google Workspace** accounts in the same domain: **A** (assigner, an owner or manager) and **B** (assignee). Personal @gmail.com is tested separately in section 6.
- [ ] A Google Cloud project (the one behind `GOOGLE_CLIENT_ID`) with the **Google Chat API enabled** and the **Chat app configuration** filled in (name, icon, description).
- [ ] On the OAuth consent screen, add the two scopes `.../auth/chat.messages.create` and `.../auth/chat.spaces.readonly`. If the app is in testing mode, add A and B as test users.
- [ ] A backend that can reach MongoDB (this laptop currently cannot reach Atlas, so run this on the server or on a network where Atlas answers).

## 1. Switch it on

- [ ] In `backend/.env` set `GOOGLE_CHAT_ENABLED=true`, then restart the backend.
- [ ] Both A and B open YesBoss → Profile → Integrations, **disconnect Google, then connect it again**. The Google screen must now list the Chat permissions. (Anyone who connected before the switch has no Chat permission until they reconnect.)
- [ ] Confirm each connection in the database: the `google_tokens` document for A has both Chat scopes in `scope`.

## 2. Open the chat first

The API cannot start a new 1-to-1 chat, only use an existing one.

- [ ] A opens Google Chat, starts a direct message with B and sends "hi".

## 3. The main test: assigning a task

- [ ] A creates a task in YesBoss and assigns it to B (due in 3 days).
- [ ] Expect: B gets a Google Chat message in the A to B chat, written as A, naming the task, deadline and the YesBoss link.
- [ ] Expect in the database: the task has `chat_provider: "google"` and `cliq_assigned_by` set to A's email.
- [ ] Expect: B receives **no** Cliq message.
- [ ] Expect: B still has the in-app notification and the email.
- [ ] Backend log shows `gchat as-user message sent: A -> B`.

## 4. Reminders

Reminders from A only run between 09:00 and 19:00 India time, once for "due soon" (within 48 hours) and once for "overdue", and not within 12 hours of the assignment message.

- [ ] Move that task's due date to within 48 hours, wait for the next hourly run inside the window, and expect a reminder in Google Chat from A.
- [ ] Let a task go overdue (within a week) and expect the "overdue" reminder.
- [ ] Next morning at 10:00 India time, the daily follow-up for B arrives in-app and by email only (no Chat, no Cliq). This is expected: system messages are not sent as a person.

## 5. Things that must fall back safely

| Try | Expect |
|---|---|
| A never reconnected (no Chat permission) | No Chat message. Log: `has not granted Chat permission`. B still gets in-app, email, push. |
| A and B have never chatted | No Chat message. Log: `no direct chat with ...`. Same fallback. |
| `GOOGLE_CHAT_ENABLED=false` | No Chat message and the Google screen no longer asks for Chat permission. |
| Assignee connected to **Zoho** (not Google) | Message arrives in Cliq as before, nothing in Google Chat. |
| Assignee connected to nothing | Cliq bot message as before. |
| A assigns a task to A | Nothing sent (never message yourself). |

## 6. Personal @gmail.com

Google's documentation does not say whether a personal account can use this. Try the section 3 test with A and B as @gmail.com accounts.

- [ ] Note what happens. The likely failure is a `403` or `404` from `spaces:findDirectMessage` in the log. If so, personal accounts are not supported and Gmail-only people keep getting in-app, email and push.
- [ ] Paste the log lines back so the behaviour can be documented.

## 7. Before turning it on for everyone

- [ ] Sensitive scopes (`chat.messages.create`, `chat.spaces.readonly`) need Google's app verification for production use outside your own domain.
- [ ] Tell users they will see a new permission and must reconnect Google once.
