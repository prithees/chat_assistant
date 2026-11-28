import frappe
from frappe import _
from frappe.utils import cint, cstr

from chat_assistant.assistant import erp, guard, tools

KINDS = (
	{"key": "tools", "doctype": "AI Tool", "label": "Tools", "singular": "tool", "icon": "tool", "title": "tool_name", "sub": ("source", "use_for")},
	{"key": "validations", "doctype": "AI Validation", "label": "Validations", "singular": "validation", "icon": "shield", "title": "rule", "sub": ("reference_doctype", "event")},
	{"key": "triggers", "doctype": "AI Trigger", "label": "Triggers", "singular": "trigger", "icon": "bolt", "title": "title", "sub": ("reference_doctype", "event", "action")},
	{"key": "watches", "doctype": "AI Watch", "label": "Watches", "singular": "watch", "icon": "eye", "title": "title", "sub": ("detector", "reference_doctype", "frequency")},
	{"key": "documents", "doctype": "AI Document", "label": "Documents", "singular": "document", "icon": "doc", "title": "title", "sub": ("status", "review_on")},
	{"key": "profiles", "doctype": "AI Profile", "label": "Profiles", "singular": "profile", "icon": "users", "title": "profile_name", "sub": ()},
	{"key": "notes", "doctype": "AI Note", "label": "Notes", "singular": "note", "icon": "note", "title": "note", "sub": ("applies_to", "topics")},
	{"key": "pins", "doctype": "AI Pin", "label": "Pins", "singular": "pin", "icon": "pin", "title": "title", "sub": ("show_as",)},
)
LIMIT = 100


def _kind(key):
	kind = next((row for row in KINDS if row["key"] == key), None)
	if not kind:
		frappe.throw(_("Unknown kind {0}.").format(key))
	return kind


def _builtin():
	names = [tool["name"] for tool in tools.TOOLS if erp.available() or tool["name"] not in ("stock_level", "party_summary", "account_balance")]
	out = []
	for tool in tools.TOOLS:
		if tool["name"] not in names:
			continue
		about = cstr(tool.get("description")).split(". ")[0].strip().rstrip(".")
		out.append({"name": tool["name"], "label": _(tools.STEPS.get(tool["name"]) or tool["name"].replace("_", " ").capitalize()), "about": about})
	return out


@frappe.whitelist()
def overview():
	"""What the sidebar's Manage panel lists: each kind the user may read, with its records, and the assistant's built-in tools."""
	out = []
	for kind in KINDS:
		doctype = kind["doctype"]
		if not frappe.db.table_exists(doctype) or not frappe.has_permission(doctype, "read"):
			continue
		rows = frappe.get_list(doctype, fields=["name", "enabled", kind["title"], *kind["sub"]], order_by="modified desc", limit_page_length=LIMIT)
		items = [{"name": row.name, "title": cstr(row.get(kind["title"]) or row.name)[:140], "enabled": cint(row.enabled),
			"sub": " · ".join(_(cstr(row.get(field)))[:80] for field in kind["sub"] if row.get(field)),
			"privileged": kind["key"] == "tools" and row.get("source") == "Server Script"} for row in rows]
		for item in items:
			if item["privileged"]:
				item["sub"] = _("Privileged: runs with full server rights") + " · " + item["sub"]
		out.append({"key": kind["key"], "doctype": doctype, "label": _(kind["label"]), "singular": _(kind["singular"]), "icon": kind["icon"],
			"can_create": bool(frappe.has_permission(doctype, "create")), "can_write": bool(frappe.has_permission(doctype, "write")), "items": items})
	from chat_assistant.assistant import notes
	return {"kinds": out, "builtin": _builtin(), "can_share_notes": bool(notes.can_share())}


@frappe.whitelist(methods=["POST"])
def toggle(kind, name, enabled):
	"""Switch a tool, validation, trigger or note on or off, with the user's own write permission and the record's own checks."""
	doc = frappe.get_doc(_kind(guard.text(kind, "Kind", 40, required=True))["doctype"], guard.text(name, "Name", 140, required=True))
	doc.check_permission("write")
	doc.enabled = 1 if cint(enabled) else 0
	doc.save()
	return {"enabled": doc.enabled}
