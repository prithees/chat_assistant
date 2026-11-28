"""Proactive alerts. AI Watch records look through the site on a schedule and leave AI Insight rows for the right
people, which the assistant's dock shows under "For you". No AI is called, so they cost nothing to run.

Everything here works on any Frappe site. ERPNext, HRMS or any custom app only add ready-made presets, and an app
can plug in its own checks and record hints through hooks:

	chat_assistant_detectors = {"rentals_due": "my_app.alerts.rentals_due"}   # fn(watch, user) -> [{"doctype", "name", "title", "detail"}]
	chat_assistant_watch_presets = ["my_app.alerts.presets"]                    # fn() -> [{"key", "label", "about", "values": {AI Watch fields}}]
	chat_assistant_record_hints = ["my_app.alerts.hints"]                       # fn(doc, user) -> [{"text", "level", "ask"}]

Each check runs as the person it is for, so nobody is told about a record they cannot open.
"""

import json
import re
from contextlib import contextmanager
from datetime import datetime

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, cint, cstr, date_diff, flt, fmt_money, get_datetime, get_time, getdate, now_datetime, nowdate, strip_html_tags

from chat_assistant.assistant import catalog, extensions, guard, sql

OPEN = ("New", "Seen", "Snoozed")
PER_WATCH = 25  # alerts one watch gives one person per run
PER_DAY = 40  # new alerts one person may get a day, from every watch together
RECIPIENTS = 300
RECORD_PEOPLE = 200  # records whose owners or assignees are looked at in one run
SEVERITY = {"Urgent": 0, "Warning": 1, "Info": 2}
FIELD = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
DATE_TYPES = ("Date", "Datetime")
EVERYONE = {"All", "Desk User"}
PER_RECORD = ("Records", "New Duplicates")
# Field names that mean "by this date" on any doctype, ERPNext's or a custom app's.
DUE_FIELDS = ("due_date", "delivery_date", "schedule_date", "expected_delivery_date", "expected_end_date", "exp_end_date", "end_date", "valid_till",
	"expiry_date", "return_date", "to_date", "completion_date", "deadline", "date")
DONE = {"completed", "closed", "cancelled", "canceled", "paid", "delivered", "received", "converted", "lost", "rejected", "resolved", "done", "return",
	"credit note issued", "debit note issued", "stopped", "expired", "replied", "archived", "inactive", "disabled"}


# ---------------------------------------------------------------- helpers

@contextmanager
def as_user(user):
	"""Run a check as one person, so permissions, user permissions and permission query hooks all apply."""
	keep = frappe.session.user
	frappe.set_user(user)
	try:
		yield
	finally:
		frappe.set_user(keep)


def _filters(watch):
	text = cstr(watch.get("filters")).strip()
	if not text:
		return []
	value = json.loads(text)
	if isinstance(value, dict):
		return [[key, *item] if isinstance(item, (list, tuple)) else [key, "=", item] for key, item in value.items()]
	return [list(row) for row in value]


def _scope(doctype, filters, user):
	return [list(row) for row in filters] + extensions.table_filters(doctype, user)


def _has_fields(doctype, fields):
	if not frappe.db.exists("DocType", doctype):
		return False
	meta = frappe.get_meta(doctype)
	return all(field in ("name", "owner", "creation", "modified", "docstatus") or meta.get_field(field) for field in fields)


def _label(doctype, field):
	return {"creation": _("Created On"), "modified": _("Last Updated")}.get(field) or _(frappe.get_meta(doctype).get_label(field) or field)


def _who(doctype, row):
	"""'Sales Invoice ACC-0001 (Grant Plastics)': the record and its readable title."""
	title_field = catalog.title_field(doctype)
	title = cstr(row.get(title_field)).strip() if title_field else ""
	return f"{_(doctype)} {row['name']}" + (f" ({title})" if title and title != row["name"] else "")


def fill(template, row, days_late=None):
	values = {**{key: cstr(value) for key, value in dict(row).items() if not isinstance(value, (list, dict))}, "days_late": cstr(days_late if days_late is not None else "")}
	return FIELD.sub(lambda match: values.get(match.group(1), match.group(0)), cstr(template))


def _message_fields(watch, meta):
	return [name for name in FIELD.findall(cstr(watch.get("message"))) if meta.get_field(name) and name not in ("name", "days_late")]


def _ask(doctype, name):
	return _("Tell me about {0} {1}: what is pending and what should I do next?").format(_(doctype), name)


def recipients(watch):
	users = {row.user for row in watch.get("users") or [] if row.user}
	roles = {row.role for row in watch.get("roles") or [] if row.role}
	filters = {"enabled": 1, "user_type": "System User", "name": ("not in", ["Guest"])}
	if roles & EVERYONE:
		users |= set(frappe.get_all("User", filters=filters, pluck="name", limit_page_length=RECIPIENTS))
	elif roles:
		users |= set(frappe.get_all("Has Role", filters={"role": ("in", list(roles)), "parenttype": "User"}, pluck="parent", limit_page_length=0))
	if not users:
		return []
	return sorted(frappe.get_all("User", filters={**filters, "name": ("in", list(users))}, pluck="name", limit_page_length=RECIPIENTS))


# ---------------------------------------------------------------- detectors (each runs as the person, and gives plain rows)

def _records(watch, user, limit=PER_WATCH):
	doctype = watch.reference_doctype
	meta = frappe.get_meta(doctype)
	field = cstr(watch.date_field).strip()
	filters = _filters(watch)
	if field:
		filters += [[field, "is", "set"], [field, "<", add_days(nowdate(), -cint(watch.days))]]
	title_field = catalog.title_field(doctype)
	fields = list(dict.fromkeys(["name", "owner", "_assign"] + ([title_field] if title_field else []) + ([field] if field else []) + _message_fields(watch, meta)))
	order = f"`tab{doctype}`.`{field or 'modified'}` asc"
	rows = frappe.get_list(doctype, filters=_scope(doctype, filters, user), fields=fields, order_by=order, limit_page_length=limit)
	out = []
	for row in rows:
		late = date_diff(nowdate(), getdate(row.get(field))) if field and row.get(field) else None
		title = _who(doctype, row) + (" · " + _("{0} days past {1}").format(late, _label(doctype, field)) if late is not None else "")
		out.append({"doctype": doctype, "name": row.name, "title": title, "detail": fill(watch.message, row, late) if watch.message else "",
			"owner": row.get("owner"), "assigned": row.get("_assign")})
	return out


def _count(doctype, filters, field, day, user):
	from chat_assistant.assistant import tools
	rows = frappe.get_list(doctype, filters=_scope(doctype, filters + [[field, "between", [day, day]]], user), fields=[tools._aggregate("count", "name")], limit_page_length=1)
	return cint(rows[0].value) if rows else 0


def _unusual(watch, user):
	doctype = watch.reference_doctype
	field = cstr(watch.date_field).strip() or "creation"
	day = add_days(nowdate(), -1)
	filters = _filters(watch)
	now = _count(doctype, filters, field, day, user)
	before = [_count(doctype, filters, field, add_days(day, -7 * week), user) for week in range(1, 5)]
	usual = sum(before) / len(before)
	if max(now, usual) < 3:
		return []
	change = round((now - usual) / usual * 100) if usual else 100
	if abs(change) < max(5, cint(watch.percent) or 40):
		return []
	weekday = _(getdate(day).strftime("%A"))
	title = _("{0}: {1} yesterday, a usual {2} has about {3} ({4}%)").format(_(doctype), now, weekday, round(usual), f"{change:+d}")
	return [{"doctype": None, "name": None, "key": str(day), "title": title, "detail": fill(watch.message, {"count": now, "usual": round(usual)}) if watch.message else "",
		"ask": _("Why were there {0} {1} records yesterday when a usual {2} has about {3}?").format(now, _(doctype), weekday, round(usual))}]


def _duplicates(watch, user):
	doctype = watch.reference_doctype
	fields = [field.strip() for field in cstr(watch.duplicate_fields).split(",") if field.strip()]
	title_field = catalog.title_field(doctype)
	since = add_to_date(now_datetime(), days=-1)
	new = frappe.get_list(doctype, filters=_scope(doctype, _filters(watch) + [["creation", ">=", since]], user),
		fields=list(dict.fromkeys(["name", "owner", "_assign"] + ([title_field] if title_field else []) + fields)), order_by="creation desc", limit_page_length=50)
	out = []
	for row in new:
		for field in fields:
			value = cstr(row.get(field)).strip()
			if not value:
				continue
			older = frappe.get_list(doctype, filters=_scope(doctype, [[field, "=", value], ["name", "!=", row.name], ["creation", "<", since]], user), pluck="name", limit_page_length=3)
			if older:
				out.append({"doctype": doctype, "name": row.name, "key": field, "owner": row.get("owner"), "assigned": row.get("_assign"),
					"title": _("{0} repeats {1} {2} of {3}").format(_who(doctype, row), _label(doctype, field), value, ", ".join(older)),
					"ask": _("Is {0} {1} a duplicate of {2}?").format(_(doctype), row.name, ", ".join(older))})
				break
		if len(out) >= PER_WATCH:
			break
	return out


def _tasks(watch, user):
	if not frappe.has_permission("ToDo", "read"):
		return []
	rows = frappe.get_list("ToDo", filters={"allocated_to": user, "status": "Open", "date": ("<", add_days(nowdate(), -cint(watch.days)))},
		fields=["name", "description", "reference_type", "reference_name", "date"], order_by="date asc", limit_page_length=PER_WATCH)
	out = []
	for row in rows:
		about = re.sub(r"\s+", " ", strip_html_tags(cstr(row.description))).strip()[:90] or _("a task")
		late = date_diff(nowdate(), getdate(row.date))
		linked = row.reference_type and row.reference_name and frappe.db.exists(row.reference_type, row.reference_name)
		out.append({"doctype": row.reference_type if linked else "ToDo", "name": row.reference_name if linked else row.name, "key": row.name,
			"title": _("Your task is {0} days overdue: {1}").format(late, about), "ask": _("What is pending on my task: {0}?").format(about)})
	return out


def _approvals(watch, user):
	cutoff = add_days(now_datetime(), -cint(watch.days))
	roles = set(frappe.get_roles(user))
	out = []
	for name in frappe.get_all("Workflow", filters={"is_active": 1}, pluck="name"):
		flow = frappe.get_cached_doc("Workflow", name)
		states = sorted({row.state for row in flow.transitions if row.allowed in roles})
		doctype = flow.document_type
		if not states or not frappe.has_permission(doctype, "read"):
			continue
		field = flow.workflow_state_field or "workflow_state"
		title_field = catalog.title_field(doctype)
		rows = frappe.get_list(doctype, filters=_scope(doctype, [[field, "in", states], ["modified", "<", cutoff]], user),
			fields=list(dict.fromkeys(["name", "modified", field] + ([title_field] if title_field else []))), order_by="modified asc", limit_page_length=PER_WATCH)
		for row in rows:
			waited = date_diff(nowdate(), getdate(row.modified))
			out.append({"doctype": doctype, "name": row.name, "key": cstr(row.get(field)),
				"title": _("{0} waits for you ({1})").format(_who(doctype, row), _(cstr(row.get(field)))) + (" · " + _("{0} days").format(waited) if waited else ""),
				"ask": _("What do I need to decide on {0} {1}?").format(_(doctype), row.name)})
	return out[:PER_WATCH]


def _rows_of(watch, rows):
	doctype = watch.reference_doctype or None
	out = []
	for row in rows[:PER_WATCH]:
		row = dict(row)
		name = cstr(row.get("name")).strip() or None
		known = doctype and name and frappe.db.exists(doctype, name)
		out.append({"doctype": doctype if known else None, "name": name if known else None, "key": None if known else cstr(name or json.dumps(row, default=str))[:60],
			"title": (_who(doctype, {**row, "name": name}) if known else cstr(row.get("title") or name or _("Something needs a look"))),
			"detail": fill(watch.message, row) if watch.message else ""})
	return out


def _query(watch, user):
	rows, _used = sql.run(cstr(watch.query).replace("{user}", frappe.db.escape(user)), user, limit=PER_WATCH)
	return _rows_of(watch, rows)


def _tool(watch, user):
	from chat_assistant.assistant import custom
	frappe.local.chat_assistant_table = None
	result = custom.run(watch.ai_tool, {})
	if result.get("error"):
		raise frappe.ValidationError(result["error"])
	rows = ((getattr(frappe.local, "chat_assistant_table", None) or {}).get("rows")) or result.get("rows") or []
	frappe.local.chat_assistant_table = None
	return _rows_of(watch, rows)


def _app(watch, user):
	paths = (frappe.get_hooks("chat_assistant_detectors") or {}).get(cstr(watch.app_detector).strip()) or []
	if not paths:
		raise frappe.ValidationError(_("No app registered the detector {0}.").format(watch.app_detector))
	rows = frappe.get_attr(paths[-1])(watch, user) or []
	return [{"doctype": row.get("doctype"), "name": row.get("name"), "key": row.get("key"), "title": cstr(row.get("title"))[:140] or _("Something needs a look"),
		"detail": cstr(row.get("detail")), "ask": row.get("ask")} for row in rows[:PER_WATCH] if isinstance(row, dict)]


DETECTORS = {"Records": _records, "Unusual Daily Count": _unusual, "New Duplicates": _duplicates, "My Overdue Tasks": _tasks,
	"Waiting For My Approval": _approvals, "Query": _query, "AI Tool": _tool, "App Detector": _app}


def detect(watch, user):
	"""What one watch finds for one person, as that person."""
	with as_user(user):
		return DETECTORS[watch.detector](watch, user)


def _by_people(watch):
	"""Records-style watches can also tell each record's owner or assignees, when they may open that record."""
	people = {}
	rows = _records(watch, "Administrator", RECORD_PEOPLE) if watch.detector == "Records" else _duplicates(watch, "Administrator")
	enabled = {}
	for row in rows:
		names = []
		if watch.notify_owner and row.get("owner"):
			names.append(row["owner"])
		if watch.notify_assigned and row.get("assigned"):
			try:
				names += json.loads(row["assigned"]) or []
			except ValueError:
				pass
		for user in dict.fromkeys(names):
			if user not in enabled:
				enabled[user] = bool(frappe.db.get_value("User", {"name": user, "enabled": 1, "user_type": "System User"}))
			if enabled[user] and frappe.has_permission(row["doctype"], "read", doc=row["name"], user=user):
				people.setdefault(user, []).append(row)
	return people


# ---------------------------------------------------------------- saving what was found

def _fingerprint(watch, row):
	return "|".join([watch.name, cstr(row.get("doctype")), cstr(row.get("name")), cstr(row.get("key"))])[:140]


def sync(watch, user, rows):
	"""Keep one live alert per thing found: new ones are added, ones still there are refreshed, ones gone are cleared.
	A dismissed alert never comes back for the same thing; one marked done comes back only if the thing clears and returns."""
	found = {}
	for row in rows:
		found.setdefault(_fingerprint(watch, row), row)
		if len(found) >= PER_WATCH:
			break
	latest = {}
	for row in frappe.get_all("AI Insight", filters={"watch": watch.name, "for_user": user, "fingerprint": ("in", list(found) or [""])},
			fields=["name", "fingerprint", "status"], order_by="creation desc"):
		latest.setdefault(row.fingerprint, row)
	now = now_datetime()
	today = frappe.db.count("AI Insight", {"for_user": user, "creation": (">=", nowdate())})
	made = 0
	for key, row in found.items():
		old = latest.get(key)
		values = {"title": cstr(row["title"])[:140], "detail": cstr(row.get("detail"))[:2000] or None, "last_found_on": now}
		if old and old.status in OPEN:
			frappe.db.set_value("AI Insight", old.name, values, update_modified=False)
			continue
		if old and old.status in ("Dismissed", "Done"):
			continue
		if today >= PER_DAY:
			break
		frappe.get_doc({"doctype": "AI Insight", "for_user": user, "watch": watch.name, "status": "New", "severity": watch.severity or "Warning",
			"reference_doctype": row.get("doctype"), "reference_name": row.get("name"), "fingerprint": key, "found_on": now,
			"ask": row.get("ask") or (_ask(row["doctype"], row["name"]) if row.get("doctype") and row.get("name") else None),
			"action": watch.action if row.get("doctype") and row.get("name") else "None", **values}).insert(ignore_permissions=True)
		today += 1
		made += 1
	gone = {"watch": watch.name, "for_user": user, "fingerprint": ("not in", list(found) or [""])}
	for name in frappe.get_all("AI Insight", filters={**gone, "status": ("in", OPEN)}, pluck="name"):
		frappe.db.set_value("AI Insight", name, {"status": "Cleared", "closed_on": now}, update_modified=False)
	# A handled thing that has cleared may alert again if it comes back.
	for row in frappe.get_all("AI Insight", filters={**gone, "status": "Done", "fingerprint": ("not like", "%|closed")}, fields=["name", "fingerprint"]):
		frappe.db.set_value("AI Insight", row.name, "fingerprint", (row.fingerprint[:132] + "|closed"), update_modified=False)
	if made:
		frappe.publish_realtime("chat_assistant_insights", {"new": made}, user=user, after_commit=True)
	return len(found)


# ---------------------------------------------------------------- running

def next_run(watch, after=None):
	after = get_datetime(after or now_datetime())
	if watch.frequency == "15 Minutes":
		return add_to_date(after, minutes=15)
	if watch.frequency == "Day":
		when = datetime.combine(getdate(after), get_time(watch.at_time or "08:00:00"))
		return when if when > after else add_to_date(when, days=1)
	return add_to_date(after, hours=1)


def run_watch(name):
	"""Run one watch for everyone it tells. A problem with one person or the whole watch is noted on the watch, never raised."""
	watch = frappe.get_doc("AI Watch", name)
	keep = frappe.session.user
	found, problems = 0, []
	try:
		people = {user: None for user in recipients(watch)}
		for user in list(people):
			try:
				people[user] = detect(watch, user)
			except Exception as error:
				frappe.local.message_log = []
				problems.append(f"{user}: {strip_html_tags(cstr(error))[:200]}")
		if watch.detector in PER_RECORD and (watch.notify_owner or watch.notify_assigned):
			with as_user("Administrator"):
				for user, rows in _by_people(watch).items():
					known = {(row.get("doctype"), row.get("name")) for row in people.get(user) or []}
					people[user] = (people.get(user) or []) + [row for row in rows if (row["doctype"], row["name"]) not in known]
		for user, rows in people.items():
			if rows is not None:
				found += sync(watch, user, rows)
	except Exception as error:
		frappe.local.message_log = []
		problems.append(strip_html_tags(cstr(error))[:300])
		frappe.log_error(title=f"AI Watch {watch.name}", message=frappe.get_traceback())
	finally:
		frappe.set_user(keep)
	frappe.db.set_value("AI Watch", name, {"last_run": now_datetime(), "next_run": next_run(watch), "last_found": found,
		"last_error": "\n".join(problems)[:1000] or None}, update_modified=False)
	return {"found": found, "problems": problems}


def run_due():
	"""Scheduler, every 15 minutes: each due watch runs in its own background job, so a slow one holds up nothing."""
	if not frappe.db.table_exists("AI Watch"):
		return
	now = now_datetime()
	for row in frappe.get_all("AI Watch", filters={"enabled": 1}, fields=["name", "next_run", "frequency", "at_time"]):
		if row.next_run and get_datetime(row.next_run) > now:
			continue
		frappe.db.set_value("AI Watch", row.name, "next_run", next_run(row, now), update_modified=False)
		frappe.enqueue("chat_assistant.assistant.proactive.run_watch", queue="long", timeout=600, name=row.name, job_id=f"chat-assistant-watch-{row.name}", deduplicate=True)
	frappe.db.commit()


def preview(watch, user=None):
	"""What a watch would find for one person right now, without saving anything."""
	user = user or frappe.session.user
	rows = detect(watch, user)
	return [{"title": row["title"], "detail": row.get("detail"), "doctype": row.get("doctype"), "name": row.get("name")} for row in rows]


# ---------------------------------------------------------------- checking a watch before it is saved

def validate_watch(doc):
	detector = doc.detector
	if detector not in DETECTORS:
		frappe.throw(_("Pick what to look for."))
	if detector in ("Records", "Unusual Daily Count", "New Duplicates") and not doc.reference_doctype:
		frappe.throw(_("Pick the Document Type to look through."))
	if doc.reference_doctype:
		meta = frappe.get_meta(doc.reference_doctype)
		if meta.istable or meta.issingle or meta.is_virtual:
			frappe.throw(_("{0} cannot be watched; pick its parent document type.").format(doc.reference_doctype))
	if cstr(doc.filters).strip():
		try:
			filters = _filters(doc)
			frappe.get_list(doc.reference_doctype, filters=filters, fields=["name"], limit_page_length=1)
		except Exception as error:
			frappe.local.message_log = []
			frappe.throw(_("The filters are not valid: {0}").format(strip_html_tags(cstr(error))[:300]))
	field = cstr(doc.date_field).strip()
	if field and doc.reference_doctype:
		df = frappe.get_meta(doc.reference_doctype).get_field(field)
		if field not in ("creation", "modified") and not (df and df.fieldtype in DATE_TYPES):
			frappe.throw(_("{0} is not a date field of {1}.").format(field, doc.reference_doctype))
	if detector == "New Duplicates":
		fields = [name.strip() for name in cstr(doc.duplicate_fields).split(",") if name.strip()]
		missing = [name for name in fields if not frappe.get_meta(doc.reference_doctype).get_field(name)]
		if not fields or missing:
			frappe.throw(_("Give the fields that must not repeat, as field names of {0}.").format(doc.reference_doctype) + (f" ({', '.join(missing)})" if missing else ""))
	if detector == "Query":
		try:
			sql.run(cstr(doc.query).replace("{user}", frappe.db.escape(frappe.session.user)), frappe.session.user, limit=1)
		except sql.Refused as error:
			frappe.throw(_("The query cannot run: {0}").format(error))
	if detector == "AI Tool" and not (doc.ai_tool and frappe.db.exists("AI Tool", doc.ai_tool)):
		frappe.throw(_("Pick the AI Tool to run."))
	if detector == "App Detector" and not (frappe.get_hooks("chat_assistant_detectors") or {}).get(cstr(doc.app_detector).strip()):
		known = ", ".join(sorted(frappe.get_hooks("chat_assistant_detectors") or {})) or _("none")
		frappe.throw(_("No installed app has a detector called {0}. Known: {1}.").format(doc.app_detector, known))
	people = doc.get("users") or doc.get("roles") or (detector in PER_RECORD and (doc.notify_owner or doc.notify_assigned))
	if doc.enabled and not people:
		frappe.throw(_("Say who is told: pick users or roles."))
	if doc.is_new() or doc.has_value_changed("frequency") or doc.has_value_changed("at_time") or doc.has_value_changed("enabled") or not doc.next_run:
		# Run soon after it is switched on or changed; daily ones wait for their time.
		doc.next_run = now_datetime() if doc.frequency != "Day" else next_run(doc)


# ---------------------------------------------------------------- ready-made watches

def _status_in(doctype, wanted):
	df = frappe.get_meta(doctype).get_field("status")
	options = [row for row in cstr(df.options if df else "").split("\n") if row]
	return [row for row in wanted if row in options]


def _roles(*names):
	return [{"role": name} for name in names if frappe.db.exists("Role", name)][:3] or [{"role": "System Manager"}]


def presets():
	"""Watches ready to use on this site: only those whose document types and fields exist here, plus those other apps offer."""
	out = []

	def add(key, label, about, values, needs):
		if all(_has_fields(doctype, fields) for doctype, fields in needs):
			out.append({"key": key, "label": label, "about": about, "values": values})

	desk = _roles("Desk User") if frappe.db.exists("Role", "Desk User") else [{"role": "All"}]
	add("my_tasks", _("My overdue tasks"), _("Each person's own tasks past their date."),
		{"title": _("Overdue tasks"), "detector": "My Overdue Tasks", "days": 0, "frequency": "Day", "severity": "Warning", "action": "None", "roles": desk}, [("ToDo", ["date"])])
	if frappe.db.exists("Workflow", {"is_active": 1}):
		add("approvals", _("Approvals waiting for me"), _("Records in a workflow state each person can act on, waiting more than a day."),
			{"title": _("Approvals waiting"), "detector": "Waiting For My Approval", "days": 1, "frequency": "Hour", "severity": "Urgent", "action": "None", "roles": desk}, [])
	for doctype, party, label in (("Sales Invoice", "customer_name", _("Overdue sales invoices")), ("Purchase Invoice", "supplier_name", _("Overdue purchase invoices"))):
		add(doctype.lower().replace(" ", "_") + "_overdue", label, _("Submitted invoices with money still due after their due date."),
			{"title": label, "detector": "Records", "reference_doctype": doctype, "filters": json.dumps([["docstatus", "=", 1], ["outstanding_amount", ">", 0]]),
				"date_field": "due_date", "days": 0, "frequency": "Day", "severity": "Urgent", "notify_owner": 1, "action": "Assign To Me",
				"message": "{" + party + "} still owes {outstanding_amount}, due {due_date}.", "roles": _roles("Accounts Manager", "Accounts User")},
			[(doctype, ["due_date", "outstanding_amount", party])])
	for doctype, field, done, label in (("Purchase Order", "schedule_date", "per_received", _("Purchase orders past their delivery date")),
			("Sales Order", "delivery_date", "per_delivered", _("Sales orders past their delivery date"))):
		add(doctype.lower().replace(" ", "_") + "_late", label, _("Submitted orders not fully delivered after their date."),
			{"title": label, "detector": "Records", "reference_doctype": doctype, "filters": json.dumps([["docstatus", "=", 1], [done, "<", 100], ["status", "not in", ["Closed", "Completed", "On Hold"]]]),
				"date_field": field, "days": 0, "frequency": "Day", "severity": "Warning", "notify_owner": 1, "action": "Assign To Me",
				"roles": _roles("Purchase Manager", "Purchase User") if doctype == "Purchase Order" else _roles("Sales Manager", "Sales User")}, [(doctype, [field, done, "status"])])
	if _has_fields("Lead", ["status"]):
		waiting = _status_in("Lead", ["Lead", "Open", "Replied", "Interested", "Follow-Up"])
		if waiting:
			add("leads_waiting", _("Leads not followed up"), _("Open leads nobody touched for 3 days, to whoever owns them."),
				{"title": _("Leads not followed up"), "detector": "Records", "reference_doctype": "Lead", "filters": json.dumps([["status", "in", waiting]]),
					"date_field": "modified", "days": 3, "frequency": "Day", "severity": "Warning", "notify_owner": 1, "notify_assigned": 1, "action": "Follow-up Task",
					"roles": _roles("Sales Manager")}, [("Lead", ["status"])])
	for doctype, field, status, label in (("Issue", "modified", ["Open"], _("Issues waiting for a reply")), ("Project", "expected_end_date", ["Open"], _("Projects past their end date")),
			("Task", "exp_end_date", ["Open", "Working", "Pending Review", "Overdue"], _("Tasks past their end date"))):
		if _has_fields(doctype, [field, "status"]) and _status_in(doctype, status):
			add(doctype.lower() + "_late", label, _("Open records past their date, to whoever owns or is assigned them."),
				{"title": label, "detector": "Records", "reference_doctype": doctype, "filters": json.dumps([["status", "in", _status_in(doctype, status)]]),
					"date_field": field, "days": 2 if field == "modified" else 0, "frequency": "Day", "severity": "Warning", "notify_owner": 1, "notify_assigned": 1,
					"action": "Assign To Me", "roles": _roles("Projects Manager", "Support Team")}, [(doctype, [field, "status"])])
	for doctype, fields in (("Customer", ["mobile_no", "email_id"]), ("Supplier", ["mobile_no", "email_id"]), ("Lead", ["mobile_no", "email_id"]), ("Contact", ["mobile_no", "email_id"])):
		have = [field for field in fields if _has_fields(doctype, [field])]
		if have:
			add(doctype.lower() + "_duplicates", _("New {0} that repeat another").format(_(doctype)), _("Added in the last day with the same mobile or email as an older one."),
				{"title": _("Possible duplicate {0}").format(_(doctype)), "detector": "New Duplicates", "reference_doctype": doctype, "duplicate_fields": ", ".join(have),
					"frequency": "Day", "severity": "Info", "notify_owner": 1, "action": "None", "roles": _roles("System Manager")}, [(doctype, have)])
	for doctype, field in (("Sales Order", "transaction_date"), ("Sales Invoice", "posting_date"), ("Lead", "creation")):
		if _has_fields(doctype, [field]):
			add(doctype.lower().replace(" ", "_") + "_unusual", _("Unusual number of {0}").format(_(doctype)), _("Yesterday's count far from a usual day of the same weekday."),
				{"title": _("Unusual number of {0}").format(_(doctype)), "detector": "Unusual Daily Count", "reference_doctype": doctype, "date_field": field, "percent": 40,
					"filters": json.dumps([["docstatus", "<", 2]]) if frappe.get_meta(doctype).is_submittable else "", "frequency": "Day", "severity": "Info", "action": "None",
					"roles": _roles("Sales Manager", "System Manager")}, [(doctype, [field])])
	add("documents_review", _("Company documents due for review"), _("Official company documents past their review date, so answers stop quoting old rules."),
		{"title": _("Documents due for review"), "detector": "Records", "reference_doctype": "AI Document", "filters": json.dumps([["enabled", "=", 1], ["status", "=", "Official"]]),
			"date_field": "review_on", "days": 0, "frequency": "Day", "severity": "Info", "action": "None", "message": "{title} was due for review on {review_on}.",
			"roles": _roles("System Manager")}, [("AI Document", ["review_on", "status"])])
	for path in frappe.get_hooks("chat_assistant_watch_presets") or []:
		for row in extensions._call(path) or []:
			if isinstance(row, dict) and row.get("key") and isinstance(row.get("values"), dict):
				out.append({"key": cstr(row["key"]), "label": cstr(row.get("label") or row["key"]), "about": cstr(row.get("about")), "values": row["values"]})
	return out


# ---------------------------------------------------------------- record hints (shown when someone opens a record; no AI)

def _money(doc, value):
	return fmt_money(value, currency=doc.get("currency") or frappe.db.get_default("currency"))


def record_hints(doctype, name):
	user = frappe.session.user
	if not frappe.db.exists("DocType", doctype) or not frappe.db.exists(doctype, name) or not frappe.has_permission(doctype, "read", doc=name):
		return []
	doc = frappe.get_doc(doctype, name)
	meta = doc.meta
	seen = guard.allowed_fields(doctype)
	hints = []
	for row in frappe.get_all("AI Insight", filters={"for_user": user, "reference_doctype": doctype, "reference_name": name, "status": ("in", ["New", "Seen"])},
			fields=["name", "title", "severity", "ask"], order_by="creation desc", limit_page_length=3):
		hints.append({"text": row.title, "level": row.severity, "ask": row.ask, "insight": row.name})
	status = cstr(doc.get("status")).strip().lower()
	finished = doc.docstatus == 2 or status in DONE
	if not finished:
		for field in DUE_FIELDS:
			df = meta.get_field(field)
			if df and df.fieldtype in DATE_TYPES and field in seen and doc.get(field):
				late = date_diff(nowdate(), getdate(doc.get(field)))
				if late > 0:
					label = _(df.label or field)
					hints.append({"text": _("{0} passed {1} days ago").format(label, late), "level": "Urgent" if late > 7 else "Warning",
						"ask": _("{0} passed {1} days ago. What is still pending on this and what should I do?").format(label, late)})
				break
	if meta.get_field("outstanding_amount") and "outstanding_amount" in seen and doc.docstatus == 1 and flt(doc.get("outstanding_amount")) > 0:
		hints.append({"text": _("{0} still to be paid").format(_money(doc, doc.outstanding_amount)), "level": "Warning", "ask": _("Who has to pay what on this, and since when?")})
	if doctype in ("Customer", "Supplier"):
		from chat_assistant.assistant import erp
		if erp.available():
			summary = erp.party_summary({"party": name, "party_type": doctype})
			unpaid = (summary or {}).get("unpaid_invoices") or {}
			if flt(unpaid.get("outstanding")) > 0:
				text = _("{0} unpaid invoices, {1} outstanding").format(unpaid.get("count"), _money(doc, unpaid["outstanding"]))
				if unpaid.get("overdue_count"):
					text += " · " + _("{0} overdue").format(unpaid["overdue_count"])
				hints.append({"text": text, "level": "Urgent" if unpaid.get("overdue_count") else "Info", "ask": _("Summarise what this party owes and which invoices are overdue.")})
	if frappe.has_permission("ToDo", "read"):
		tasks = frappe.get_all("ToDo", filters={"reference_type": doctype, "reference_name": name, "status": "Open"}, fields=["allocated_to", "date"], limit_page_length=10)
		mine = [row for row in tasks if row.allocated_to == user]
		if mine and any(row.date and getdate(row.date) < getdate(nowdate()) for row in mine):
			hints.append({"text": _("Your task on this is overdue"), "level": "Urgent", "ask": _("What is my task on this and what is left to do?")})
		elif tasks:
			names = ", ".join(dict.fromkeys(frappe.utils.get_fullname(row.allocated_to) for row in tasks[:3]))
			hints.append({"text": _("Assigned to {0}").format(names), "level": "Info", "ask": None})
	flow = frappe.db.get_value("Workflow", {"document_type": doctype, "is_active": 1}, ["name", "workflow_state_field"], as_dict=True)
	if flow:
		state = cstr(doc.get(flow.workflow_state_field or "workflow_state"))
		mine = state and frappe.get_all("Workflow Transition", filters={"parent": flow.name, "state": state, "allowed": ("in", frappe.get_roles())}, pluck="action", limit_page_length=5)
		if mine:
			hints.append({"text": _("Waiting for you: {0}").format(" / ".join(_(action) for action in dict.fromkeys(mine))), "level": "Urgent", "ask": _("What do I need to decide on this?")})
	for path in frappe.get_hooks("chat_assistant_record_hints") or []:
		for row in extensions._call(path, doc, user) or []:
			if isinstance(row, dict) and row.get("text"):
				hints.append({"text": cstr(row["text"])[:160], "level": row.get("level") if row.get("level") in SEVERITY else "Info", "ask": row.get("ask")})
	hints.sort(key=lambda row: SEVERITY.get(row["level"], 2))
	return hints[:5]
