import inspect
import re
import time

import frappe
from frappe import _
from frappe.permissions import has_permission
from frappe.utils import add_days, cstr, get_datetime, get_fullname, getdate, nowdate, strip_html_tags

from chat_assistant.assistant import extensions

# Older Frappe takes print_logs, Frappe 15 and later take raise_exception: either way the check must not print or throw.
_PERMISSION_ARGS = set(inspect.signature(has_permission).parameters)
QUIET = {"print_logs": False} if "print_logs" in _PERMISSION_ARGS else {"raise_exception": False} if "raise_exception" in _PERMISSION_ARGS else {}

SHOWN = 8
ACTIVITY_TYPES = 80
ACTIVITY_SECONDS = 12
SKIP_ACTIVITY = {"Version", "Comment", "Communication", "Route History", "Email Queue", "AI Question", "Deleted Document", "DocShare", "File", "Prepared Report"}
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
	from chat_assistant.assistant import tools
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
	allowed = bool(has_permission(doctype, ptype, doc=frappe.get_doc(doctype, name) if name else None, user=user, debug=True, **QUIET))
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


def _resolve(text):
	text = cstr(text).strip()
	users = []
	if frappe.db.exists("User", text):
		users = [text]
	else:
		words = [word for word in re.findall(r"[a-z0-9]+", text.lower()) if len(word) > 1]
		if words:
			users = frappe.get_all("User", filters=[["User", "full_name", "like", f"%{word}%"] for word in words] + [["User", "enabled", "=", 1], ["User", "user_type", "=", "System User"]], pluck="name", limit_page_length=6)
	employees = []
	if frappe.db.table_exists("Employee") and frappe.has_permission("Employee", "read"):
		if users:
			employees = frappe.get_list("Employee", filters={"user_id": ("in", users)}, fields=["name", "employee_name", "user_id"], limit_page_length=6)
		if not employees:
			words = [word for word in re.findall(r"[a-z0-9]+", text.lower()) if len(word) > 1]
			if words:
				employees = frappe.get_list("Employee", filters=[["Employee", "employee_name", "like", f"%{word}%"] for word in words], fields=["name", "employee_name", "user_id"], limit_page_length=6)
	people = {}
	for user in users:
		people[user] = {"user": user, "name": get_fullname(user), "employee": None}
	for row in employees:
		key = row.user_id or row.name
		people.setdefault(key, {"user": row.user_id, "name": row.employee_name, "employee": None})["employee"] = row.name
	return list(people.values())


def _created(user, frm, to, stop):
	from chat_assistant.assistant import catalog, tools
	own = set(catalog.own())
	names = [name for name in catalog.parents() if name not in SKIP_ACTIVITY and not name.endswith(" Log") and not frappe.get_meta(name).istable]
	names.sort(key=lambda name: (name not in own, not frappe.get_meta(name).is_submittable, name))
	out = []
	partial = False
	for doctype in names[:ACTIVITY_TYPES]:
		if time.time() > stop:
			partial = True
			break
		if not frappe.has_permission(doctype, "read"):
			continue
		result = tools.tool_aggregate({"doctype": doctype, "measure": "count", "filters": {"owner": user}, "date_field": "creation", "from_date": frm, "to_date": to})
		if not result.get("error") and result.get("value"):
			out.append({"doctype": doctype, "created": result["value"]})
	out.sort(key=lambda row: -row["created"])
	return out[:12], partial or len(names) > ACTIVITY_TYPES


def _edited(user, frm, to):
	rows = frappe.db.sql("SELECT ref_doctype, COUNT(DISTINCT docname) FROM `tabVersion` WHERE owner = %s AND creation BETWEEN %s AND %s GROUP BY ref_doctype ORDER BY COUNT(DISTINCT docname) DESC LIMIT 30",
		(user, f"{frm} 00:00:00", f"{to} 23:59:59"))
	return [{"doctype": doctype, "records_changed": count} for doctype, count in rows if frappe.db.exists("DocType", doctype) and frappe.has_permission(doctype, "read")][:12]


def _tasks(user, frm, to):
	if not frappe.has_permission("ToDo", "read"):
		return None
	count = lambda filters: len(frappe.get_list("ToDo", filters={"allocated_to": user, **filters}, pluck="name", limit_page_length=1000))
	return {"assigned_in_period": count({"creation": ("between", [f"{frm} 00:00:00", f"{to} 23:59:59"])}),
		"closed_in_period": count({"status": "Closed", "modified": ("between", [f"{frm} 00:00:00", f"{to} 23:59:59"])}),
		"open_now": count({"status": "Open"}), "overdue_now": count({"status": "Open", "date": ("<", nowdate())})}


def _employee_records(employee, frm, to, stop):
	from frappe.desk.form.linked_with import get_linked_doctypes
	from chat_assistant.assistant import tools
	out = []
	for doctype, info in list(get_linked_doctypes("Employee").items()):
		if time.time() > stop or len(out) >= 15:
			break
		if info.get("get_parent") or doctype in SKIP_ACTIVITY or doctype.endswith(" Log") or not frappe.db.exists("DocType", doctype) or not frappe.has_permission(doctype, "read"):
			continue
		fields = info.get("fieldname") or []
		for field in (fields if isinstance(fields, list) else [fields])[:2]:
			if info.get("child_doctype"):
				continue
			result = tools.tool_aggregate({"doctype": doctype, "measure": "count", "filters": {field: employee}, "date_field": "creation", "from_date": frm, "to_date": to})
			if not result.get("error") and result.get("value"):
				out.append({"doctype": doctype, "via": field, "records": result["value"]})
	out.sort(key=lambda row: -row["records"])
	return out


def _attendance(employee, frm, to):
	if not frappe.db.table_exists("Attendance") or not frappe.has_permission("Attendance", "read"):
		return None
	rows = frappe.get_list("Attendance", filters={"employee": employee, "docstatus": 1, "attendance_date": ("between", [frm, to])}, fields=["status"], limit_page_length=1000)
	counts = {}
	for row in rows:
		counts[row.status] = counts.get(row.status, 0) + 1
	return counts or None


def person_activity(args):
	from chat_assistant.assistant import tools
	people = _resolve(args.get("person"))
	if not people:
		return {"error": _("No person called {0}.").format(args.get("person")), "hint": "Try match_name."}
	if len(people) > 1:
		return {"error": _("Several people match. Ask which one."), "matches": people}
	person = people[0]
	frm, to = tools._dates({"period": args.get("period") or ("month" if not args.get("from_date") else None), "from_date": args.get("from_date"), "to_date": args.get("to_date")})
	frm, to = frm or str(getdate(nowdate()).replace(day=1)), to or nowdate()
	stop = time.time() + ACTIVITY_SECONDS
	out = {"person": person["name"], "user": person["user"], "employee": person["employee"], "from": frm, "to": to,
		"note": "These are activity counts, not a judgement of quality. Say what they show and that they cover only records the asker can see."}
	if person["user"]:
		out["created"], out["partial"] = _created(person["user"], frm, to, stop)
		out["edited"] = _edited(person["user"], frm, to)
		out["tasks"] = _tasks(person["user"], frm, to)
	if person["employee"]:
		out["employee_records"] = _employee_records(person["employee"], frm, to, stop)
		out["attendance"] = _attendance(person["employee"], frm, to)
	return out
