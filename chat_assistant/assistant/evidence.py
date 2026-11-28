"""Where an answer's figures came from: one source per data lookup, with the records behind it, how it was worked out,
when it was read and what it leaves out.

It is built from the tools' own results, never from the AI's words, so it cannot be made up. Lookups made only to find
something (which table, which name) are not sources. Every record link is shown only to people who may open it."""

import re

import frappe
from frappe import _
from frappe.utils import cstr, format_datetime, now_datetime

SOURCES = 8
RECORDS = 12
# Steps that only find something, ask, or prepare a change: they are not where an answer's figures come from.
NOT_SOURCES = {"find_tables", "match_name", "ask_user", "propose_action", "remember", "open_view", "navigate", "print_link", "schedule_question", "why_no_access"}
TABLES = re.compile(r"(?:FROM|JOIN)\s+`([^`]+)`", re.I)
SUBMITTED = re.compile(r"docstatus`?\s*=\s*1\b", re.I)
NOT_CANCELLED = re.compile(r"docstatus`?\s*(<\s*2|!=\s*2|<>\s*2|in\s*\(\s*0\s*,\s*1\s*\))", re.I)
LABELS = {"run_sql": "Records read", "run_report": "Report", "get_record": "Record", "list_records": "List of records", "aggregate": "Added up",
	"calculate": "Worked out", "compare_periods": "Compared periods", "search_text": "Text search", "search_docs": "Company documents",
	"record_history": "Change history", "linked_records": "Linked records", "my_day": "Your day", "find_duplicates": "Duplicates",
	"missing_data": "Empty fields", "stock_level": "Stock ledger", "party_summary": "Account of the party", "account_balance": "Ledger balance",
	"person_activity": "Activity", "workflow_status": "Approval state", "compare_lines": "Line by line comparison",
	"simulate": "What-if baseline"}


def reset():
	frappe.local.chat_assistant_sources = []
	frappe.local.chat_assistant_source_keys = set()


def _records(doctype, names):
	names = [cstr(name) for name in dict.fromkeys(names) if name]
	return {"doctype": doctype, "names": names[:RECORDS], "more": max(0, len(names) - RECORDS)} if doctype and names else None


def _submittable(doctype):
	try:
		return bool(frappe.get_meta(doctype).is_submittable)
	except Exception:
		return False


def _sql_notes(query, tables):
	"""What the query left out of submittable documents, read from the query itself."""
	submittable = [table for table in tables if _submittable(table)]
	if not submittable:
		return []
	if SUBMITTED.search(query):
		return [_("Submitted records only; drafts and cancelled ones are not counted.")]
	if NOT_CANCELLED.search(query):
		return [_("Drafts are included; cancelled records are left out.")]
	return [_("Drafts and cancelled records are included.")]


def _hidden(doctype):
	from chat_assistant.assistant import guard
	return [_("Some fields of {0} are hidden from the AI by AI Settings.").format(_(doctype))] if doctype and guard.masked(doctype) else []


def _period(result):
	start, end = result.get("from"), result.get("to")
	return f" · {start} – {end}" if start and end else ""


def source(name, args, result):
	"""The source one tool call adds, or None when it is not where figures come from."""
	if name in NOT_SOURCES or not isinstance(result, dict) or result.get("error"):
		return None
	label = _(LABELS.get(name) or name.replace("_", " ").capitalize())
	method, notes, records, count = "", [], None, None
	if name == "run_sql":
		query = cstr(args.get("sql"))
		tables = list(dict.fromkeys(TABLES.findall(query)))
		count = result.get("row_count")
		method = _("Query on {0}").format(", ".join(_(table) for table in tables) or _("the site's records"))
		rows = result.get("rows") or []
		if len(tables) == 1 and rows and "name" in rows[0]:
			records = _records(tables[0], [row.get("name") for row in rows])
		notes += _sql_notes(query, tables)
		if result.get("more_exist"):
			notes.append(_("Only the first {0} rows were read.").format(count))
		for table in tables:
			notes += _hidden(table)
	elif name == "run_report":
		filters = ", ".join(f"{key}: {value}" for key, value in (result.get("report_filters") or {}).items())
		method = _("Report {0}").format(_(result.get("report") or "")) + (f" ({filters})" if filters else "")
		count = result.get("row_count")
	elif name == "get_record":
		method = _("{0} {1}").format(_(result.get("doctype") or ""), result.get("name"))
		records = _records(result.get("doctype"), [result.get("name")])
		notes += _hidden(result.get("doctype"))
	elif name == "list_records":
		doctype = result.get("doctype")
		rows = result.get("rows") or []
		method = _("Newest {0} records").format(_(doctype or ""))
		records, count = _records(doctype, [row.get("name") for row in rows]), len(rows)
		if result.get("more"):
			notes.append(_("More records match than were read."))
		notes += _hidden(doctype)
	elif name in ("aggregate", "compare_periods"):
		doctype = result.get("doctype") or args.get("doctype")
		measure = cstr(result.get("measure") or args.get("measure") or "count")
		field = result.get("field") or args.get("field")
		method = (_("{0} of {1}").format(_(measure.capitalize()), _(doctype or "")) + (f" ({field})" if field and measure != "count" else "")
			+ _period(result if name == "aggregate" else (result.get("current") or {})))
		if name == "compare_periods":
			method += " " + _("against the same days before")
		if _submittable(doctype) and "docstatus" not in (args.get("filters") or {}):
			notes.append(_("Drafts are included; cancelled records are left out."))
		notes += _hidden(doctype)
	elif name == "simulate":
		method = _("Submitted sales invoices of {0}, {1} – {2}").format(result.get("company"), result.get("from"), result.get("to"))
		notes += [line for line in result.get("data_notes") or [] if not line.startswith(_("Baseline:"))]
		notes.append(_("A model on past sales, not a forecast."))
		notes += _hidden("Sales Invoice Item")
	elif name == "calculate":
		method = f"{cstr(args.get('expression'))} = {cstr(result.get('value'))}"
	elif name in ("search_text", "search_docs"):
		matches = result.get("matches") or []
		if name == "search_docs":
			records = _records("AI Document", [row.get("document") for row in matches])
			for row in matches:
				if row.get("status") and row["status"] != "Official":
					notes.append(_("{0} is an informal note, not official policy.").format(row.get("document")))
				if row.get("review_was_due"):
					notes.append(_("{0} was due for review on {1}; it may be out of date.").format(row.get("document"), row["review_was_due"]))
		else:
			pairs = [(row.get("doctype"), row.get("name")) for row in matches if row.get("doctype") and row.get("name")]
			if pairs:
				records = _records(pairs[0][0], [name for doctype, name in pairs if doctype == pairs[0][0]])
		method = _("Searched for: {0}").format(cstr(args.get("text"))[:80]) if args.get("text") else label
		count = len(matches)
	else:
		doctype, record = result.get("doctype") or args.get("doctype"), result.get("name") or args.get("name")
		if name == "party_summary":
			doctype, record = result.get("party_type"), result.get("party")
		method = (f"{_(doctype)} {record}" if doctype and record else label)
		if doctype and record and isinstance(record, str) and frappe.db.exists("DocType", doctype):
			records = _records(doctype, [record])
	return {"tool": name, "label": label, "method": cstr(method)[:240], "records": records, "count": count,
		"notes": list(dict.fromkeys(notes))[:4], "at": format_datetime(now_datetime(), "d MMM, HH:mm")}


def note(name, args, result):
	try:
		found = source(name, args or {}, result)
	except Exception:
		frappe.local.message_log = []
		return
	if not found:
		return
	sources = getattr(frappe.local, "chat_assistant_sources", None)
	if sources is None:
		sources = frappe.local.chat_assistant_sources = []
	keys = getattr(frappe.local, "chat_assistant_source_keys", None)
	if keys is None:
		keys = frappe.local.chat_assistant_source_keys = set()
	# The same lookup asked twice (same tool, same arguments) is one source.
	key = name + frappe.as_json(args or {}, indent=None)
	if key in keys:
		return
	keys.add(key)
	if len(sources) < SOURCES:
		sources.append(found)


def collect():
	return list(getattr(frappe.local, "chat_assistant_sources", None) or [])


def visible(sources, user=None):
	"""The sources as this person may see them: record links they cannot open are dropped, so a shared chat leaks nothing."""
	user = user or frappe.session.user
	out = []
	for row in sources or []:
		if not isinstance(row, dict):
			continue
		row = dict(row)
		records = row.get("records") if isinstance(row.get("records"), dict) else None
		if records:
			doctype = records.get("doctype")
			names = [name for name in records.get("names") or [] if doctype and frappe.db.exists("DocType", doctype) and frappe.db.exists(doctype, name)
				and frappe.has_permission(doctype, "read", doc=name, user=user)]
			row["records"] = {**records, "names": names} if names else None
		out.append(row)
	return out
