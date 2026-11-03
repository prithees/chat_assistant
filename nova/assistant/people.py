import frappe
from frappe import _
from frappe.permissions import has_permission
from frappe.utils import add_days, cstr, get_datetime, getdate, nowdate, strip_html_tags

from nova.assistant import extensions

SHOWN = 8
PTYPES = ("read", "write", "create", "submit", "cancel", "delete", "print", "export", "report", "share")


def _text(value, size=120):
	return strip_html_tags(cstr(value)).strip()[:size]


def _todos(user, day):
	if not frappe.has_permission("ToDo", "read"):
		return None
	rows = frappe.get_list("ToDo", filters={"allocated_to": user, "status": "Open"}, fields=["name", "reference_type", "reference_name", "description", "date", "priority"], order_by="date asc", limit_page_length=500)
	overdue = [row for row in rows if row.date and getdate(row.date) < day]
	today = [row for row in rows if row.date and getdate(row.date) == day]
	ordered = overdue + today + [row for row in rows if row not in overdue and row not in today]
	return {"open": len(rows), "overdue": len(overdue), "due_today": len(today),
		"items": [{"record": f"{row.reference_type}/{row.reference_name}" if row.reference_type else None, "about": _text(row.description), "due": str(row.date or ""), "priority": row.priority} for row in ordered[:SHOWN]]}


def _events(user, day):
	if not frappe.has_permission("Event", "read"):
		return None
	from frappe.desk.doctype.event.event import get_events
	rows = get_events(day, day, user=user)
	return [{"name": row.get("name"), "subject": _text(row.get("subject")), "starts": str(row.get("starts_on") or ""), "ends": str(row.get("ends_on") or "")} for row in rows[:SHOWN]]


def _reminders(user, day):
	if not frappe.db.table_exists("Reminder"):
		return None
	rows = frappe.get_all("Reminder", filters={"user": user, "remind_at": ("between", [f"{day} 00:00:00", f"{day} 23:59:59"])}, fields=["remind_at", "description", "reminder_doctype", "reminder_docname"], order_by="remind_at asc", limit_page_length=SHOWN)
	return [{"at": str(row.remind_at)[11:16], "about": _text(row.description), "record": f"{row.reminder_doctype}/{row.reminder_docname}" if row.reminder_doctype else None} for row in rows]


def _notifications(user):
	rows = frappe.get_all("Notification Log", filters={"for_user": user, "read": 0}, fields=["subject", "document_type", "document_name", "creation"], order_by="creation desc", limit_page_length=101)
	return {"unread": min(len(rows), 100), "more": len(rows) > 100, "latest": [{"about": _text(row.subject), "record": f"{row.document_type}/{row.document_name}" if row.document_type and row.document_name else None, "on": str(row.creation)[:16]} for row in rows[:5]]}


def _approvals():
	from nova.assistant import tools
	roles = set(frappe.get_roles())
	out = []
	for name in frappe.get_all("Workflow", filters={"is_active": 1}, pluck="name"):
		flow = frappe.get_cached_doc("Workflow", name)
		states = sorted({row.state for row in flow.transitions if row.allowed in roles})
		doctype = flow.document_type
		if not states or not frappe.has_permission(doctype, "read"):
			continue
		names = frappe.get_list(doctype, filters=tools._scope(doctype, {flow.workflow_state_field: ("in", states)}), pluck="name", limit_page_length=101)
		if names:
			out.append({"doctype": doctype, "waiting": min(len(names), 100), "more": len(names) > 100, "records": names[:5]})
	return out


def my_day(args):
	user = frappe.session.user
	day = getdate(args.get("date") or nowdate())
	return {"date": str(day), "tasks": _todos(user, day), "events": _events(user, day), "reminders": _reminders(user, day), "notifications": _notifications(user), "approvals": _approvals()}


def _granting(meta, ptype):
	return sorted({row.role for row in meta.permissions if row.get(ptype) and not row.permlevel})


def why_no_access(args):
	me = frappe.session.user
	user = cstr(args.get("user")).strip() or me
	if user != me and "System Manager" not in frappe.get_roles(me):
		return {"error": _("You can only check your own access.")}
	if not frappe.db.exists("User", user):
		return {"error": _("No user {0}.").format(user)}
	doctype = cstr(args.get("doctype")).strip()
	if not doctype or not frappe.db.exists("DocType", doctype):
		return {"error": _("{0} is not a document type on this site.").format(doctype)}
	ptype = args.get("action") or "read"
	if ptype not in PTYPES:
		return {"error": _("Action must be one of: {0}.").format(", ".join(PTYPES))}
	name = cstr(args.get("name")).strip() or None
	if name and not frappe.db.exists(doctype, name):
		return {"error": _("No {0} called {1}.").format(doctype, name)}
	meta = frappe.get_meta(doctype)
	frappe.local.permission_debug_log = []
	allowed = bool(has_permission(doctype, ptype, doc=frappe.get_doc(doctype, name) if name else None, user=user, print_logs=False, debug=True))
	steps = [_text(line, 200) for line in getattr(frappe.local, "permission_debug_log", None) or []][:15]
	frappe.local.permission_debug_log = []
	frappe.local.message_log = []
	roles = [role for role in frappe.get_roles(user) if role not in ("All", "Guest", "Desk User")]
	granting = _granting(meta, ptype)
	links = {df.options for df in meta.fields if df.fieldtype == "Link"} | {doctype}
	restrictions = frappe.get_all("User Permission", filters={"user": user, "allow": ("in", list(links))}, fields=["allow", "for_value", "applicable_for", "apply_to_all_doctypes"], limit_page_length=20)
	restrictions = [row for row in restrictions if row.apply_to_all_doctypes or not row.applicable_for or row.applicable_for == doctype]
	out = {"user": user, "doctype": doctype, "action": ptype, "allowed": allowed, "user_roles": roles, "roles_that_allow_it": granting,
		"user_has_one_of_them": bool(set(roles) & set(granting)), "only_select": ptype == "read" and frappe.only_has_select_perm(doctype, user=user),
		"user_permission_limits": [{"type": row.allow, "only": row.for_value} for row in restrictions], "checks": steps}
	if name:
		owner = frappe.db.get_value(doctype, name, "owner")
		out["user_created_it"] = owner == user
		out["shared_with_user"] = bool(frappe.db.exists("DocShare", {"share_doctype": doctype, "share_name": name, "user": user, "read": 1}))
		extra = extensions.table_filters(doctype, user)
		if extra and allowed:
			out["hidden_by_app_rule"] = not frappe.get_list(doctype, filters=[[doctype, "name", "=", name]] + extra, pluck="name", limit_page_length=1)
	return out
