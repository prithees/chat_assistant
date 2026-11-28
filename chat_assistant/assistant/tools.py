import re

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, nowdate

from chat_assistant.assistant import actions, catalog, compare, erp, extensions, figures, guard, knowledge, notes, people, quality, records, reports, schedules, sql, whatif

LIMIT = 20
FIT = 24000
FOUND_TABLES = 8
TABLE_ROWS = 100
TABLE_PREVIEW = 15
CHART_ROWS = 20
SMALL_RESULT = 10
KEEPS_TABLE = {"calculate", "open_view", "print_link", "ask_user", "remember", "schedule_question"}
STEPS = {"find_tables": "Finding the right data", "run_sql": "Reading records", "run_report": "Running the report", "get_record": "Reading the record", "list_records": "Reading records",
	"aggregate": "Adding up the figures", "search_text": "Searching notes and comments", "search_docs": "Searching company documents", "propose_action": "Preparing the change", "ask_user": "Checking with you",
	"calculate": "Working out the figures", "compare_periods": "Comparing periods", "record_history": "Reading the change history", "linked_records": "Finding linked records",
	"my_day": "Gathering your day", "why_no_access": "Checking permissions", "find_duplicates": "Looking for duplicates", "missing_data": "Looking for empty fields", "open_view": "Preparing a link", "print_link": "Preparing the PDF", "match_name": "Looking for similar names", "stock_level": "Reading the stock ledger", "compare_lines": "Comparing line by line", "party_summary": "Reading the account",
	"person_activity": "Gathering their activity", "navigate": "Finding the page", "remember": "Saving your note", "workflow_status": "Checking the approval flow",
	"account_balance": "Reading the account balance", "schedule_question": "Preparing the schedule", "simulate": "Working out the scenario"}
UNATTENDED = {"remember", "propose_action", "schedule_question", "ask_user"}
PERIOD = {"type": "string", "enum": ["today", "yesterday", "tomorrow", "week", "month", "last_30_days"]}
COUNT_WORDS = ("count|how|many|number|of|no|total|the|a|an|are|is|there|do|we|have|in|all|records?|created|added|made|new|today|yesterday|tomorrow|"
	"this|last|week|month|30|days|so|far|please|pls|me|tell|show|give|what|whats|the")
PERIOD_TEXT = {"today": "today", "yesterday": "yesterday", "tomorrow": "tomorrow", "week": "this week", "month": "this month", "last_30_days": "in the last 30 days"}
ID = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:[-/][A-Za-z0-9]+)*[-/]\d+\b")
CONTACTS = (
	("Employee", "employee_name", "cell_number", "employee", {"status": "Active"}),
	("Customer", "customer_name", "mobile_no", "customer", {}),
	("Supplier", "supplier_name", "mobile_no", "supplier", {}),
	("Lead", "lead_name", "mobile_no", "lead", {}),
	("Contact", "full_name", "mobile_no", "contact", {}),
	("Driver", "full_name", "cell_number", "driver", {"status": "Active"}),
)


def _like(text):
	text = str(text or "").strip()[:100]
	return f"%{text}%" if text else None


def _known(doctype):
	return doctype in catalog.parents()


def _allowed(doctype):
	if not doctype or not _known(doctype):
		return _("{0} is not a document type on this site.").format(doctype)
	if not frappe.has_permission(doctype, "read"):
		return _("{0} records are not visible to you.").format(doctype)
	return None


def _all_fields(doctype):
	return list(dict.fromkeys(catalog.key_fields(doctype) + [df.fieldname for df in catalog.fields(doctype)]))


def _scope(doctype, filters=None):
	rows = []
	for key, value in (filters or {}).items():
		if isinstance(value, (list, tuple)) and len(value) == 2:
			rows.append([doctype, key, value[0], value[1]])
		else:
			rows.append([doctype, key, "=", value])
	return rows + extensions.table_filters(doctype, frappe.session.user)


def _within_scope(doctype, name):
	extra = extensions.table_filters(doctype, frappe.session.user)
	return not extra or bool(frappe.get_list(doctype, filters=_scope(doctype, {"name": name}), pluck="name", limit_page_length=1))


def _dates(args):
	frm, to = guard.date(args.get("from_date"), _("From date")), guard.date(args.get("to_date"), _("To date"))
	period = str(args.get("period") or "").lower()
	today = getdate(nowdate())
	if period == "today":
		frm = to = str(today)
	elif period == "yesterday":
		frm = to = str(add_days(today, -1))
	elif period == "tomorrow":
		frm = to = str(add_days(today, 1))
	elif period == "week":
		frm, to = str(add_days(today, -today.weekday())), str(add_days(today, 6 - today.weekday()))
	elif period == "month":
		frm, to = str(today.replace(day=1)), str(today)
	elif period == "last_30_days":
		frm, to = str(add_days(today, -29)), str(today)
	return frm, to


def _between(filters, field, frm, to):
	if frm and to:
		filters[field] = ("between", [frm, to])
	elif frm:
		filters[field] = (">=", frm)
	elif to:
		filters[field] = ("<=", to)


def _filters(doctype, values):
	usable = set(guard.permitted(doctype, _all_fields(doctype))) | {"docstatus", "name", "owner", "creation", "modified"}
	return {key: guard.filter_value(value) for key, value in (values or {}).items() if key in usable}


def tool_get(args):
	doctype = args.get("doctype")
	problem = _allowed(doctype)
	if problem:
		return {"error": problem}
	name = str(args.get("name") or "").strip()
	if not name:
		return {"error": _("Give the record id.")}
	if not frappe.db.exists(doctype, name):
		field = catalog.title_field(doctype)
		rows = frappe.get_list(doctype, filters=_scope(doctype, {field: ("like", _like(name))}), fields=["name"], page_length=5) if field else []
		if field and not rows and len(name) > 4:
			rows = frappe.get_list(doctype, filters=_scope(doctype, {field: ("like", _like(name[:4]))}), fields=["name"], page_length=5)
		if len(rows) != 1:
			return {"error": _("No {0} called {1}.").format(doctype, name), "matches": [row.name for row in rows]}
		name = rows[0].name
	if not frappe.has_permission(doctype, "read", doc=name) or not _within_scope(doctype, name):
		return {"error": _("{0} {1} is not visible to you.").format(doctype, name)}
	doc = frappe.get_doc(doctype, name)
	usable = catalog.key_fields(doctype)
	every = _all_fields(doctype)
	asked = args.get("fields") or []
	tables = {df.fieldname for df in doc.meta.get_table_fields()}
	wanted = guard.permitted(doctype, [field for field in (asked or usable) if field in every] or usable)
	record = {"doctype": doctype, "name": name, "created_by": doc.owner, "created_on": doc.creation, "last_changed": doc.modified, **{field: doc.get(field) for field in wanted}}
	children = _child_tables(doc, [field for field in asked if field in tables] or None)
	if children:
		record["child_tables"] = children
	return record


CHILD_ROWS = 10
CHILD_FIELDS = 6


def _child_tables(doc, only=None):
	"""The record's own table rows (items, prices, taxes...), with each table's main columns, limited to what the user may see."""
	out = {}
	levels = doc.meta.get_permlevel_access("read")
	for df in doc.meta.get_table_fields():
		if (only and df.fieldname not in only) or (df.permlevel or 0) not in levels:
			continue
		rows = doc.get(df.fieldname) or []
		if not rows:
			continue
		seen = guard.allowed_fields(df.options, parenttype=doc.doctype)
		fields = [field for field in catalog.key_fields(df.options) if field in seen][:CHILD_FIELDS]
		if not fields:
			continue
		table = {"label": df.label or df.fieldname, "table": df.options,
			"rows": [{field: row.get(field) for field in fields if row.get(field) not in (None, "")} for row in rows[:CHILD_ROWS]]}
		if len(rows) > CHILD_ROWS:
			table["more_rows"] = len(rows) - CHILD_ROWS
		out[df.fieldname] = table
	return out


def tool_list(args):
	doctype = args.get("doctype")
	problem = _allowed(doctype)
	if problem:
		return {"error": problem}
	every = guard.permitted(doctype, _all_fields(doctype))
	fields = ["name"] + [field for field in (args.get("fields") or catalog.key_fields(doctype)[:6]) if field in every]
	filters = _filters(doctype, args.get("filters"))
	frm, to = _dates(args)
	_between(filters, args.get("date_field") or catalog.date_field(doctype), frm, to)
	text = args.get("text")
	title = catalog.title_field(doctype)
	or_filters = {"name": ("like", _like(text)), **({title: ("like", _like(text))} if title else {})} if text else None
	order = args.get("order_by") if args.get("order_by") in every else "modified"
	limit = max(1, min(cint(args.get("limit")) or LIMIT, 50))
	rows = frappe.get_list(doctype, fields=list(dict.fromkeys(fields)), filters=_scope(doctype, filters), or_filters=or_filters, order_by=f"{order} desc", page_length=limit + 1)
	return {"doctype": doctype, "rows": rows[:limit], "more": len(rows) > limit}


def tool_aggregate(args):
	doctype = args.get("doctype")
	problem = _allowed(doctype)
	if problem:
		return {"error": problem}
	measure = (args.get("measure") or "count").lower()
	field = args.get("field")
	group = args.get("group_by")
	usable = guard.permitted(doctype, _all_fields(doctype))
	if measure != "count" and field not in usable:
		return {"error": _("Pick a field of {0} to {1}: {2}.").format(doctype, measure, ", ".join(usable))}
	if group and group not in usable:
		return {"error": _("Group by one of: {0}.").format(", ".join(usable))}
	filters = _filters(doctype, args.get("filters"))
	if frappe.get_meta(doctype).is_submittable and "docstatus" not in filters:
		filters["docstatus"] = ("<", 2)
	frm, to = _dates(args)
	_between(filters, args.get("date_field") or catalog.date_field(doctype), frm, to)
	if measure not in ("count", "sum", "avg", "max", "min"):
		return {"error": _("Measure must be count, sum, avg, max or min.")}
	agg = _aggregate(measure, "name" if measure == "count" else field)
	rows = frappe.get_list(doctype, filters=_scope(doctype, filters), fields=[agg] + ([group] if group else []), group_by=group or None, order_by="value desc" if group else None, page_length=51)
	if group:
		return {"doctype": doctype, "measure": measure, "field": field, "group_by": group, "from": frm, "to": to, "more_groups": len(rows) > 50,
			"rows": [{group: row.get(group) or _("(blank)"), "value": cint(row.value) if measure == "count" else flt(row.value)} for row in rows[:50]]}
	value = rows[0].value if rows else 0
	return {"doctype": doctype, "measure": measure, "field": field, "from": frm, "to": to, "value": cint(value) if measure == "count" else flt(value)}


def _aggregate(measure, field):
	if cint(frappe.__version__.split(".")[0]) >= 16:
		return {measure.upper(): field, "as": "value"}
	return f"{measure}(`{field}`) as value"


def _score(words, name, labels):
	low = name.lower()
	score = 0
	if low in " ".join(words) or low.replace(" ", "") in words:
		score += 20
	for word in words:
		stem = word[:-1] if word.endswith("s") and len(word) > 3 else word
		if re.search(rf"\b{re.escape(stem)}", low):
			score += 6
		elif stem in labels:
			score += 1
	return score


def tool_find(args):
	user = frappe.session.user
	readable = set(sql.tables(user))
	exact = [name for name in (args.get("tables") or []) if name in readable]
	if args.get("tables") and not exact and not args.get("words"):
		return {"error": _("None of these tables exist or are visible to this user: {0}.").format(", ".join(args["tables"]))}
	if exact:
		closure = [name for name in sql._closure(exact) if name in readable]
		return {"tables": [sql.describe(name, user) for name in closure[:6]]}
	words = knowledge.words_of(args.get("words"))
	if not words:
		return {"error": _("Give words to search for, or exact table names in tables.")}
	own = set(catalog.own())
	index = catalog.index()
	scored = []
	for name in readable:
		score = _score(words, name, index.get(name) or "")
		if score:
			scored.append((score + (1 if name in own else 0), name))
	scored.sort(key=lambda row: (-row[0], len(row[1])))
	found = []
	hidden = sorted((name for name in index if name not in readable and _score(words, name, "") >= 6), key=len)[:3]
	for _value, name in scored[:FOUND_TABLES]:
		row = {"table": name, "about": sql.about(name), "main_columns": [column for column in catalog.key_fields(name) if column in sql._columns(name, user)]}
		if frappe.get_meta(name).is_submittable:
			row["submittable"] = True
		known = catalog.values(name)
		if known:
			row["records"] = known
		found.append(row)
	result = {"tables": found, "reports": reports.find(words), "next": "Call find_tables with tables=[...] to get every column of the ones you will use."}
	if hidden:
		result["no_access"] = hidden
	return result


def _present(rows, query, show, doctype=None, labels=None):
	if show == "text":
		return {}
	frappe.local.chat_assistant_table = None
	frappe.local.chat_assistant_result_query = query if query.get("type") in ("sql", "report") else None
	if not rows:
		return {}
	columns = labels or list(rows[0].keys())
	numeric = [column for column in columns if all(isinstance(row.get(column), (int, float)) and not isinstance(row.get(column), bool) for row in rows[:CHART_ROWS] if row.get(column) is not None)
		and any(row.get(column) is not None for row in rows[:CHART_ROWS])]
	words = [column for column in columns if column not in numeric]
	chart = show == "chart" and numeric and words and 2 <= len(rows) <= CHART_ROWS
	if not chart and show != "table" and len(rows) <= SMALL_RESULT:
		return {}
	frappe.local.chat_assistant_table = {"columns": columns, "rows": rows[:TABLE_ROWS], "total": len(rows), "doctype": doctype, "export": bool(frappe.local.chat_assistant_result_query), "chart": {"label": words[0], "value": numeric[0]} if chart else None}
	frappe.local.chat_assistant_table["auto"] = show not in ("table", "chart")
	if chart:
		return {"shown_as_chart": True}
	totals = {column: round(sum(flt(row.get(column)) for row in rows), 2) for column in numeric}
	return {"shown_as_table": True, "totals_of_all_rows": totals, "note": "All rows are on screen already, so only a sample is here. Do not list them. Use totals_of_all_rows for totals where adding up makes sense; never add quantities kept in different units."}


PEOPLE = {"Customer", "Lead", "Supplier", "Contact", "Employee", "User", "Sales Person"}


def _name_columns(table, user):
	if sql.specs().get(table, {}).get("parent"):
		return []
	meta = frappe.get_meta(table)
	readable = set(sql._columns(table, user))
	out = []
	for df in meta.fields:
		if df.fieldname not in readable or df.fieldtype not in ("Data", "Link", "Read Only", "Dynamic Link"):
			continue
		if df.fieldname.endswith("_name") or (df.fieldtype == "Link" and df.options in PEOPLE):
			out.append(df.fieldname)
	return out


STOCK_TABLES = re.compile(r"`(Bin|Stock Ledger Entry)`", re.I)


def tool_sql(args):
	user = frappe.session.user
	query = args.get("sql")
	offered = getattr(frappe.local, "chat_assistant_offered", None) or []
	if "stock_level" in offered and STOCK_TABLES.search(query or "") and "stock_level" not in (getattr(frappe.local, "chat_assistant_tools", None) or []) and not getattr(frappe.local, "chat_assistant_stock_nudged", False):
		frappe.local.chat_assistant_stock_nudged = True
		return {"error": "Stock on hand comes from stock_level: call it with the item, a warehouse only if the user named one, and unit when the user asked in kg, meter or another unit. Query stock tables yourself only for something stock_level cannot give, such as movements or items with no stock."}
	try:
		rows, used = sql.run(query, user)
	except sql.Refused as error:
		return {"error": str(error)}
	frappe.local.chat_assistant_queries = (getattr(frappe.local, "chat_assistant_queries", None) or []) + [query]
	frappe.local.chat_assistant_last_rows = len(rows)
	cut = bool(getattr(frappe.local, "chat_assistant_sql_truncated", False))
	single = used[0] if len(used) == 1 and not sql.specs()[used[0]].get("parent") and rows and "name" in rows[0] else None
	result = {"row_count": len(rows), "more_exist": cut, "rows": rows[:sql.SHOWN_ROWS]}
	if not rows or all(value in (None, 0, 0.0, "") for row in rows[:1] for value in row.values()):
		holders = [f"`{table}`.{column}" for table in used for column in _name_columns(table, user)]
		result["hint"] = ((f"Names may be stored in any of these columns, so search each of them: {', '.join(holders[:12])}. " if holders else "") + "This found nothing. Check names against the Records lists and real stored values, match each word separately with LIKE, and try again. "
			"If a name still finds nothing, call match_name to find near spellings before saying nothing matched.")
	result.update(_present(rows, {"type": "sql", "sql": query}, args.get("show"), single))
	if result.get("shown_as_table"):
		result["rows"] = result["rows"][:TABLE_PREVIEW]
	return result


def tool_report(args):
	result = reports.run(args)
	rows = result.pop("_all", None)
	if rows is not None:
		frappe.local.chat_assistant_queries = (getattr(frappe.local, "chat_assistant_queries", None) or []) + [f"Report {result['report']} with {frappe.as_json(result['report_filters'], indent=None)}"]
		result.update(_present(rows, {"type": "report", "report": result["report"], "filters": result["report_filters"]}, args.get("show")))
		if result.get("report_total"):
			result.pop("totals_of_all_rows", None)
			result["note"] = "All rows are on screen already, so only a sample is here. Do not list them. Use report_total for totals."
		if result.get("shown_as_table"):
			result["rows"] = result["rows"][:TABLE_PREVIEW]
	return result


def tool_ask(args):
	from chat_assistant.assistant.agent import Asked
	frappe.local.chat_assistant_options = [str(option)[:80] for option in (args.get("options") or [])][:6]
	raise Asked(str(args.get("question") or _("Could you say a bit more?")))


SHOW = {"type": "string", "enum": ["auto", "text", "table", "chart"], "description": "Only the last lookup is shown. chart: up to 20 groups or periods; table: a list the user asked for; text: a lookup only you need."}
TOOLS = [
	{"name": "find_tables", "description": "Find which tables and reports hold something. Give words, or give exact table names in tables to get all their columns before writing a query.",
		"input_schema": {"type": "object", "properties": {"words": {"type": "string"}, "tables": {"type": "array", "items": {"type": "string"}}}}},
	{"name": "run_sql", "description": "Run one read-only MariaDB SELECT on the tables, limited to what this user may see. Use backticks and the plain table names, for example `Sales Order`.",
		"input_schema": {"type": "object", "properties": {"sql": {"type": "string"}, "show": SHOW}, "required": ["sql"]}},
	{"name": "run_report", "description": "Run a report of this site by its exact name. If it needs filters, the reply lists them.",
		"input_schema": {"type": "object", "properties": {"report": {"type": "string"}, "report_filters": {"type": "object"}, "show": SHOW}, "required": ["report"]}},
	{"name": "get_record", "description": "Read one record by id or name, for any document type on the site (give the exact doctype name). Gives its main fields and the rows of its tables (items, prices, taxes...); name any other field or table of that doctype in fields to read only those.",
		"input_schema": {"type": "object", "properties": {"doctype": {"type": "string"}, "name": {"type": "string"}, "fields": {"type": "array", "items": {"type": "string"}}}, "required": ["doctype", "name"]}},
	{"name": "list_records", "description": "List records of a doctype, newest first, with optional field filters ({field: value} or {field: [operator, value]}), a search text on the id and title, a period and the fields to show.",
		"input_schema": {"type": "object", "properties": {"doctype": {"type": "string"}, "filters": {"type": "object"}, "text": {"type": "string"}, "fields": {"type": "array", "items": {"type": "string"}},
			"period": PERIOD, "from_date": {"type": "string"}, "to_date": {"type": "string"}, "date_field": {"type": "string"}, "order_by": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["doctype"]}},
	{"name": "aggregate", "description": "Count, sum, average, max or min over a doctype, optionally grouped by a field and limited to a period. Use for how many, total, average, per month, per person.",
		"input_schema": {"type": "object", "properties": {"doctype": {"type": "string"}, "measure": {"type": "string", "enum": ["count", "sum", "avg", "max", "min"]},
			"field": {"type": "string"}, "group_by": {"type": "string"}, "filters": {"type": "object"}, "period": PERIOD, "from_date": {"type": "string"}, "to_date": {"type": "string"},
			"date_field": {"type": "string"}}, "required": ["doctype"]}},
	{"name": "search_text", "description": "Search what people wrote: comments, emails, long notes and file names. Give doctype and name to read one record's comments, notes and the text inside its attached files.",
		"input_schema": {"type": "object", "properties": {"text": {"type": "string"}, "doctype": {"type": "string"}, "name": {"type": "string"}, "doctypes": {"type": "array", "items": {"type": "string"}}}}},
	{"name": "search_docs", "description": "Search the company's own documents such as SOPs, policies and guides.",
		"input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
	{"name": "ask_user", "description": "Ask the user one short question and stop. Give options when the choices are known.",
		"input_schema": {"type": "object", "properties": {"question": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}}}, "required": ["question"]}},
	{"name": "propose_action", "description": "Prepare a change for the user to confirm: action create (doctype, values), update (doctype, name, values), comment (doctype, name, comment), workflow (doctype, name, workflow_action such as Approve) "
		"assign (doctype, name, assign_to user or full name, optional comment and date) or add_field (doctype, label, fieldtype, options for Link or Select, insert_after) to add a new field to a form, or add_validation (doctype, rule in the user's plain words) to block saving that doctype when the rule is broken. Nothing is saved until the user confirms.",
		"input_schema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["create", "update", "comment", "workflow", "assign", "add_field", "add_validation"]}, "doctype": {"type": "string"}, "name": {"type": "string"}, "values": {"type": "object"}, "rule": {"type": "string"},
			"comment": {"type": "string"}, "workflow_action": {"type": "string"}, "assign_to": {"type": "string"}, "date": {"type": "string"}, "new_anyway": {"type": "boolean"}, "label": {"type": "string"},
			"fieldtype": {"type": "string", "enum": ["Data", "Small Text", "Text", "Int", "Float", "Currency", "Percent", "Date", "Datetime", "Time", "Check", "Select", "Link", "Phone", "Attach", "Attach Image"]}, "options": {"type": "string"}, "insert_after": {"type": "string"}}, "required": ["action", "doctype"]}},
]
RECORD = {"type": "object", "properties": {"doctype": {"type": "string"}, "name": {"type": "string"}}, "required": ["doctype", "name"]}
TOOLS += [
	{"name": "calculate", "description": "Work out a figure from numbers you already have: + - * / % **, brackets, round, abs, min, max, sum. Use it for every difference, percentage, average or share.",
		"input_schema": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]}},
	{"name": "compare_periods", "description": "Count, sum or average over a doctype for this period against the previous one (period day, week, month, quarter or year), or for two date ranges. Gives the change and %, optionally per group.",
		"input_schema": {"type": "object", "properties": {"doctype": {"type": "string"}, "measure": {"type": "string", "enum": ["count", "sum", "avg"]}, "field": {"type": "string"}, "date_field": {"type": "string"},
			"group_by": {"type": "string"}, "filters": {"type": "object"}, "period": {"type": "string", "enum": ["day", "week", "month", "quarter", "year"]},
			"from_date": {"type": "string"}, "to_date": {"type": "string"}, "compare_from": {"type": "string"}, "compare_to": {"type": "string"}}, "required": ["doctype"]}},
	{"name": "record_history", "description": "Who changed what on one record and when, newest first. Give field to see only that field.",
		"input_schema": {"type": "object", "properties": {"doctype": {"type": "string"}, "name": {"type": "string"}, "field": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["doctype", "name"]}},
	{"name": "linked_records", "description": "Records connected to one record, such as the orders, invoices, payments or deliveries made from it, and the records it points to.", "input_schema": RECORD},
	{"name": "my_day", "description": "The user's own day: open and overdue tasks, today's events and reminders, unread notifications and documents waiting for their approval.",
		"input_schema": {"type": "object", "properties": {"date": {"type": "string"}}}},
	{"name": "why_no_access", "description": "Why the user cannot see or do something on a doctype or record: their roles, the roles that allow it and any limits on them.",
		"input_schema": {"type": "object", "properties": {"doctype": {"type": "string"}, "name": {"type": "string"}, "action": {"type": "string", "enum": ["read", "write", "create", "submit", "cancel", "delete", "print", "export", "report", "share"]},
			"user": {"type": "string"}}, "required": ["doctype"]}},
	{"name": "find_duplicates", "description": "Records of a doctype that share the same name, phone number or email. Leave fields empty to compare the usual ones.",
		"input_schema": {"type": "object", "properties": {"doctype": {"type": "string"}, "fields": {"type": "array", "items": {"type": "string"}}}, "required": ["doctype"]}},
	{"name": "missing_data", "description": "How many records of a doctype have the given fields empty, with examples.",
		"input_schema": {"type": "object", "properties": {"doctype": {"type": "string"}, "fields": {"type": "array", "items": {"type": "string"}}, "filters": {"type": "object"}}, "required": ["doctype"]}},
	{"name": "open_view", "description": "Show the user a button that opens the desk: kind list (doctype, filters), form (doctype, name), new (doctype, values to prefill) or report (report, report_filters). Put every condition from the question into filters as {field: value}.",
		"input_schema": {"type": "object", "properties": {"kind": {"type": "string", "enum": ["list", "form", "new", "report"]}, "doctype": {"type": "string"}, "name": {"type": "string"}, "filters": {"type": "object"},
			"values": {"type": "object"}, "report": {"type": "string"}, "report_filters": {"type": "object"}, "label": {"type": "string"}}, "required": ["kind"]}},
	{"name": "match_name", "description": "Find records whose name is spelt like the given text, across all named records or the given doctypes. Use when a name matches nothing.",
		"input_schema": {"type": "object", "properties": {"text": {"type": "string"}, "doctypes": {"type": "array", "items": {"type": "string"}}}, "required": ["text"]}},
	{"name": "stock_level", "description": "Stock on hand from the stock ledger as of a date: by item, warehouse, item group or item and warehouse, with quantity per unit and value. Give item and warehouse words to narrow it.",
		"input_schema": {"type": "object", "properties": {"item": {"type": "string"}, "warehouse": {"type": "string", "description": "Only a warehouse the user named."}, "as_of": {"type": "string"}, "company": {"type": "string"},
			"unit": {"type": "string", "description": "The unit the user asked in, such as kg, when it may differ from the stock unit."},
			"group_by": {"type": "string", "enum": ["item_warehouse", "item", "warehouse", "item_group"]}, "show": SHOW}}},
	{"name": "party_summary", "description": "One customer or supplier: ledger balance, unpaid and overdue invoices, open orders, payments and advances.",
		"input_schema": {"type": "object", "properties": {"party": {"type": "string"}, "party_type": {"type": "string", "enum": ["Customer", "Supplier"]}, "company": {"type": "string"}}, "required": ["party"]}},
	{"name": "person_activity", "description": "What one person did in a period: records they created and changed, tasks assigned and closed, records linked to them as an employee, attendance.",
		"input_schema": {"type": "object", "properties": {"person": {"type": "string"}, "period": PERIOD, "from_date": {"type": "string"}, "to_date": {"type": "string"}}, "required": ["person"]}},
	{"name": "navigate", "description": "Open a settings page, list, report, page or workspace by its name, for example Selling Settings or Stock Balance.",
		"input_schema": {"type": "object", "properties": {"text": {"type": "string"}, "label": {"type": "string"}, "exact": {"type": "boolean"}}, "required": ["text"]}},
	{"name": "print_link", "description": "Show the user a button to download a record as PDF.",
		"input_schema": {"type": "object", "properties": {"doctype": {"type": "string"}, "name": {"type": "string"}, "print_format": {"type": "string"}, "label": {"type": "string"}}, "required": ["doctype", "name"]}},
	{"name": "remember", "description": "Save a short note for this user that you follow in later chats (a term, a preference, a default), or switch one off with forget. Only when the user asks you to remember or forget something.",
		"input_schema": {"type": "object", "properties": {"note": {"type": "string"}, "topics": {"type": "string"}, "forget": {"type": "boolean"}}, "required": ["note"]}},
	{"name": "workflow_status", "description": "The approval workflow of one record: its current state, since when, what this user can do now and who else can act on it.", "input_schema": RECORD},
	{"name": "account_balance", "description": "Balance of ledger accounts such as bank, cash, a loan or an expense account as of a date. Give account words.",
		"input_schema": {"type": "object", "properties": {"account": {"type": "string"}, "as_of": {"type": "string"}, "company": {"type": "string"}}, "required": ["account"]}},
	{"name": "schedule_question", "description": "Prepare a question to be asked again on a schedule, with the answer sent to the user as a notification. The user confirms it on a card.",
		"input_schema": {"type": "object", "properties": {"question": {"type": "string"}, "frequency": {"type": "string", "enum": ["Daily", "Weekly", "Monthly"]}, "time": {"type": "string"},
			"weekday": {"type": "string", "enum": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]}, "day_of_month": {"type": "integer"}}, "required": ["question", "frequency"]}},
]
TOOLS.append(compare.SCHEMA)
TOOLS.append(whatif.SCHEMA)
RUN = {"find_tables": tool_find, "run_sql": tool_sql, "run_report": tool_report, "get_record": tool_get, "list_records": tool_list, "aggregate": tool_aggregate,
	"search_text": knowledge.search_text, "search_docs": knowledge.search_docs, "ask_user": tool_ask, "propose_action": actions.propose,
	"calculate": figures.calculate, "compare_periods": figures.compare_periods, "record_history": records.record_history, "linked_records": records.linked_records, "my_day": people.my_day,
	"why_no_access": people.why_no_access, "find_duplicates": quality.find_duplicates, "missing_data": quality.missing_data, "open_view": records.open_view, "print_link": records.print_link, "match_name": records.match_name,
	"stock_level": erp.stock_level, "compare_lines": compare.compare_lines, "party_summary": erp.party_summary, "person_activity": people.person_activity, "navigate": records.navigate,
	"remember": notes.remember, "workflow_status": records.workflow_status, "account_balance": erp.account_balance, "schedule_question": schedules.propose, "simulate": whatif.simulate}


def schema(name):
	from chat_assistant.assistant import custom
	return next((tool["input_schema"] for tool in TOOLS if tool["name"] == name), None) or (custom.schema(name) if name not in RUN else None)


def _fit(result):
	while isinstance(result, dict) and len(result.get("rows") or []) > 1 and len(frappe.as_json(result, indent=None)) > FIT:
		result["rows"] = result["rows"][:max(1, len(result["rows"]) // 2)]
		result["rows_cut_to_fit"] = True
	return result


def _step(name):
	ticket = getattr(frappe.local, "chat_assistant_ticket", None)
	if ticket:
		frappe.cache.set_value("chat_assistant:step:" + ticket, _(STEPS.get(name) or "Running {0}").replace("{0}", name.replace("_", " ")), expires_in_sec=600)


def run(name, args):
	from chat_assistant.assistant.agent import Asked
	frappe.local.chat_assistant_tools = (getattr(frappe.local, "chat_assistant_tools", None) or []) + [name]
	_step(name)
	spec = schema(name)
	if spec is None:
		return {"error": _("There is no tool called {0}.").format(name)}
	from chat_assistant.assistant import profile
	if name in profile.hidden():
		return {"error": _("The {0} profile in use does not allow this step. Answer with the other tools, or say the user can switch profile.").format(profile.active()["name"])}
	if getattr(frappe.local, "chat_assistant_unattended", False) and name in UNATTENDED:
		return {"error": _("This question runs on a schedule and nobody is there to answer or confirm. Answer with what the tools give and say what is unclear.")}
	try:
		args, missing = guard.arguments(spec, args)
		if missing:
			return {"error": _("Missing: {0}.").format(", ".join(missing))}
		guard.check_time()
		before = getattr(frappe.local, "chat_assistant_table", None)
		if name in RUN:
			result = _fit(RUN[name](args))
		else:
			from chat_assistant.assistant import custom
			result = _fit(custom.run(name, args))
		after = getattr(frappe.local, "chat_assistant_table", None)
		if after is before and after and after.get("auto") and name not in KEEPS_TABLE and args.get("show") != "text":
			frappe.local.chat_assistant_table = None
	except Asked:
		raise
	except guard.DeadlineExceeded:
		raise
	except Exception as error:
		frappe.local.message_log = []
		return {"error": str(getattr(error, "message", None) or error)[:600]}
	frappe.local.chat_assistant_evidence = (getattr(frappe.local, "chat_assistant_evidence", None) or []) + [frappe.as_json(result, indent=None)]
	from chat_assistant.assistant import evidence
	evidence.note(name, args, result)
	worked = isinstance(result, dict) and not result.get("error") and not result.get("hint") and result.get("row_count") != 0
	frappe.local.chat_assistant_steps = (getattr(frappe.local, "chat_assistant_steps", None) or []) + [{"tool": name, "args": args, "ok": worked}]
	return result


def _show(value):
	if isinstance(value, (int, float)) and not isinstance(value, bool):
		return frappe.format(value)
	if hasattr(value, "strftime"):
		return frappe.utils.formatdate(value) if not hasattr(value, "hour") else frappe.utils.format_datetime(value)
	return str(value)


def _words(text, noise):
	return re.sub(r"\s+", " ", re.sub(rf"(?i)\b({noise})\b", " ", re.sub(r"[?!.,;:]+", " ", text))).strip() or None


def _period(has):
	if has("last 30 days"):
		return "last_30_days"
	return "today" if has("today") else "yesterday" if has("yesterday") else "tomorrow" if has("tomorrow") else "week" if has("week") else "month" if has("month") else None


def _record_rule(text):
	for token in list(dict.fromkeys(ID.findall(text)))[:2]:
		doctype = catalog.owner_of(token) or catalog.owner_of(token.upper())
		if not doctype:
			continue
		name = token if frappe.db.exists(doctype, token) else token.upper()
		data = tool_get({"doctype": doctype, "name": name})
		if "error" in data:
			return data["error"]
		meta = frappe.get_meta(doctype)
		lines = [f"**{_(doctype)}** [[{doctype}/{name}|{name}]]"]
		for field, value in data.items():
			if field in ("doctype", "name", "created_by", "created_on", "last_changed") or value in (None, "", 0, 0.0) or value is False:
				continue
			lines.append(f"- {_(meta.get_label(field))}: {_show(value)}")
		return "\n".join(lines)
	return None


def _contact_rule(text, has):
	if not has("contact", "phone", "mobile", "cell") and not (has("number") and not has("count", "how many", "number of", "total", "serial")):
		return None
	words = _words(text, "contact|phone|mobile|number|no|cell|call|of|for|the|what|is|whats|give|me|driver|drivers|supplier|suppliers|customer|customers|employee|staff|lead|lead's|s|his|her")
	name = re.sub(r"['’]s\b", "", words or "").strip()
	if not name or len(name) < 3:
		return None
	wanted = [entry for entry in CONTACTS if has(entry[3])] or list(CONTACTS)
	lines = []
	for doctype, title, phone, label, filters in wanted:
		if not _known(doctype) or not frappe.has_permission(doctype, "read"):
			continue
		meta = frappe.get_meta(doctype)
		if not meta.get_field(title) or not meta.get_field(phone):
			continue
		rows = frappe.get_list(doctype, filters=_scope(doctype, {**filters, title: ("like", _like(name))}), fields=["name", title, phone], page_length=5)
		if not rows and len(name) > 4:
			rows = frappe.get_list(doctype, filters=_scope(doctype, {**filters, title: ("like", _like(name[:4]))}), fields=["name", title, phone], page_length=5)
		for row in rows:
			lines.append(f"- [[{doctype}/{row.name}|{row.get(title)}]] ({_(label)}) · " + (f"**{row.get(phone)}**" if row.get(phone) else _("no number saved")))
	return "\n".join(lines[:8]) if lines else None


def _count_rule(text, has):
	if not has("count", "how many", "number of", "total number", "no of"):
		return None
	doctype = catalog.find(text.lower())
	if not doctype:
		return None
	low = doctype.lower()
	rest = re.sub(rf"\b({re.escape(low)}(?:s|es)?|{re.escape(low[:-1])}ies)\b", " ", text.lower())
	if _words(rest, COUNT_WORDS):
		return None
	period = _period(has)
	created = has("created", "added", "made", "new")
	date_field = "creation" if created else catalog.date_field(doctype)
	data = tool_aggregate({"doctype": doctype, "measure": "count", "period": period, "date_field": date_field})
	if "error" in data:
		return data["error"]
	value = cint(data["value"])
	when = PERIOD_TEXT.get(period)
	return " ".join(part for part in [f"**{value}**", _("{0} record").format(doctype) if value == 1 else _("{0} records").format(doctype),
		_("created") if when and date_field == "creation" else "", when or ""] if part).strip() + "."


LISTING = re.compile(r"^\s*(please\s+|pls\s+)?(list|show|display|give|get|what are|which are)\b|\blist of\b", re.I)
LIST_WORDS = COUNT_WORDS + "|list|lists|show|display|give|get|which|all|latest|recent|newest|records?|our|my|of|please|pls|me|us"
LIST_ROWS = 20


def _list_rule(text, has):
	"""'list the items', 'show customers created this week': the newest records of one doctype, as a table.

	Only when nothing in the question is left over after the doctype and a period, so a question this cannot fully apply goes unanswered."""
	if not LISTING.search(text):
		return None
	doctype = catalog.find(text.lower())
	if not doctype:
		return None
	low = doctype.lower()
	rest = re.sub(rf"\b({re.escape(low)}(?:s|es)?|{re.escape(low[:-1])}ies)\b", " ", text.lower())
	if _words(rest, LIST_WORDS):
		return None
	period = _period(has)
	created = has("created", "added", "made", "new")
	date_field = "creation" if created else catalog.date_field(doctype)
	filters = {"docstatus": ("<", 2)} if frappe.get_meta(doctype).is_submittable else {}
	data = tool_list({"doctype": doctype, "filters": filters, "period": period, "date_field": date_field, "limit": LIST_ROWS})
	if "error" in data:
		return data["error"]
	rows = [dict(row) for row in data["rows"]]
	when = PERIOD_TEXT.get(period)
	if when and date_field == "creation":
		when = _("created") + " " + _(when)
	if not rows:
		return _("No {0} records").format(_(doctype)) + (f" {_(when)}" if when else "") + "."
	_present(rows, {"type": "list"}, "table", doctype)
	shown = _("the newest {0}").format(len(rows)) if data["more"] else str(len(rows))
	return " ".join(part for part in [_("Here are {0} {1} records").format(shown, _(doctype)), _(when) if when else ""] if part) + "."


def instant(text):
	token = re.sub(r"(?i)^(show|open|find|get|view)\s+", "", text.strip()).strip(" ?.!")
	matched = ID.fullmatch(token)
	return _record_rule(token) if matched else None


def fallback(text, has):
	return _record_rule(text) or _contact_rule(text, has) or _count_rule(text, has) or _list_rule(text, has)
