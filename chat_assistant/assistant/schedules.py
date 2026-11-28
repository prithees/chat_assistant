import re
import time
from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.utils import cint, cstr, escape_html, get_datetime, get_time, now_datetime

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MAX_OWN = 10
REF = re.compile(r"\[\[([^\]|/]+)/([^\]|]+)\|([^\]]*)\]\]")
TABLE_ROWS = 20


def _month_day(year, month, day):
	last = (datetime(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)).day
	return min(max(1, day), last)


def next_run(doc, after=None):
	after = get_datetime(after or now_datetime())
	at = get_time(doc.at_time or "09:00:00")
	day = after.date()
	for _step in range(400):
		if doc.frequency == "Weekly" and DAYS[day.weekday()] != (doc.weekday or "Monday"):
			day += timedelta(days=1)
			continue
		if doc.frequency == "Monthly" and day.day != _month_day(day.year, day.month, cint(doc.day_of_month) or 1):
			day += timedelta(days=1)
			continue
		when = datetime.combine(day, at)
		if when > after:
			return when
		day += timedelta(days=1)
	return None


def validate_schedule(doc):
	doc.question = re.sub(r"\s+", " ", cstr(doc.question)).strip()
	if not doc.question:
		frappe.throw(_("Write the question."))
	if len(doc.question) > 1000:
		frappe.throw(_("Keep the question under 1000 characters."))
	if doc.frequency == "Monthly" and not 1 <= cint(doc.day_of_month) <= 31:
		frappe.throw(_("Day Of Month must be between 1 and 31."))
	if doc.is_new() and frappe.db.count("AI Schedule", {"owner": frappe.session.user, "enabled": 1}) >= MAX_OWN:
		frappe.throw(_("You already have {0} scheduled questions. Turn one off first.").format(MAX_OWN))
	before = doc.get_doc_before_save() if not doc.is_new() else None
	changed = not before or any(cstr(before.get(field)) != cstr(doc.get(field)) for field in ("frequency", "weekday", "day_of_month", "at_time", "enabled"))
	if doc.enabled and (changed or not doc.next_run):
		doc.next_run = next_run(doc)
	if not doc.enabled:
		doc.next_run = None


def run_due():
	if not frappe.db.table_exists("AI Schedule"):
		return
	for name in frappe.get_all("AI Schedule", filters={"enabled": 1, "next_run": ("<=", now_datetime())}, pluck="name", limit_page_length=50):
		frappe.enqueue("chat_assistant.assistant.schedules.run_one", queue="long", timeout=300, job_id=f"chat-assistant-schedule-{name}", deduplicate=True, name=name)


def html(answer, table=None):
	out, items = [], []
	for raw in cstr(answer).split("\n"):
		line = raw.strip()
		if not line:
			continue
		body = escape_html(line[2:] if line.startswith(("- ", "• ")) else line)
		body = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", body)
		body = REF.sub(lambda match: f'<a href="/app/{frappe.scrub(match.group(1).strip()).replace("_", "-")}/{match.group(2).strip()}">{match.group(3).strip() or match.group(2).strip()}</a>', body)
		if line.startswith(("- ", "• ")):
			items.append(f"<li>{body}</li>")
			continue
		if items:
			out.append("<ul>" + "".join(items) + "</ul>")
			items = []
		out.append(f"<p>{body}</p>")
	if items:
		out.append("<ul>" + "".join(items) + "</ul>")
	if table and table.get("rows"):
		columns = table["columns"]
		head = "".join(f"<th>{escape_html(cstr(column).replace('_', ' ').capitalize())}</th>" for column in columns)
		rows = "".join("<tr>" + "".join(f"<td>{escape_html(cstr(row.get(column)))}</td>" for column in columns) + "</tr>" for row in table["rows"][:TABLE_ROWS])
		out.append(f'<table border="1" cellpadding="4" style="border-collapse:collapse"><tr>{head}</tr>{rows}</table>')
		if table.get("total", 0) > TABLE_ROWS:
			out.append("<p>" + escape_html(_("First {0} of {1} rows.").format(TABLE_ROWS, table["total"])) + "</p>")
	return "".join(out)


def run_one(name):
	from chat_assistant.api import chat
	from chat_assistant.assistant import guard, provider
	doc = frappe.get_doc("AI Schedule", name)
	if not doc.enabled or not doc.next_run or get_datetime(doc.next_run) > now_datetime():
		return
	if not frappe.db.get_value("User", doc.owner, "enabled"):
		frappe.db.set_value("AI Schedule", name, {"enabled": 0, "next_run": None})
		return
	if provider.key() and provider.down():
		return
	keep = frappe.session.user
	try:
		frappe.set_user(doc.owner)
		guard.start(guard.JOB_DEADLINE)
		chat._reset()
		frappe.local.chat_assistant_unattended = True
		reply = chat._think(doc.question, [], chat._me(), None, time.time())
	finally:
		frappe.local.chat_assistant_unattended = False
		frappe.set_user(keep)
	if reply.get("status") == "failed" and provider.quota_until():
		return
	answer = cstr(reply.get("answer"))
	frappe.db.set_value("AI Schedule", name, {"last_run": now_datetime(), "last_answer": answer[:5000], "last_question": reply.get("log"), "next_run": next_run(doc)}, update_modified=False)
	frappe.get_doc({"doctype": "Notification Log", "for_user": doc.owner, "type": "Alert", "document_type": "AI Schedule", "document_name": name,
		"subject": f"{provider.name()}: {doc.question}"[:140], "email_content": html(answer, reply.get("table"))}).insert(ignore_permissions=True)
	frappe.db.commit()


def propose(args):
	from chat_assistant.assistant import actions
	if getattr(frappe.local, "chat_assistant_unattended", False):
		return {"error": _("A scheduled question cannot set up another one.")}
	if not frappe.has_permission("AI Schedule", "create"):
		return {"error": _("You cannot schedule questions.")}
	question = re.sub(r"\s+", " ", cstr(args.get("question"))).strip()
	frequency = args.get("frequency") or "Daily"
	if not question:
		return {"error": _("Give the question to ask on schedule.")}
	if frequency not in ("Daily", "Weekly", "Monthly"):
		return {"error": _("Frequency must be Daily, Weekly or Monthly.")}
	raw = cstr(args.get("time") or "09:00").strip()
	try:
		at = get_time(raw).strftime("%H:%M:%S")
	except Exception:
		return {"error": _("Give the time as HH:MM, for example 09:00.")}
	weekday = cstr(args.get("weekday") or "Monday").capitalize()
	if frequency == "Weekly" and weekday not in DAYS:
		return {"error": _("Day must be one of: {0}.").format(", ".join(DAYS))}
	day = cint(args.get("day_of_month") or 1)
	if frequency == "Monthly" and not 1 <= day <= 31:
		return {"error": _("Day of month must be between 1 and 31.")}
	values = {"question": question, "frequency": frequency, "at_time": at, "weekday": weekday if frequency == "Weekly" else None, "day_of_month": day if frequency == "Monthly" else None}
	when = next_run(frappe._dict(values))
	return actions.keep({"action": "schedule", "doctype": "AI Schedule", "name": None, "values": values, "first": str(when) if when else None})


def create(values):
	doc = frappe.get_doc({"doctype": "AI Schedule", "enabled": 1, **{key: value for key, value in values.items() if value is not None}})
	doc.insert()
	return doc.name
