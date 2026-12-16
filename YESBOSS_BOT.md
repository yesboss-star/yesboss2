# Roger (the YesBoss bot) — how it works

Roger is the name of the bot. A short daily chat for the **owner**, on the **Dashboard page only**. It asks a few questions, saves every answer, and now also shows the owner which employees are falling behind.

**Status:** built and tested with test data. Not yet tried by a real owner in the real app. Not committed or pushed. Backend tests: 1254 passing.

---

## 1. Who sees it, and where

| | |
|---|---|
| **Who** | Owners only. Employees get nothing (the backend refuses them with 403). |
| **Where** | Owner Dashboard page only. Never on Profile or other pages. |
| **Web** | A button in the bottom-right corner opens a chat card. It opens by itself once a day. |
| **Phone / Android** | A round bubble you can drag. It snaps to the left or right edge, half hidden. Tap it to open a bottom sheet. The bubble position is saved. |

---

## 2. The daily chat, step by step

The bot asks the questions in this order. A question is skipped if it is already answered, so a reload carries on where you stopped.

| # | Step | What happens |
|---|---|---|
| 1 | **Hello** | A different greeting each day. "Sure, let's go" or "Not now". |
| 2 | **How often** | Asked only the first time: every day, or custom days. |
| 3 | **Mood** | Great / Good / Meh / Rough, then an optional note about why. The reply can compare with yesterday. |
| 4 | **Yesterday's follow-up** | If you set priorities yesterday: "All done / Some of it / Not really", using the real task status. Unfinished ones can be carried over to today. |
| 5 | **Priorities** | Always asked. Add 1 to 10 (first day at least 5). The tap-to-add chips come only from the owner's real work (late and blocked tasks, the pile waiting for their OK, their active goals, yesterday's unfinished items). No data means no chips. |
| 6 | **Weekly goal** | One line is enough. |
| 7 | **"Has your goal changed?"** | Only if there are new tasks (last 7 days) that belong to no goal. See section 4. |
| 8 | **Roger's goal suggestions** | Only if related tasks or goals are found. See section 4b. |
| 9 | **Team check** | Only if someone is falling behind. See section 3. |
| 10 | **Suggestions** | Any ideas for the bot? Type one, or let it suggest A / B / C. |
| 11 | **One open question** | A different question each day (12 of them, no repeat for 7 days). |
| 12 | **Summary** | Shows what was saved, with two buttons (section 5). |

Also available any time: **Later** (remind in 1 hour / tomorrow / skip today) and **Close**.

### Refresh-safe
- Every answer is saved as it is given. A question you **skip** is saved too, so it is not asked again today, even after a refresh.
- The conversation itself is kept in the browser for the day, so a refresh shows the earlier messages and carries on at the next unanswered question.
- No made-up content: if the AI cannot think of ideas, Roger says so and lets the owner type their own, instead of showing fixed examples.
- A priority that is already one of the owner's open tasks (a "Finish: ..." or "Unblock: ..." chip) is not created a second time by "Add priorities as tasks".

### It learns and does not repeat itself
- Wording changes every day. The script is built once a day from your history.
- Questions you keep skipping (goal, suggestions, open question) come back only every 3rd day. **Mood and priorities are always asked.**
- If you skipped priorities 3 times in the last 5 check-ins, it asks for just 1.
- It notices patterns: the same priority 3 days out of 5, 3 heavy days in a row, rising mood, and streak milestones (3, 7, 14, 21, 30, 50, 100 days).
- It adds one line about the company: "N tasks overdue, N blocked, N goals running late".
- The AI re-words lines and replies to what you wrote. If the AI is slow or down, ready-made lines are used. The bot never blocks on AI (15s for the script, 7s for a reply).
- AI limit: 30 AI calls per owner per hour.

---

## 3. Team check: who is falling behind (new)

**Who is listed:** up to 3 people, the most behind first. All of these must be true, using the last 30 days of tasks:
- at least 3 tasks,
- less than 60% finished,
- at least 1 overdue task.

**Not counted:** the owner, the bot's own tasks, archived or cancelled tasks. A task waiting for review (`pending_review`) counts as done by the employee. Only the first named person on a shared task is counted.

**What the owner sees per person:** tasks done out of assigned, overdue, blocked. Then two buttons:
- **RCA:** the likely causes (overdue, nothing finished, too many open tasks, blocked work, no updates for 7+ days) and other ideas (1:1, lighten the workload, remove blockers, pairing or training).
- **PIP plan:** a suggested plan with a goal, 5 steps and a review date 30 days out.

**The flow after RCA:**

```
RCA shown
  -> "Should I send this to <Manager>, <Name>'s reporting manager?"
       -> Yes -> "Are you sure? No task is created or changed." -> Yes, send it -> message sent
       -> Not now -> nothing sent

If the person has NO manager, the bot offers:
  1. Message the person directly (a friendlier text)
  2. Assign a manager (pick from the org chart) -> then asks to send to that manager
  3. Skip
```

**Rules:**
- The message goes in-app and by email (and push/Cliq if the person has them on, following their notification settings).
- **No task is created, updated or deleted.** The bot only sends a message.
- The same message to the same person is sent once a week. A repeat says "already sent".
- The text is built on the server from saved numbers, never from what the page sends.
- Assigning a manager is checked: both people must be on the org chart, and no reporting loops.
- The causes and the plan come from fixed rules, so they always work. The AI may re-word them, but only from the same numbers.

---

## 4. "Has your goal changed, or are you working on something else?" (new)

- Shown when tasks created in the last 7 days belong to **no goal**, for **anyone in the company** (not only the owner's tasks).
- The bot lists a few of them, then asks. Answers: "My goal changed", "Something else", "No, same as before". An optional note can be added.
- The answer is saved, and Let's Talk remembers it (section 6).
- **Owner side only for now.** The employee side is not built.

---

## 4b. Roger groups related tasks into a goal (new)

Roger looks at every open company task that belongs to **no goal** (created in the last 60 days) and at the active goals. The AI proposes, plain word-matching rules take over if the AI is down or finds nothing. Up to **3 suggestions a day**.

| Suggestion | What Roger asks | If you say yes |
|---|---|---|
| **Group** | "These 3 tasks look related (with the reason). Make them one goal called “X”?" Buttons: Yes, create goal / Change name / Not these / Skip the rest | A new goal is created, **owned by you**, and the tasks are linked to it. The tasks keep their own people. |
| **Merge** | "“Task” looks related to your goal “G”. Merge them?" Buttons: Yes, merge / No | That one task is linked to the goal. |

- **Always asks twice:** Yes, then "Are you sure?". The AI never changes anything alone.
- **Nobody is notified**, including the employees. Only the goal link of a task changes. Nothing is deleted.
- **"No" is remembered.** The same suggestion is not shown again.
- Made-up ids from the AI are thrown away. Everything is checked against real tasks and goals. If a task got a goal in the meantime, it is left alone.
- Goals created by Roger are real company goals, so unlike the bot's own tasks they **do appear** in digests and owner alerts.
- Grouping needs two shared words in the task titles when the AI is not used, so one common word cannot chain unrelated tasks.
- API: `GET goal-links`, `POST goal-links/apply`, `POST goal-links/dismiss`. Code: `backend/app/core/goal_links.py`.

---

### 4c. Plans the day from real data, and understands what you type
- **Daily plan (one AI call a day).** The AI looks at the owner's real data (yesterday, late and blocked tasks, the pile waiting for their OK, new tasks without a goal, people falling behind, what they keep skipping) and decides: which topics to cover today, in what order, which priority chips to offer, and, when something deserves it, one direct question about a real item (for example "The lease is late. What is stopping it?").
- **Code checks the plan.** The AI can only pick from real items (it names them by id, so it cannot invent one). Mood always comes first and priorities are always asked. It may leave out goal, suggestions and the open question on a busy day, but it can never drop follow-up, goal check, grouping or the people-falling-behind step, only reorder them. If the AI is down or answers nonsense, the standard order is used.
- **Understands what you type.** Answers to the mood note, goal, suggestion, open question and the focus question are read by the AI with the owner's open tasks in view. It replies in one line and may propose **one** change: add a priority, create a task for the owner, or move one of the owner's own tasks to a new date (today to 60 days ahead).
- **It always asks first.** A proposed change shows as "Move 'X' to 19 Dec? I will only do it if you say yes" with **Yes, do it** and **No thanks**. Nothing changes until Yes. The server checks it again: only the owner's own open tasks, never a task shared with others, nobody is notified, and the deadline history records the move.

## 5. The two buttons at the end

| Button | What it does |
|---|---|
| **Add N priorities as tasks** | Creates each priority as a task: Medium priority, assigned to the owner, normal due date, marked `source: daily_checkin`. No assignment notifications. Safe to click twice or retry: no duplicates. |
| **Save as weekly goal** | Creates a real goal from the weekly goal line (once only). It uses the normal goal code, so it also sends the usual goal notifications and one AI analysis. |

**The bot's own tasks and goals are kept out of** the owner alerts, the 8:00 digest, overdue follow-ups and the "late tasks" lists. The owner's own list is not reported back to the owner.

---

## 6. Memory: who else remembers the answers

- **Let's Talk** (the assistant) and the **Daily brief** can use the owner's last 14 days of check-in answers: mood, weekly goal, priorities, suggestions, open answers, goal-change notes.
- **Owner only.** Never shared with employees or other owners. Capped at 1800 characters.
- Not used for one-word messages, task delegation or "forget it" type messages.
- The Daily brief shows the line "Your goal this week: …".

---

## 7. Where the data lives

| What | Where |
|---|---|
| Daily answers | MongoDB collection `daily_checkins`. One record per owner per day (unique on org + user + date). Includes the day's script, team list, sent flags. |
| Owner settings (days, bubble side and position, snooze) | On the `users` record, under `daily_checkin`. |
| Manager set from the bot | `org_chart_members.manager_email` (the same field the org chart page uses). |
| Message sent | `notifications`, type `performance_flag`. |

**API** (all under `/api/v1/daily-checkin`, owner only): `today`, `progress`, `complete`, `snooze`, `prefs`, `script`, `react`, `suggestions`, `add-tasks`, `save-goal`, `history`, `team-watch`, `team-watch/notify`, `team-watch/assign-manager`, `goal-links`, `goal-links/apply`, `goal-links/dismiss`.

**Code:**
- Backend: `backend/app/api/daily_checkin.py`, `backend/app/core/daily_checkin_talk.py`, `backend/app/core/team_watch.py` (plus a small memory hook in `backend/app/api/assistant.py`).
- Frontend: `frontend/src/components/checkin/CheckInBot.tsx` (container, bubble, sheet), `CheckInChat.tsx` (the chat), `frontend/src/lib/checkin.ts` (API calls).
- Tests: `backend/tests/test_daily_checkin.py`.

---

## 8. Not built yet / known limits

**Not built**
- **Employee version of the bot.** To be decided with the team. Idea: a short check-in on the Task page, and the goal-change question for employees.
- The employee side of "Has your goal changed?".

**Limits to know before real use**
1. The team list is only as good as the task data. Someone who works but never updates tasks will look "behind".
2. People on leave or new joiners can be flagged. The bot does not know about leave.
3. If most tasks in a company have no goal, the "goal changed?" question can come up almost every day.
4. The manager message says "performance improvement plan". It is only sent after "Are you sure?", but it is sensitive text going to a real person.
5. "Save as weekly goal" sends the normal goal notifications to the owner and makes one AI call.

---

## 9. How to check it by hand

1. Log in as the **owner**, open the Dashboard. The bot button (web) or bubble (phone) should appear. Log in as an **employee**: it must not appear.
2. Answer the questions. Reload halfway: it should carry on where you stopped.
3. Finish, then press **Add priorities as tasks** twice. Tasks appear once, as Medium priority.
4. Next day: check the greeting changes and the follow-up on yesterday's priorities uses real task status.
5. **Team check:** it appears only if someone has 3+ tasks, under 60% done and at least 1 overdue. Open RCA, then send to the manager. Confirm the manager gets the in-app message and email, and that **no task changed**.
6. Try a person with **no manager**: you should get the three choices.
7. Ask Let's Talk something like "what is my weekly goal?". It should know your check-in answer.
8. **Roger's suggestions:** create two related tasks with no goal (for example \"Acme renewal draft\" and \"Acme renewal pricing\"). Roger should offer to group them. Say yes twice, and check one new goal exists with both tasks linked and nobody notified.
9. On a phone: drag the bubble to the left, reload, and check it stays there.
