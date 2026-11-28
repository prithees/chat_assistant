import re

import frappe
from frappe import _
from frappe.desk import query_report
from frappe.utils import strip_html_tags

from chat_assistant.assistant import guard

SHOWN = 60
OFFICIAL = ("Accounts Receivable Summary", "Accounts Receivable", "Accounts Payable Summary", "Accounts Payable", "General Ledger", "Trial Balance", "Balance Sheet", "Profit and Loss Statement", "Stock Balance", "Stock Ledger")
FILTER = re.compile(r"""["']?fieldname["']?\s*:\s*["'](\w+)["']""")


def _usable(name):
	doc = frappe.get_cached_doc("Report", name)
	return bool(doc.ref_doctype and doc.is_permitted() and frappe.has_permission(doc.ref_doctype, "report"))


def find(words, limit=5):
	words = [word for word in words if len(word) > 2]
	if not words:
		return []
	scored = []
	for row in frappe.get_all("Report", filters={"disabled": 0}, fields=["name", "ref_doctype", "report_type"]):
		low = row.name.lower()
		score = sum(1 for word in words if word in low)
		if score:
			scored.append((score, row))
	scored.sort(key=lambda item: (-item[0], len(item[1].name)))
	out = []
	for _score, row in scored:
		if len(out) >= limit:
			break
		if _usable(row.name):
			out.append({"report": row.name, "about": row.ref_doctype})
	return out


def official():
	names = [name for name in OFFICIAL if frappe.db.exists("Report", name) and not frappe.db.get_value("Report", name, "disabled")]
	return [name for name in names if _usable(name)]


def _value(text, key):
	found = re.search(rf"""["']?{key}["']?\s*:\s*(?:__\(\s*)?["']([^"']*)["']""", text)
	return found.group(1) if found else None


def filters_of(report):
	out = {}
	doc = frappe.get_cached_doc("Report", report)
	for row in doc.get("filters") or []:
		out[row.fieldname] = {"fieldname": row.fieldname, "label": row.label, "type": row.fieldtype, "options": row.options, "required": bool(row.mandatory)}
	try:
		script = query_report.get_script(report).get("script") or ""
	except Exception:
		frappe.local.message_log = []
		script = ""
	marks = list(FILTER.finditer(script))
	for index, mark in enumerate(marks):
		part = script[mark.start():marks[index + 1].start() if index + 1 < len(marks) else mark.start() + 600][:600]
		name = mark.group(1)
		out.setdefault(name, {"fieldname": name, "label": _value(part, "label"), "type": _value(part, "fieldtype"), "options": _value(part, "options"),
			"required": bool(re.search(r"""["']?reqd["']?\s*:\s*(1|true)""", part))})
	return list(out.values())


def _clean(value):
	if isinstance(value, str):
		return strip_html_tags(value).strip()
	if hasattr(value, "strftime"):
		return str(value)
	return value


def table(report, values):
	data = query_report.run(report, filters=values, ignore_prepared_report=True, are_default_filters=False) or {}
	columns = [query_report.get_column_as_dict(column) for column in data.get("columns") or []]
	columns = [column for column in columns if not column.get("hidden") and column.get("fieldname")]
	rows = []
	for row in data.get("result") or []:
		if isinstance(row, dict):
			rows.append({column.get("label") or column["fieldname"]: _clean(row.get(column["fieldname"])) for column in columns})
		elif isinstance(row, (list, tuple)):
			rows.append({column.get("label") or column["fieldname"]: _clean(value) for column, value in zip(columns, row)})
	total = rows.pop() if data.get("add_total_row") and rows else None
	data["total_row"] = {key: value for key, value in (total or {}).items() if value not in (None, "")} or None
	return rows, data


def run(args):
	name = str(args.get("report") or "").strip()
	exact = frappe.db.exists("Report", name) if name else None
	if not exact:
		return {"error": _("There is no report called {0}.").format(name), "matches": find(re.findall(r"[a-z]+", name.lower()))}
	name = exact
	if not _usable(name) or frappe.db.get_value("Report", name, "disabled"):
		return {"error": _("The report {0} is not visible to you.").format(name)}
	values = dict(args.get("report_filters") or {})
	known = filters_of(name)
	if "company" not in values and any(row["fieldname"] == "company" for row in known) and frappe.db.get_default("company"):
		values["company"] = frappe.db.get_default("company")
	missing = [row for row in known if row["required"] and row["fieldname"] not in values]
	if missing:
		return {"error": _("Give these filters."), "missing": missing, "all_filters": known}
	guard.check_time(5)
	rows, data = table(name, values)
	return {"report": name, "report_filters": values, "row_count": len(rows), "rows": rows[:SHOWN], "summary": [{row.get("label"): _clean(row.get("value"))} for row in data.get("report_summary") or []],
		"report_total": data.get("total_row"), "_all": rows}
