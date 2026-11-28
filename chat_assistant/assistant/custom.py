import re

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, getdate

from chat_assistant.assistant import guard, reports, sql

NAME = re.compile(r"^[a-z][a-z0-9_]{2,39}$")
PARAMETER = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
PLACEHOLDER = re.compile(r"%\((\w+)\)s")
KINDS = {"Text": "string", "Number": "number", "Date": "string", "Yes or No": "boolean"}
SAMPLE = {"Text": "a", "Number": 1, "Date": "2000-01-01", "Yes or No": 1}
MAX_TOOLS = 15
TEXT_LIMIT = 200


def _builtin():
	from chat_assistant.assistant import tools
	return {tool["name"] for tool in tools.TOOLS}


# Roles every desk user has: a privileged tool limited to one of these is open to everyone.
EVERYONE = {"All", "Guest", "Desk User"}


def privileged(doc):
	"""A Server Script tool runs with full server rights and checks nothing itself, so it is privileged."""
	return doc.source == "Server Script"


def _can_use(doc, user=None):
	roles = {row.role for row in doc.get("roles") or []}
	if privileged(doc) and (not roles or roles & EVERYONE):
		# Saved before roles were required, or opened to everyone: nobody may run it until roles are set.
		return False
	return bool(doc.enabled) and (not roles or bool(roles & set(frappe.get_roles(user or frappe.session.user))))


def _schema(doc):
	properties = {}
	for row in doc.get("parameters") or []:
		properties[row.parameter] = {"type": KINDS.get(row.parameter_type, "string"), "description": cstr(row.meaning) + (" (YYYY-MM-DD)" if row.parameter_type == "Date" else "")}
	return {"name": doc.name, "description": cstr(doc.use_for).strip()[:600],
		"input_schema": {"type": "object", "properties": properties, "required": [row.parameter for row in doc.get("parameters") or [] if row.required]}}


def schemas():
	cached = getattr(frappe.local, "chat_assistant_custom_tools", None)
	if cached is not None:
		return cached
	out = []
	if frappe.db.table_exists("AI Tool"):
		for name in frappe.get_all("AI Tool", filters={"enabled": 1}, pluck="name", order_by="name asc"):
			doc = frappe.get_cached_doc("AI Tool", name)
			if _can_use(doc):
				out.append(_schema(doc))
	frappe.local.chat_assistant_custom_tools = out[:MAX_TOOLS]
	return frappe.local.chat_assistant_custom_tools


def schema(name):
	return next((tool["input_schema"] for tool in schemas() if tool["name"] == name), None)


def _coerce(doc, args):
	values = {}
	for row in doc.get("parameters") or []:
		value = args.get(row.parameter)
		if value in (None, ""):
			if row.required:
				return None, {"error": _("Missing: {0}.").format(row.parameter)}
			values[row.parameter] = None
			continue
		try:
			if row.parameter_type == "Number":
				if isinstance(value, bool) or not re.fullmatch(r"-?\d+(\.\d+)?", cstr(value).strip()):
					raise ValueError
				values[row.parameter] = flt(value)
			elif row.parameter_type == "Date":
				values[row.parameter] = str(getdate(cstr(value)))
			elif row.parameter_type == "Yes or No":
				values[row.parameter] = 1 if cstr(value).strip().lower() in ("1", "true", "yes") else 0
			else:
				values[row.parameter] = cstr(value).strip()[:TEXT_LIMIT]
		except Exception:
			return None, {"error": _("{0} must be a {1}.").format(row.parameter, row.parameter_type.lower())}
	return values, None


def _literal(value):
	if value is None:
		return "NULL"
	if isinstance(value, (int, float)):
		return repr(value)
	return frappe.db.escape(cstr(value))


def render(query, values):
	unknown = [name for name in PLACEHOLDER.findall(query) if name not in values]
	if unknown:
		frappe.throw(_("The query uses {0}, which is not a parameter.").format(", ".join(sorted(set(unknown)))))
	return PLACEHOLDER.sub(lambda match: _literal(values[match.group(1)]), query)


def _run_script(name, values):
	from frappe.core.doctype.server_script.server_script import execute_api_server_script
	from frappe.utils.safe_exec import is_safe_exec_enabled
	if not is_safe_exec_enabled():
		return {"error": _("Server scripts are switched off on this site.")}
	script = frappe.get_doc("Server Script", name)
	if script.disabled or script.script_type != "API":
		return {"error": _("The server script {0} is not an enabled API script.").format(name)}
	saved_form, saved_message = dict(frappe.form_dict), frappe.response.pop("message", None)
	try:
		frappe.form_dict.update({key: value for key, value in values.items() if value is not None})
		execute_api_server_script(script)
		output = frappe.response.pop("message", None)
	finally:
		frappe.form_dict.clear()
		frappe.form_dict.update(saved_form)
		if saved_message is not None:
			frappe.response["message"] = saved_message
	return output


def run(name, args, ignore_enabled=False):
	from chat_assistant.assistant import tools
	if not frappe.db.exists("AI Tool", name):
		return {"error": _("There is no tool called {0}.").format(name)}
	doc = frappe.get_cached_doc("AI Tool", name)
	if not _can_use(doc) and not (ignore_enabled and "System Manager" in frappe.get_roles()):
		return {"error": _("The tool {0} is not available to you.").format(name)}
	values, problem = _coerce(doc, args if isinstance(args, dict) else {})
	if problem:
		return problem
	show = (doc.show_as or "Auto").lower()
	if doc.source == "Report":
		return tools.tool_report({"report": doc.report, "report_filters": {key: value for key, value in values.items() if value is not None}, "show": show})
	if doc.source == "Query":
		return tools.tool_sql({"sql": render(doc.query, values), "show": show})
	output = _run_script(doc.server_script, values)
	if isinstance(output, dict) and output.get("error"):
		return output
	if isinstance(output, list) and output and all(isinstance(row, dict) for row in output):
		rows = [{key: value for key, value in row.items()} for row in output[:sql.ROW_LIMIT]]
		result = {"row_count": len(output), "rows": rows[:sql.SHOWN_ROWS]}
		result.update(tools._present(rows, {"type": "rows"}, show))
		return result
	return {"result": output}


def validate_tool(doc):
	if not NAME.match(cstr(doc.tool_name)):
		frappe.throw(_("Tool Name must be 3 to 40 small letters, digits or underscores, starting with a letter, for example open_orders_of_customer."))
	if doc.tool_name in _builtin():
		frappe.throw(_("{0} is a built-in tool name. Pick another.").format(doc.tool_name))
	seen = set()
	for row in doc.get("parameters") or []:
		if not PARAMETER.match(cstr(row.parameter)) or row.parameter in ("show",) or row.parameter in seen:
			frappe.throw(_("Parameter {0} must be a unique name of small letters, digits or underscores.").format(row.parameter))
		seen.add(row.parameter)
	if doc.source == "Query":
		_check_query(doc)
	elif doc.source == "Report":
		if not frappe.db.exists("Report", doc.report) or frappe.db.get_value("Report", doc.report, "disabled"):
			frappe.throw(_("Pick an enabled report."))
		known = {row["fieldname"] for row in reports.filters_of(doc.report)}
		extra = sorted(seen - known)
		if extra:
			frappe.throw(_("The report {0} has no filter called {1}. Its filters: {2}.").format(doc.report, ", ".join(extra), ", ".join(sorted(known))))
	elif doc.source == "Server Script":
		from frappe.utils.safe_exec import is_safe_exec_enabled
		if not is_safe_exec_enabled():
			frappe.throw(_("Server scripts are switched off on this site."))
		roles = {row.role for row in doc.get("roles") or []}
		if not roles or roles & EVERYONE:
			frappe.throw(_("A Server Script tool runs with full server rights, so pick the roles that may use it (not {0}).").format(", ".join(sorted(EVERYONE))))
		script = frappe.db.get_value("Server Script", doc.server_script, ["script_type", "disabled"], as_dict=True)
		if not script or script.script_type != "API" or script.disabled:
			frappe.throw(_("Pick an enabled server script of type API."))
	frappe.local.chat_assistant_custom_tools = None


def _check_query(doc):
	query = cstr(doc.query).strip()
	used = set(PLACEHOLDER.findall(query))
	names = {row.parameter for row in doc.get("parameters") or []}
	if used - names:
		frappe.throw(_("The query uses {0}, which is not a parameter.").format(", ".join(sorted(used - names))))
	sample = {row.parameter: SAMPLE.get(row.parameter_type, "a") for row in doc.get("parameters") or []}
	try:
		sql.run(render(query, sample), frappe.session.user)
	except sql.Refused as error:
		frappe.throw(_("The query cannot be used: {0}").format(error))
	except Exception as error:
		frappe.local.message_log = []
		frappe.throw(_("The query failed: {0}").format(cstr(error)[:300]))
