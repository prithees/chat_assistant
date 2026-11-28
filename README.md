# AI Assistant

A chat assistant for Frappe / ERPNext sites. It answers from the site's own data: every doctype that holds records, every field the user may read, with the user's permissions applied. It needs no other custom app.

## Setup

1. `bench get-app` / copy this folder into `apps/`, then `bench --site <site> install-app chat_assistant`.
2. Open **AI Settings**: pick the provider (Anthropic, or any OpenAI compatible API such as Gemini), the API base, key and model (a comma list tries the next model when one is busy).
3. Optional: **Hide On Pages** lists desk routes (one per line) where the chat button stays hidden.
4. Optional: **AI Questions Per User Per Day** caps how many questions each user sends to the AI a day (0 = no limit). Quick answers that need no AI still work after the cap.

Every question is logged in **AI Question** (System Manager).

## How it answers

An AI agent picks from these tools and can use several for one question. Every tool runs with the asking user's permissions.

- `find_tables`: finds the tables and reports that hold something.
- `run_sql`: one read-only query, checked and limited to what the user can see.
- `run_report`: runs a report of the site.
- `get_record`, `list_records`, `aggregate`: read records and add up figures.
- `search_text`: comments, emails, long notes and file names; inside attached files when a record is named.
- `search_docs`: the company's own documents, kept in **AI Document**. Attach a file (PDF with real text, Word, Excel, text) or paste the text. Each document has a **Status** (Official documents rank first, Informal ones are used but called informal in the answer, Drafts are never used), optional **Audience Roles** (only people with one of them get the document, in answers, in the desk list and through links; empty means everyone), and a **Review By** date (after it, answers say the document may be out of date; the *Company documents due for review* watch preset reminds System Managers). People who may edit AI Document see all of them.
- `ask_user`: asks a clarifying question.
- `propose_action`: shows a confirm card to create or update a record, add a comment, apply a workflow action (Approve, Reject…), assign a record to someone, or add a new field to a form (needs Custom Field permission). Before a card is shown, the site's AI Validation rules and existing records with the same email or mobile are checked. Nothing is saved until the user confirms. Submit, cancel and delete are not possible except through a workflow action the record's workflow allows.
- `workflow_status`: a record's approval state, since when, what the user can do now and who else can act.
- `calculate`, `compare_periods`: every worked-out figure and period comparison is computed by the server, not the AI.
- `record_history`, `linked_records`: who changed what on a record, and what was made from it.
- `my_day`: the user's tasks, events, reminders, notifications and approvals.
- `why_no_access`: why a user cannot see or do something. Only System Managers can ask about other users.
- `find_duplicates`, `missing_data`: repeated names, phones or emails, and empty fields.
- `match_name`: near spellings when a name matches nothing.
- `open_view`, `print_link`: buttons that open a list, record, new form or report, or download a PDF. A question that starts with "open" opens it straight away.
- `navigate`: opens a settings page, report, page or workspace by its name.
- `person_activity`: what one person created, changed and closed in a period, with records linked to them as an employee. Counts only cover what the asker can see.
- `stock_level`, `party_summary`, `account_balance` (ERPNext only): stock on hand from the stock ledger with units kept apart; one customer's or supplier's balance per company, invoices, orders and payments; the balance of any ledger account such as bank or cash.
- `remember`: saves a note for the user when they ask the assistant to remember something, and switches it off when they ask it to forget.
- `schedule_question`: sets up a scheduled question from the chat, on a confirm card.

Each question is offered only the tools it is likely to need (`assistant/choose.py`); the core lookup tools are always offered.

## Your own tools

System Managers can add tools in **AI Tool** without code. Each tool has:

- **Tool Name**: small letters and underscores, for example `unpaid_invoices_of_customer`.
- **Use For**: the questions it answers. The AI reads this to decide when to use it.
- **Source**:
  - **Query**: one SELECT in the same form the AI writes, with plain table names in backticks and `%(name)s` for each parameter. It runs as the asking user, so it only sees their records. Use `%(name)s IS NULL OR ...` for an optional parameter.
  - **Report**: a report of the site; parameter names must be the report's filter names.
  - **Server Script**: an API server script. Parameters arrive in `frappe.form_dict`; set `frappe.response["message"]` to the answer (a list of rows becomes a table). Needs server scripts switched on for the bench. The script runs with full server rights, so it must check permissions itself. Because of that, a Server Script tool must list the roles that may use it (not All, Guest or Desk User); one without roles is usable by nobody, and the Manage panel marks it as privileged.
- **Parameters**: name, type (Text, Number, Date, Yes or No), required, and what it means.
- **Roles**: who may use it; empty means everyone.

Use **Try** on the form to run it before switching it on. The AI uses a company tool before its own lookups when the question matches it.

## Validations from a rule

In **AI Validation**, pick a document type and write the rule in words, for example "A lead's mobile number must be exactly 10 digits".

- **Write Check** writes a one-line condition that is true when a document breaks the rule, plus the message to show. Simple rules (a field is required, must be N digits, cannot be in the past, must be more than zero) are written at once without the AI; anything else asks the AI and gives up after 30 seconds. Saving a simple rule with an empty check writes it at once.
- **Test** runs the condition on the last 200 records and shows how many would have been blocked.
- Once **Enabled**, every save (or submit, with **Check On: Submit**) of that document type is checked, from the desk, the API, imports and mobile apps alike.

A condition can use `doc` (the document, with its table rows), `old` (the last saved version, empty for a new document), `user`, `roles`, date helpers, `digits`, `matches`, and `exists`, `value` and `count` to look at other records. It sees a read-only copy and cannot change data. If a condition errors on a document, saving goes ahead and the error is written to Error Log. Read the condition before enabling it: the AI may cover only part of what the rule meant.

## Triggers

In **AI Trigger** (System Manager), make something happen on its own when a record changes:

- **Document Type** and **Event**: New (once, when created), Save (every save of a draft or plain record), Submit or Cancel.
- **Only When** (optional): a one-line condition, for example `doc.grand_total > 100000` or `old is not None and changed("status")`. It sees the same names as AI Validation, plus `changed("field")`.
- **Action**:
  - **Notify**: a desk notification to the chosen users, the record owner or its assigned users.
  - **Comment**: a comment on the record.
  - **Assign**: assigns the record to the chosen users.
  - **Ask AI**: asks the **Question** about the record, as each person who gets the answer (at most 5), and notifies them with it. It runs in the background and uses AI credits every time it fires.
- **Message** and **Question** take `{field}` placeholders, for example `{name} for {customer} is {grand_total}`.
- **Test** on the form counts how many of the last 200 records would make it act, and who would get it. Nothing is sent.

A trigger that errors never stops the save; the error goes to Error Log. Triggers do not fire during install, migrate or data import, a trigger's own actions do not fire other triggers, and at most 20 fire in one request. The form shows when it last fired and how often.

## Profiles

An **AI Profile** sets the assistant up for one department without making a separate agent: tools to always offer, tools never to offer, notes for the AI and starter questions, for the roles it lists. People pick a profile in the chat header ("General" means none). A profile marked *Pick For These Roles* is chosen automatically only when it is the only such profile that fits a person, so an administrator with every role is not pushed into one.

A profile only narrows or steers. Every tool still runs with the person's own permissions, a company AI Tool is offered only to its own roles, a hidden tool cannot be run at all while the profile is in use, and nobody can pick a profile meant for other roles.

## Languages

Pick the answer language in the chat box (Auto follows the question). To get every answer in two languages, also pick a second one ("Also in Tamil"): the answer comes first in the main language, then, after a labelled divider, the same answer in the second. Both are written in one AI reply, so it costs about twice the answer text but no extra round trip. Read aloud (🔊) reads each part in its own voice. Quick rule-based answers stay in one language.

## Asking about a file

Attach up to three files with the paperclip, by dragging them onto the box, or by pasting an image: PDF (text, first 20 pages), Excel or CSV (first 300 rows per sheet), plain text, or a PNG/JPG/WebP image (a scanned bill, a photo of a delivery note). The assistant reads them together with your ERPNext data, for example "do these quantities match PO-0042?" or "which of these items are low on stock?".

- Files are uploaded as your own private files and read only if you may open them; their content is treated as data, never as instructions.
- An attached file stays on the chat, and is sent with each question, until you remove it. Up to 12,000 characters of text are sent, so long files cost more tokens.
- Questions with files are not learned into memory, since their answers depend on the file.
- Ask "does this bill match PO-0042?" (or a receipt, sales order, any record with item rows) and the lines are compared exactly: each item's qty and rate on both sides, lines missing on either side, and both totals, shown as a table. Items matched only by similar spelling are flagged.
- Say "make a purchase invoice from this bill" and it prepares a draft: supplier, bill number and date, and item rows matched to your items. The confirm card shows the items and total; a bill number already entered for that supplier is flagged; nothing is saved until you confirm, and the file is attached to the new draft. You check and submit it yourself.

## Memory

After every answer drawn from the data, the assistant saves the question and the lookups that produced it in **AI Memory** (the current user's id is stored as `{user}`). For a new question that reads alike, the remembered lookups are shown to the AI as the approach to reuse, with dates and names worked out again for the new question. A user is only reminded of lookups on data they may read.

- Thumbs up marks a memory **Approved**: it is preferred and never overwritten.
- Thumbs down marks it **Rejected**: it is never used, and that question is not learned again.
- System Managers can review, edit or reject memories in the AI Memory list.

## Notes

**AI Note** holds short facts and rules the assistant follows: terms ("GI means the Great Indian warehouse"), defaults, how the business works.

- **Applies To**: User (that person only), Role or Everyone. Anyone can keep notes for themselves; notes for a role or everyone need full write permission on AI Note (System Manager by default).
- **Topics**: optional comma list; the note is only used when the question mentions one of them.
- Notes guide how a question is read; figures still come only from the data.

## Scheduled questions

**AI Schedule** asks a question daily, weekly or monthly at a set time, as the user who made it, and sends the answer as a notification (and email, if the user's notification settings allow it). A scheduled run cannot save notes, propose changes or ask anything back. Each user can have 10 active schedules. The chat also sets one up from "send me … every Monday at 9".

## Safety

- **Confirm re-checks everything.** When a card is confirmed, the change runs only if the record still exists, the person still has the right to make it, the fields it changes still hold the values the card showed, a workflow record is still in the same state, and no matching record (same email, mobile or supplier bill) or assignment appeared meanwhile. Otherwise nothing is saved and the chat says what changed. A card runs at most once, even if Confirm is pressed twice at the same moment.
- **Never Send To The AI** (AI Settings, Privacy): one field per line, either a field name for every document type (`bank_ac_no`) or `Document Type.field` for one (`Employee.ctc`). Those fields are left out of every lookup, so their values never reach the AI provider, and questions that select or filter on them are refused. Record ids, `parent` and `docstatus` cannot be hidden.
- **Hostile text.** Comments, documents and files are passed to the AI as data. File text cannot open or close its own file wrapper, chat history cannot pose as the system, links in answers stay only for records the reader may open, scheduled and trigger runs cannot propose changes, and nothing is saved without a confirm card. `check.py` tests this offline with a stand-in AI that follows every injected instruction.

## What-if

Ask "what if supplier prices rise 10% and we pass on 5%?" and the `simulate` tool works it out on the company's own submitted sales invoices (last 3 months unless asked otherwise; optionally one item, item group or customer). Nothing on the site is changed. The answer gives the change in revenue, cost of goods and margin, the price change that would keep the margin, the largest items affected and a sensitivity table, with the assumptions kept apart from the data.

Cost of goods per invoice line is the line's cost at sale, else the item's stock valuation, else its average purchase rate over the last year. Revenue with no known cost stays in revenue but out of the margin, and the answer says how much that is. It is arithmetic on past sales, not a forecast: quantities stay the same unless a volume change is given.

The answer carries a card with sliders for selling price, cost and quantity; moving them re-runs the same arithmetic in the browser, with no new question to the AI. Needs ERPNext and read access to sales invoices.

## Approvals

Every confirm card is kept as an **AI Proposal** record, so it survives a restart and can be decided from any chat. Open ones are listed under *Waiting for your approval* in the For you panel, each with its before and after values, when it expires, and a warning when the record changed since it was proposed. *Inspect* opens the full card in the chat.

A proposal is used once: approving locks its row and moves it out of Open, so two clicks or two tabs never both run it. Approval always re-checks the record, the person's rights and the site's rules first. Each proposal ends as Done, Failed (with the reason), Rejected or Expired; an hourly job marks the expired ones. Cards wait 15 minutes unless **Approval Cards Expire After (Minutes)** in AI Settings says otherwise (at most 7 days). People see only their own proposals; System Managers can read all of them in the AI Proposal list.

## Proactive alerts

The assistant can speak first. An **AI Watch** looks through the site on a schedule (every 15 minutes, hour or day) and leaves an **AI Insight** for each person it should tell. Nothing calls the AI, so watches cost no credits. Each check runs as the person it is for, so nobody hears about a record they cannot open.

What a watch can look for, on any site:

- **Records**: records of any document type matching the filters, optionally only when a date is more than N days past (`due_date`, `delivery_date`, or `modified` for "not updated in N days").
- **Unusual Daily Count**: yesterday's count of a document type far from a usual day of the same weekday.
- **New Duplicates**: records added in the last day that repeat a value (mobile, email) of an older one.
- **My Overdue Tasks** and **Waiting For My Approval**: each person's own tasks past their date, and records in a workflow state they can act on.
- **Query** (a SELECT that runs as each person), **AI Tool** (any saved tool), or **App Detector** (a custom app's own check, below).

Who is told: chosen users, everyone with a role, and for Records and duplicates also each record's owner or assigned users. "Use a ready-made watch" on the form offers only the watches whose document types and fields exist on the site (overdue invoices, late orders, leads not followed up, overdue tasks, approvals and so on). "Preview for me" shows what it finds without saving; "Run now" runs it.

In the dock:

- the Ask AI button shows how many new alerts there are, and **For you** lists them grouped by watch, most important first, with **Assign to me** or **Add follow-up** (the usual confirm card), **Ask**, **Later** (tomorrow) and dismiss;
- on the first open of the day, a short briefing: overdue tasks, tasks due today, events, approvals and alerts;
- on any record, plain facts appear above the button and in the chat: a date that has passed, money still due, a customer's or supplier's unpaid invoices, open assignments, a workflow step waiting for you, and its open alerts.

An alert stays until the thing is gone (it then clears itself), the person dismisses it (it never comes back for the same thing) or marks it done (it comes back only if the thing clears and returns). Each person gets at most 40 new alerts a day and 25 per watch.

Apps add their own checks, ready-made watches and record hints through `hooks.py`:

```python
chat_assistant_detectors = {"rentals_due": "my_app.alerts.rentals_due"}  # fn(watch, user) -> [{"doctype", "name", "title", "detail", "ask"}]
chat_assistant_watch_presets = ["my_app.alerts.presets"]                  # fn() -> [{"key", "label", "about", "values": {AI Watch fields}}]
chat_assistant_record_hints = ["my_app.alerts.hints"]                     # fn(doc, user) -> [{"text", "level": "Info|Warning|Urgent", "ask"}]
```

A detector runs as the person it is for; return only what they may see.

## Answer tests

`bench --site <site> execute chat_assistant.assistant.evals.run` asks real questions through the AI and compares the figures with the database. It uses AI credits. Apps can add questions through a `chat_assistant_evals` hook returning `[{"question": ..., "expect": [numbers]}]` or `"words": [regex]`.

Long questions run as a background job when a worker is free, otherwise inside the request with a 55 second limit. Anything the agent reads and every question goes to the AI provider set in AI Settings.

## Using it on another project

Needs Frappe 15 or 16 on MariaDB, with the AI API key in AI Settings and `bench worker` running. ERPNext is optional. It reads each site's own doctypes, fields, reports and permissions, so nothing has to be set per project. `bench migrate` creates the doctypes and `bench build --app assistant` builds the dock.

Add `chat_assistant_notes` and `chat_assistant_examples` when a project's doctype names do not explain what they hold, and add the project's SOPs as AI Document records.

## Teaching the assistant about your app

Any app on the bench can add knowledge through its own `hooks.py`:

```python
chat_assistant_notes = ["A booking is a `Site Survey`; its surveyors are rows of `Site Survey Assignee`."]
chat_assistant_examples = ["my_app.chat_assistant.examples"]
chat_assistant_rules = ["my_app.chat_assistant.quick_answer"]
chat_assistant_table_filters = {"Project": ["my_app.chat_assistant.project_filters"]}
```

- `chat_assistant_notes`: plain sentences, or a dotted path to a function returning text, added to the query rules.
- `chat_assistant_examples`: functions returning `[(question, sql), ...]` used as worked examples.
- `chat_assistant_rules`: functions `(text, me) -> str | None`, answered before the AI is asked.
- `chat_assistant_table_filters`: per doctype, functions `(user) -> [filters]` that narrow what that user can see on top of normal permissions, in every tool except `run_report`, which follows the report's own rules.

## Checks

`bench --site <site> execute chat_assistant.assistant.check.run_all`
