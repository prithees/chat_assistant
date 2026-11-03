import re
import time

import frappe
from frappe import _
from frappe.utils import cint, getdate, nowdate

MAX_TEXT = 1000
MAX_HISTORY = 20
MAX_HISTORY_TEXT = 2000
MAX_ARG = 400
DEADLINE = 55
JOB_DEADLINE = 170
LONG = {"sql": 8000, "comment": 2000}
FREE = {"values", "report_filters"}
STANDARD = {"name", "creation", "modified", "owner", "docstatus", "parent", "parenttype", "idx"}
OPERATORS = {"=", "!=", ">", "<", ">=", "<=", "like", "not like", "in", "not in", "is", "between"}


class DeadlineExceeded(Exception):
	pass


def start(seconds=DEADLINE):
	frappe.local.chat_deadline = time.time() + seconds


def remaining():
	deadline = getattr(frappe.local, "chat_deadline", None)
	return 999.0 if deadline is None else deadline - time.time()


def check_time(needed=3):
	if remaining() < needed:
		raise DeadlineExceeded(_("The answer took too long."))


def timeout(preferred):
	check_time()
	return max(2.0, min(float(preferred), remaining() - 1.0))


def text(value, label, limit=MAX_TEXT, required=False):
	if value is None:
		value = ""
	if isinstance(value, bool) or not isinstance(value, (str, int, float)):
		frappe.throw(_("{0} must be text.").format(label))
	value = str(value).strip()
	if required and not value:
		frappe.throw(_("{0} is required.").format(label))
	if len(value) > limit:
		frappe.throw(_("{0} is too long. Keep it under {1} characters.").format(label, limit))
	return value


def history(value):
	if isinstance(value, str):
		try:
			value = frappe.parse_json(value) if value.strip() else []
		except Exception:
			frappe.throw(_("The chat history is not valid."))
	if value is None:
		return []
	if not isinstance(value, list):
		frappe.throw(_("The chat history is not valid."))
	rows = []
	for row in value[-MAX_HISTORY:]:
		if not isinstance(row, dict):
			continue
		role = "assistant" if row.get("role") in ("assistant", "bot") else "user"
		content = row.get("text")
		if not isinstance(content, str) or not content.strip():
			continue
		rows.append({"role": role, "text": content.strip()[:MAX_HISTORY_TEXT]})
	return rows


def date(value, label, future=False):
	value = text(value, label, 40)
	if not value:
		return None
	try:
		parsed = getdate(value)
	except Exception:
		frappe.throw(_("{0} is not a valid date.").format(label))
	if future and parsed < getdate(nowdate()):
		frappe.throw(_("Pick today or a later date for {0}.").format(label.lower()))
	return str(parsed)


def allowed_fields(doctype, parenttype=None):
	meta = frappe.get_meta(doctype)
	return set(meta.get_permitted_fieldnames(parenttype=parenttype, with_virtual_fields=False)) | STANDARD


def permitted(doctype, fields, parenttype=None):
	allowed = allowed_fields(doctype, parenttype)
	return [field for field in fields if field in allowed]


def strip(doctype, row, parenttype=None):
	allowed = allowed_fields(doctype, parenttype)
	return {key: value for key, value in dict(row).items() if key in allowed}


def readable(doctype, field=None, doc=None):
	if not frappe.has_permission(doctype, "read", doc=doc):
		return False
	return field is None or field in allowed_fields(doctype)


def filter_value(value):
	if isinstance(value, (str, int, float)) and not isinstance(value, bool):
		return text(value, _("Filter value"), MAX_ARG) if isinstance(value, str) else value
	if isinstance(value, (list, tuple)) and len(value) == 2 and isinstance(value[0], str) and value[0].lower() in OPERATORS:
		inner = value[1]
		if isinstance(inner, (list, tuple)):
			if len(inner) > 50:
				frappe.throw(_("Too many filter values."))
			inner = [filter_value(item) for item in inner]
		elif inner is not None:
			inner = filter_value(inner)
		return [value[0].lower(), inner]
	frappe.throw(_("A filter value is not valid."))


def payload(value, depth=0):
	if depth > 3:
		frappe.throw(_("The values are nested too deeply."))
	if isinstance(value, dict):
		if len(value) > 80:
			frappe.throw(_("Too many values."))
		return {str(key)[:140]: payload(item, depth + 1) for key, item in value.items()}
	if isinstance(value, (list, tuple)):
		if len(value) > 100:
			frappe.throw(_("Too many values."))
		return [payload(item, depth + 1) for item in value]
	if isinstance(value, str):
		return value.strip()[:2000]
	if value is None or isinstance(value, (int, float, bool)):
		return value
	frappe.throw(_("A value is not valid."))


def arguments(schema, values):
	values = values if isinstance(values, dict) else {}
	properties = (schema or {}).get("properties") or {}
	clean = {}
	for key, spec in properties.items():
		if key not in values or values[key] is None:
			continue
		value = values[key]
		if key in FREE:
			clean[key] = payload(value)
			continue
		kind = spec.get("type")
		if kind == "string":
			if isinstance(value, (int, float)) and not isinstance(value, bool):
				value = str(value)
			if not isinstance(value, str):
				continue
			value = value.strip()[:LONG.get(key, MAX_ARG)]
			if spec.get("enum") and value not in spec["enum"]:
				continue
		elif kind == "integer":
			try:
				value = max(-100000, min(cint(value), 100000))
			except Exception:
				continue
		elif kind == "boolean":
			value = bool(value)
		elif kind == "array":
			if not isinstance(value, list):
				continue
			value = [str(item).strip()[:MAX_ARG] for item in value[:30] if isinstance(item, (str, int, float))]
		elif kind == "object":
			if not isinstance(value, dict) or len(value) > 12:
				continue
			value = {str(key)[:80]: filter_value(item) for key, item in value.items()}
		clean[key] = value
	missing = [key for key in (schema or {}).get("required") or [] if key not in clean]
	return clean, missing


def safe_name(value):
	return re.sub(r"[^A-Za-z0-9 _.\-]+", "", str(value or ""))[:140]
