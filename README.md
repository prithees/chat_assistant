# NOVA

A chat assistant for Frappe / ERPNext sites. It answers from the site's own data: every doctype that holds records, every field the user may read, with the user's permissions applied. It needs no other custom app.

## Setup

1. `bench get-app` / copy this folder into `apps/`, then `bench --site <site> install-app nova`.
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
- `search_docs`: the company's own documents, kept in **AI Document**. Attach a file (PDF with real text, Word, Excel, text) or paste the text. Everyone can read them by default; change that in Role Permission Manager.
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
- `remember`: saves a note for the user when they ask NOVA to remember something, and switches it off when they ask it to forget.
- `schedule_question`: sets up a scheduled question from the chat, on a confirm card.

Each question is offered only the tools it is likely to need (`assistant/choose.py`); the core lookup tools are always offered.

## Your own tools

System Managers can add tools in **AI Tool** without code. Each tool has:

- **Tool Name**: small letters and underscores, for example `unpaid_invoices_of_customer`.
- **Use For**: the questions it answers. The AI reads this to decide when to use it.
- **Source**:
  - **Query**: one SELECT in the same form the AI writes, with plain table names in backticks and `%(name)s` for each parameter. It runs as the asking user, so it only sees their records. Use `%(name)s IS NULL OR ...` for an optional parameter.
  - **Report**: a report of the site; parameter names must be the report's filter names.
  - **Server Script**: an API server script. Parameters arrive in `frappe.form_dict`; set `frappe.response["message"]` to the answer (a list of rows becomes a table). Needs server scripts switched on for the bench. The script runs with full server rights, so it must check permissions itself.
- **Parameters**: name, type (Text, Number, Date, Yes or No), required, and what it means.
- **Roles**: who may use it; empty means everyone.

Use **Try** on the form to run it before switching it on. The AI uses a company tool before its own lookups when the question matches it.

## Validations from a rule

In **AI Validation**, pick a document type and write the rule in words, for example "A lead's mobile number must be exactly 10 digits".

- **Write Check** writes a one-line condition that is true when a document breaks the rule, plus the message to show. Simple rules (a field is required, must be N digits, cannot be in the past, must be more than zero) are written at once without the AI; anything else asks the AI and gives up after 30 seconds. Saving a simple rule with an empty check writes it at once.
- **Test** runs the condition on the last 200 records and shows how many would have been blocked.
- Once **Enabled**, every save (or submit, with **Check On: Submit**) of that document type is checked, from the desk, the API, imports and mobile apps alike.

A condition can use `doc` (the document, with its table rows), `old` (the last saved version, empty for a new document), `user`, `roles`, date helpers, `digits`, `matches`, and `exists`, `value` and `count` to look at other records. It sees a read-only copy and cannot change data. If a condition errors on a document, saving goes ahead and the error is written to Error Log. Read the condition before enabling it: the AI may cover only part of what the rule meant.

## Memory

After every answer drawn from the data, NOVA saves the question and the lookups that produced it in **AI Memory** (the current user's id is stored as `{user}`). For a new question that reads alike, the remembered lookups are shown to the AI as the approach to reuse, with dates and names worked out again for the new question. A user is only reminded of lookups on data they may read.

- Thumbs up marks a memory **Approved**: it is preferred and never overwritten.
- Thumbs down marks it **Rejected**: it is never used, and that question is not learned again.
- System Managers can review, edit or reject memories in the AI Memory list.

## Notes

**AI Note** holds short facts and rules NOVA follows: terms ("GI means the Great Indian warehouse"), defaults, how the business works.

- **Applies To**: User (that person only), Role or Everyone. Anyone can keep notes for themselves; notes for a role or everyone need full write permission on AI Note (System Manager by default).
- **Topics**: optional comma list; the note is only used when the question mentions one of them.
- Notes guide how a question is read; figures still come only from the data.

## Scheduled questions

**AI Schedule** asks a question daily, weekly or monthly at a set time, as the user who made it, and sends the answer as a notification (and email, if the user's notification settings allow it). A scheduled run cannot save notes, propose changes or ask anything back. Each user can have 10 active schedules. The chat also sets one up from "send me … every Monday at 9".

## Answer tests

`bench --site <site> execute nova.assistant.evals.run` asks real questions through the AI and compares the figures with the database. It uses AI credits. Apps can add questions through a `nova_evals` hook returning `[{"question": ..., "expect": [numbers]}]` or `"words": [regex]`.

Long questions run as a background job when a worker is free, otherwise inside the request with a 55 second limit. Anything the agent reads and every question goes to the AI provider set in AI Settings.

## Using it on another project

Needs Frappe 15 or 16 on MariaDB, with the AI API key in AI Settings and `bench worker` running. ERPNext is optional. It reads each site's own doctypes, fields, reports and permissions, so nothing has to be set per project. `bench migrate` creates the doctypes and `bench build --app nova` builds the dock.

Add `nova_notes` and `nova_examples` when a project's doctype names do not explain what they hold, and add the project's SOPs as AI Document records.

## Teaching NOVA about your app

Any app on the bench can add knowledge through its own `hooks.py`:

```python
nova_notes = ["A booking is a `Site Survey`; its surveyors are rows of `Site Survey Assignee`."]
nova_examples = ["my_app.nova.examples"]
nova_rules = ["my_app.nova.quick_answer"]
nova_table_filters = {"Project": ["my_app.nova.project_filters"]}
```

- `nova_notes`: plain sentences, or a dotted path to a function returning text, added to the query rules.
- `nova_examples`: functions returning `[(question, sql), ...]` used as worked examples.
- `nova_rules`: functions `(text, me) -> str | None`, answered before the AI is asked.
- `nova_table_filters`: per doctype, functions `(user) -> [filters]` that narrow what that user can see on top of normal permissions, in every tool except `run_report`, which follows the report's own rules.

## Checks

`bench --site <site> execute nova.assistant.check.run_all`
