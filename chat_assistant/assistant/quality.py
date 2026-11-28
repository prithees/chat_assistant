import frappe
from frappe import _
from frappe.utils import cint, cstr

from chat_assistant.assistant import catalog, sql

GROUPS = 30
SHOWN = 10
FIELDS = 4
TEXT_TYPES = {"Data", "Phone", "Link", "Small Text", "Read Only"}


def _kind(df):
	name = df.fieldname.lower()
	if df.fieldtype == "Phone" or df.options == "Phone" or any(word in name for word in ("mobile", "phone", "whatsapp", "contact_no", "cell")):
		return "phone"
	if df.options == "Email" or "email" in name:
		return "email"
	return "text"


def _candidates(doctype, user):
	meta = frappe.get_meta(doctype)
	columns = set(sql._columns(doctype, user))
	out = []
	title = catalog.title_field(doctype)
	for df in ([meta.get_field(title)] if title else []) + list(meta.fields):
		if df and df.fieldname in columns and df.fieldtype in TEXT_TYPES and df.fieldname not in out and (df.fieldname == title or _kind(df) != "text"):
			out.append(df.fieldname)
	return out[:FIELDS]


def _expression(df):
	column = f"`{df.fieldname}`"
	kind = _kind(df)
	if kind == "phone":
		return f"RIGHT(REGEXP_REPLACE({column}, '[^0-9]', ''), 10)", f"LENGTH(REGEXP_REPLACE({column}, '[^0-9]', '')) >= 8"
	if kind == "email":
		return f"LOWER(TRIM({column}))", f"{column} LIKE '%@%'"
	return f"LOWER(REGEXP_REPLACE({column}, '[^A-Za-z0-9]', ''))", f"CHAR_LENGTH(TRIM({column})) >= 3"


def _check(args):
	from chat_assistant.assistant import tools
	doctype = args.get("doctype")
	problem = tools._allowed(doctype)
	if problem:
		return None, None, {"error": problem}
	user = frappe.session.user
	columns = set(sql._columns(doctype, user))
	asked = [field for field in args.get("fields") or [] if field]
	unknown = [field for field in asked if field not in columns]
	if unknown:
		return None, None, {"error": _("These fields are not readable on {0}: {1}.").format(doctype, ", ".join(unknown)), "fields": sorted(columns)}
	return doctype, user, None


def find_duplicates(args):
	from chat_assistant.assistant import tools
	doctype, user, problem = _check(args)
	if problem:
		return problem
	meta = frappe.get_meta(doctype)
	fields = (args.get("fields") or _candidates(doctype, user))[:FIELDS]
	if not fields:
		return {"error": _("Name the fields to compare.")}
	live = " AND `docstatus` < 2" if meta.is_submittable else ""
	title = catalog.title_field(doctype)
	out = []
	table = []
	for field in fields:
		df = meta.get_field(field)
		if not df or df.fieldtype not in TEXT_TYPES:
			out.append({"field": field, "error": _("Only text, phone and email fields can be compared.")})
			continue
		key, usable = _expression(df)
		query = (f"SELECT {key} AS match_key, COUNT(*) AS records, GROUP_CONCAT(`name` ORDER BY `name` SEPARATOR '|') AS ids FROM `{doctype}` "
			f"WHERE `{field}` IS NOT NULL AND {usable}{live} GROUP BY match_key HAVING COUNT(*) > 1 ORDER BY records DESC LIMIT {GROUPS + 1}")
		rows, _used = sql.run(query, user, limit=GROUPS + 1)
		groups = []
		for row in rows[:GROUPS]:
			ids = [name for name in cstr(row["ids"]).split("|") if name][:SHOWN]
			titles = dict(frappe.get_list(doctype, filters={"name": ("in", ids)}, fields=["name", title], as_list=True)) if title else {}
			shown = titles.get(ids[0]) if _kind(df) == "text" and ids and titles.get(ids[0]) else row["match_key"]
			groups.append({"value": shown, "count": cint(row["records"]), "records": [{"name": name, "title": titles.get(name)} for name in ids]})
			table.append({"Field": _(df.label), "Same value": shown, "Records": cint(row["records"]), "Ids": ", ".join(ids)})
		out.append({"field": _(df.label), "groups": groups, "group_count": min(len(rows), GROUPS), "more": len(rows) > GROUPS})
	result = {"doctype": doctype, "by_field": out, "how": _("Values match after ignoring case, spaces and punctuation; phone numbers on their last 10 digits. Spelling variants are not caught.")}
	if table:
		result.update(tools._present(table, {"type": "rows"}, "table" if len(table) > 3 else "auto"))
	return result


def missing_data(args):
	from chat_assistant.assistant import tools
	doctype, user, problem = _check(args)
	if problem:
		return problem
	meta = frappe.get_meta(doctype)
	fields = args.get("fields") or []
	if not fields:
		return {"error": _("Name the fields to check."), "fields": [field for field in catalog.key_fields(doctype) if field in sql._columns(doctype, user)]}
	base = tools._filters(doctype, args.get("filters"))
	total = tools.tool_aggregate({"doctype": doctype, "measure": "count", "filters": base})
	if "error" in total:
		return total
	title = catalog.title_field(doctype)
	out = []
	table = []
	for field in fields[:8]:
		empty = {**base, field: ["is", "not set"]}
		count = tools.tool_aggregate({"doctype": doctype, "measure": "count", "filters": empty})
		if "error" in count:
			out.append({"field": field, "error": count["error"]})
			continue
		sample = tools.tool_list({"doctype": doctype, "filters": empty, "fields": [title] if title else [], "limit": SHOWN}) if count["value"] else {"rows": []}
		out.append({"field": _(meta.get_label(field)), "missing": count["value"], "records": [dict(row) for row in sample.get("rows") or []]})
		table.append({"Field": _(meta.get_label(field)), "Missing": count["value"], "Of": total["value"]})
	result = {"doctype": doctype, "total_records": total["value"], "by_field": out}
	if len(table) > 1:
		result.update(tools._present(table, {"type": "rows"}, "chart"))
	return result
