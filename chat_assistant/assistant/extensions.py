import frappe


def _call(path, *args):
	try:
		return frappe.get_attr(path)(*args)
	except Exception:
		frappe.log_error(title="AI Assistant extension", message=frappe.get_traceback())
		return None


def notes():
	out = []
	for entry in frappe.get_hooks("chat_assistant_notes") or []:
		text = _call(entry) if "." in entry and " " not in entry else entry
		if text:
			out.append(str(text).strip())
	return "\n".join(out)


def examples():
	out = []
	for path in frappe.get_hooks("chat_assistant_examples") or []:
		for row in _call(path) or []:
			if isinstance(row, (list, tuple)) and len(row) == 2:
				out.append((str(row[0]), str(row[1])))
	return out


def rules(text, me):
	for path in frappe.get_hooks("chat_assistant_rules") or []:
		answer = _call(path, text, me)
		if answer:
			return str(answer)
	return None


def table_filters(doctype, user):
	filters = []
	for path in (frappe.get_hooks("chat_assistant_table_filters") or {}).get(doctype) or []:
		found = _call(path, user)
		if found:
			filters.extend(found)
	return filters
