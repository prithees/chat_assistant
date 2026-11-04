import json
import re

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, cstr, date_diff, flt, getdate, now_datetime, nowdate
from frappe.utils.safe_exec import safe_eval

KEY = "nova:validations"
SKIP = {"AI Validation", "AI Question", "AI Memory", "AI Note", "AI Schedule", "Error Log", "Version", "Comment", "Activity Log", "Access Log", "Scheduled Job Log", "Route History"}
TEST_LIMIT = 200
EXAMPLES = 10
PATTERN_LIMIT = 200


def _matches(pattern, value):
	pattern = cstr(pattern)[:PATTERN_LIMIT]
	return bool(re.fullmatch(pattern, cstr(value)))


def _digits(value):
	return re.sub(r"\D", "", cstr(value))


def _exists(doctype, filters):
	return bool(frappe.db.exists(doctype, filters))


def _value(doctype, filters, field):
	return frappe.db.get_value(doctype, filters, field)


def _count(doctype, filters=None):
	return frappe.db.count(doctype, filters or {})


HELPERS = {"len": len, "str": str, "any": any, "all": all, "sum": sum, "min": min, "max": max, "abs": abs, "bool": bool,
	"flt": flt, "cint": cint, "cstr": cstr, "getdate": getdate, "today": nowdate, "now": now_datetime, "add_days": add_days, "add_months": add_months, "date_diff": date_diff,
	"matches": _matches, "digits": _digits, "exists": _exists, "value": _value, "count": _count}


def _names(doc):
	before = doc.get_doc_before_save() if hasattr(doc, "get_doc_before_save") else None
	return {"doc": frappe._dict(doc.as_dict(no_default_fields=False)), "old": frappe._dict(before.as_dict()) if before else None,
		"user": frappe.session.user, "roles": frappe.get_roles()}


def evaluate(condition, doc):
	return bool(safe_eval(cstr(condition), dict(HELPERS), _names(doc)))


def _rules():
	cached = getattr(frappe.local, "nova_validation_rules", None)
	if cached is not None:
		return cached
	cached = frappe.cache.get_value(KEY)
	if cached is None:
		cached = {}
		if frappe.db.table_exists("AI Validation"):
			for row in frappe.get_all("AI Validation", filters={"enabled": 1}, fields=["name", "reference_doctype", "event", "condition", "message"]):
				cached.setdefault(row.reference_doctype, []).append(dict(row))
		frappe.cache.set_value(KEY, cached)
	frappe.local.nova_validation_rules = cached
	return cached


def clear():
	frappe.cache.delete_value(KEY)
	frappe.local.nova_validation_rules = None


def _run(doc, event):
	if doc.doctype in SKIP or frappe.flags.in_install or frappe.flags.in_migrate or frappe.flags.in_patch:
		return
	for rule in _rules().get(doc.doctype) or []:
		if rule["event"] != event or not rule["condition"]:
			continue
		try:
			blocked = evaluate(rule["condition"], doc)
		except Exception:
			frappe.log_error(title=f"NOVA validation {rule['name']}", message=frappe.get_traceback())
			continue
		if blocked:
			frappe.throw(cstr(rule["message"]) or _("This is not allowed."), title=_("Not allowed"))


def on_validate(doc, method=None):
	_run(doc, "Save")


def on_submit(doc, method=None):
	_run(doc, "Submit")


def _fields(doctype):
	lines = []
	meta = frappe.get_meta(doctype)
	for df in meta.fields:
		if df.fieldtype in ("Section Break", "Column Break", "Tab Break", "HTML", "Button", "Fold", "Heading"):
			continue
		text = f"{df.fieldname} ({df.fieldtype}{', ' + df.options.split(chr(10))[0] if df.fieldtype == 'Link' and df.options else ''}): {df.label}"
		if df.fieldtype == "Select" and df.options:
			text += " | options: " + " / ".join(option for option in df.options.split("\n") if option)[:200]
		if df.fieldtype in ("Table", "Table MultiSelect") and df.options:
			child = [f"{inner.fieldname} ({inner.fieldtype})" for inner in frappe.get_meta(df.options).fields if inner.fieldtype not in ("Section Break", "Column Break")][:25]
			text += " | rows have: " + ", ".join(child)
		lines.append("- " + text)
	return "\n".join(lines[:150])


PROMPT = """You turn a business rule into a check for Frappe document type {doctype}{submittable}.
Write one Python expression that is True when the document BREAKS the rule (so saving must be blocked) and False when it is fine.
Names you can use:
- doc: the document being saved (doc.fieldname); table fields are lists of rows (row.fieldname). Empty fields are None or "".
- old: the same document as last saved, or None for a new one. Use it for rules about changes (old and old.status != doc.status).
- user (login id) and roles (list of role names) of the person saving.
- len, str, any, all, sum, min, max, abs, bool, flt, cint, cstr, getdate, today(), now(), add_days, add_months, date_diff(later, earlier)
- matches(regex, text) (whole text), digits(text) (only its digits)
- exists(doctype, filters), value(doctype, filters, field), count(doctype, filters) to look up other records; filters is a dict.
No imports, no assignments, no lambda, nothing that changes data. Guard against empty fields so the check never errors.
Fields of {doctype}:
{fields}
Reply with JSON only: {{"condition": "...", "message": "short message shown to the user, saying what to fix", "event": "Save" or "Submit"}}. Use Submit only if the rule says so."""


def _json(text):
	found = re.search(r"\{.*\}", cstr(text), re.S)
	if not found:
		return None
	try:
		return json.loads(found.group(0))
	except Exception:
		return None


def write(doctype, rule):
	from nova.assistant import provider
	if not frappe.db.exists("DocType", doctype):
		frappe.throw(_("{0} is not a document type.").format(doctype))
	if not provider.key():
		frappe.throw(_("Add an API key in AI Settings first."))
	meta = frappe.get_meta(doctype)
	system = PROMPT.format(doctype=doctype, submittable=" (submittable)" if meta.is_submittable else "", fields=_fields(doctype))
	reply, _model = provider.complete(system, [{"role": "user", "content": cstr(rule)[:1000]}], timeout=40)
	found = _json(reply) or {}
	condition = cstr(found.get("condition")).strip()
	if not condition:
		frappe.throw(_("The AI could not turn this rule into a check. Write it more plainly and try again."))
	compile_check(condition, doctype)
	return {"condition": condition, "message": cstr(found.get("message")).strip()[:300], "event": found.get("event") if found.get("event") in ("Save", "Submit") else "Save"}


def compile_check(condition, doctype):
	try:
		evaluate(condition, frappe.new_doc(doctype))
	except SyntaxError as error:
		frappe.throw(_("The check is not valid: {0}").format(error))
	except NameError as error:
		frappe.throw(_("The check uses an unknown name: {0}").format(error))
	except Exception:
		pass


def test(doctype, condition):
	compile_check(condition, doctype)
	names = frappe.get_all(doctype, pluck="name", order_by="modified desc", limit_page_length=TEST_LIMIT)
	blocked, errors, first = [], 0, None
	for name in names:
		try:
			if evaluate(condition, frappe.get_doc(doctype, name)):
				blocked.append(name)
		except Exception as error:
			errors += 1
			first = first or f"{name}: {cstr(error)[:200]}"
	frappe.local.message_log = []
	return {"checked": len(names), "blocked": len(blocked), "examples": blocked[:EXAMPLES], "errors": errors, "first_error": first}


def validate_rule(doc):
	if doc.reference_doctype in SKIP or frappe.get_meta(doc.reference_doctype).istable:
		frappe.throw(_("{0} cannot have rules.").format(doc.reference_doctype))
	if doc.event == "Submit" and not frappe.get_meta(doc.reference_doctype).is_submittable:
		frappe.throw(_("{0} is not submitted, so pick Save.").format(doc.reference_doctype))
	if doc.enabled and not (doc.condition and doc.message):
		frappe.throw(_("Write the check and its message before enabling the rule."))
	if doc.condition:
		compile_check(doc.condition, doc.reference_doctype)
