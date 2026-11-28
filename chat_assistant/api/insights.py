"""The dock's "For you" list, record hints and the morning briefing, plus the AI Watch form's buttons.

Every call works on the caller's own alerts only; AI Insight itself is readable by System Managers alone."""

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, cint, cstr, now_datetime, nowdate

from chat_assistant.assistant import actions, guard, proactive

SHOWN = 30
SNOOZE_HOURS = (1, 4, 24, 72, 168)


def _wake():
	"""Snoozed alerts whose time has come are new again."""
	for name in frappe.get_all("AI Insight", filters={"for_user": frappe.session.user, "status": "Snoozed", "snoozed_until": ("<=", now_datetime())}, pluck="name"):
		frappe.db.set_value("AI Insight", name, {"status": "New", "snoozed_until": None}, update_modified=False)


def _mine(name):
	name = guard.text(name, _("Alert"), 40, required=True)
	row = frappe.db.get_value("AI Insight", name, ["name", "for_user", "status", "title", "reference_doctype", "reference_name", "action", "ask"], as_dict=True)
	if not row or row.for_user != frappe.session.user:
		frappe.throw(_("This alert is not yours."), frappe.PermissionError)
	return row


def _close(name, status, **values):
	frappe.db.set_value("AI Insight", name, {"status": status, "closed_on": now_datetime() if status in ("Dismissed", "Done") else None, **values}, update_modified=False)


@frappe.whitelist()
def count():
	if not frappe.db.table_exists("AI Insight"):
		return {"new": 0, "open": 0}
	_wake()
	user = frappe.session.user
	return {"new": frappe.db.count("AI Insight", {"for_user": user, "status": "New"}), "open": frappe.db.count("AI Insight", {"for_user": user, "status": ("in", ["New", "Seen"])})}


@frappe.whitelist()
def mine():
	"""Open alerts, most important and newest first."""
	if not frappe.db.table_exists("AI Insight"):
		return []
	_wake()
	rows = frappe.get_all("AI Insight", filters={"for_user": frappe.session.user, "status": ("in", ["New", "Seen"])},
		fields=["name", "title", "detail", "severity", "status", "reference_doctype", "reference_name", "action", "ask", "found_on", "watch"], order_by="found_on desc", limit_page_length=SHOWN * 2)
	titles = dict(frappe.get_all("AI Watch", filters={"name": ("in", list({row.watch for row in rows if row.watch}) or [""])}, fields=["name", "title"], as_list=True))
	out = []
	for row in rows:
		row.watch_title = titles.get(row.watch) or _("Alerts")
		# A record the person can no longer open is not shown (its permissions may have changed since it was found).
		if row.reference_doctype and row.reference_name and not (frappe.db.exists(row.reference_doctype, row.reference_name) and frappe.has_permission(row.reference_doctype, "read", doc=row.reference_name)):
			continue
		out.append({**row, "found_on": cstr(row.found_on), "act": row.action if row.action in ("Assign To Me", "Follow-up Task") else None})
	out.sort(key=lambda row: (proactive.SEVERITY.get(row["severity"], 2), row["status"] != "New"))
	return out[:SHOWN]


@frappe.whitelist(methods=["POST"])
def seen(names=None):
	names = frappe.parse_json(names) if isinstance(names, str) else (names or [])
	for name in [cstr(name)[:40] for name in names][:SHOWN * 2]:
		frappe.db.set_value("AI Insight", {"name": name, "for_user": frappe.session.user, "status": "New"}, "status", "Seen", update_modified=False)
	return count()


@frappe.whitelist(methods=["POST"])
def snooze(name, hours=24):
	row = _mine(name)
	hours = cint(hours) if cint(hours) in SNOOZE_HOURS else 24
	_close(row.name, "Snoozed", snoozed_until=add_to_date(now_datetime(), hours=hours))
	return count()


@frappe.whitelist(methods=["POST"])
def dismiss(name):
	_close(_mine(name).name, "Dismissed")
	return count()


@frappe.whitelist(methods=["POST"])
def done(name):
	_close(_mine(name).name, "Done")
	return count()


@frappe.whitelist(methods=["POST"])
def act(name):
	"""The alert's suggested action as the chat's usual confirm card; nothing is saved until the person confirms it."""
	row = _mine(name)
	if not (row.reference_doctype and row.reference_name):
		frappe.throw(_("This alert is not about one record."))
	user = frappe.session.user
	frappe.local.chat_assistant_action = None
	frappe.local.chat_assistant_text = frappe.local.chat_assistant_said = row.title
	if row.action == "Assign To Me":
		result = actions.propose({"action": "assign", "doctype": row.reference_doctype, "name": row.reference_name, "assign_to": user, "comment": row.title[:140]})
	elif row.action == "Follow-up Task":
		result = actions.propose({"action": "create", "doctype": "ToDo", "values": {"description": _("Follow up: {0}").format(row.title)[:140], "allocated_to": user,
			"reference_type": row.reference_doctype, "reference_name": row.reference_name, "date": add_days(nowdate(), 1)}})
	else:
		frappe.throw(_("This alert has no suggested action."))
	card = frappe.local.chat_assistant_action
	if not card:
		return {"answer": cstr(result.get("error")) or _("That cannot be done from here."), "failed": True}
	if row.status == "New":
		frappe.db.set_value("AI Insight", row.name, "status", "Seen", update_modified=False)
	return {"answer": _("Here is the change for {0}. Confirm it to save it.").format(f"[[{row.reference_doctype}/{row.reference_name}|{row.reference_name}]]"), "action": card}


@frappe.whitelist()
def hints(doctype, name):
	"""Plain facts about the record on screen: dates passed, money due, tasks, approvals and open alerts. No AI."""
	doctype, name = guard.text(doctype, _("Document Type"), 140, required=True), guard.text(name, _("Record"), 140, required=True)
	try:
		return proactive.record_hints(doctype, name)
	except Exception:
		frappe.local.message_log = []
		frappe.log_error(title="AI Assistant record hints", message=frappe.get_traceback())
		return []


@frappe.whitelist()
def briefing():
	"""The day at a glance for the first open of the dock each day: tasks, events, approvals and the top alerts."""
	from chat_assistant.assistant import people
	day = people.my_day({})
	tasks = day.get("tasks") or {}
	approvals = sum(row.get("waiting") or 0 for row in day.get("approvals") or [])
	parts = []
	if tasks.get("overdue"):
		parts.append(_("{0} overdue tasks").format(tasks["overdue"]))
	if tasks.get("due_today"):
		parts.append(_("{0} tasks due today").format(tasks["due_today"]))
	if day.get("events"):
		parts.append(_("{0} events").format(len(day["events"])))
	if approvals:
		parts.append(_("{0} waiting for your approval").format(approvals))
	# The dock adds the live count of open alerts itself, so it stays right after one is snoozed or dismissed.
	asks = []
	if tasks.get("open"):
		asks.append(_("What should I do first today?"))
	if approvals:
		asks.append(_("What is waiting for my approval?"))
	return {"date": nowdate(), "summary": parts, "asks": asks[:2], "empty": not parts}



# ---------------------------------------------------------------- AI Watch form

@frappe.whitelist()
def presets():
	frappe.only_for("System Manager")
	return proactive.presets()


@frappe.whitelist(methods=["POST"])
def preview(name):
	"""What the saved watch finds for me right now; nothing is saved."""
	frappe.only_for("System Manager")
	watch = frappe.get_doc("AI Watch", guard.text(name, _("Watch"), 140, required=True))
	try:
		return {"rows": proactive.preview(watch)}
	except Exception as error:
		frappe.local.message_log = []
		return {"rows": [], "error": cstr(error)[:300]}


@frappe.whitelist(methods=["POST"])
def run_now(name):
	frappe.only_for("System Manager")
	return proactive.run_watch(guard.text(name, _("Watch"), 140, required=True))
