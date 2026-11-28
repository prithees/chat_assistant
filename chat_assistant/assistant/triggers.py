import re
import time

import frappe
from frappe import _
from frappe.utils import cint, cstr, escape_html, now_datetime
from frappe.utils.safe_exec import safe_eval

from chat_assistant.assistant import validations

KEY = "chat_assistant:triggers"
EVENTS = {"after_insert": "New", "on_update": "Save", "on_submit": "Submit", "on_cancel": "Cancel"}
SKIP = validations.SKIP | {"AI Trigger", "AI Trigger User", "Notification Log", "Communication", "Email Queue", "DocShare", "Deleted Document"}
MAX_PER_REQUEST = 20
MAX_ASK = 5
TEST_LIMIT = 200
FIELD = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


def _rules():
	cached = getattr(frappe.local, "chat_assistant_trigger_rules", None)
	if cached is not None:
		return cached
	cached = frappe.cache.get_value(KEY)
	if cached is None:
		cached = {}
		if frappe.db.table_exists("AI Trigger"):
			for row in frappe.get_all("AI Trigger", filters={"enabled": 1}, fields=["name", "reference_doctype", "event"]):
				cached.setdefault(row.reference_doctype, []).append(dict(row))
		frappe.cache.set_value(KEY, cached)
	frappe.local.chat_assistant_trigger_rules = cached
	return cached


def clear():
	frappe.cache.delete_value(KEY)
	frappe.local.chat_assistant_trigger_rules = None


def _names(doc):
	names = validations._names(doc)
	old = names["old"]
	names["changed"] = lambda field: old is None or cstr(old.get(field)) != cstr(names["doc"].get(field))
	return names


def matches(condition, doc):
	"""True when the trigger should act on this document. An empty condition always acts."""
	if not cstr(condition).strip():
		return True
	return bool(safe_eval(cstr(condition), dict(validations.HELPERS), _names(doc)))


def fill(template, doc):
	"""Put the record's values into {field} placeholders; unknown names stay as they are."""
	def value(match):
		field = match.group(1)
		if field not in doc.as_dict() or isinstance(doc.get(field), list):
			return match.group(0)
		return cstr(doc.get(field))
	return FIELD.sub(value, cstr(template))


def _quiet():
	flags = frappe.flags
	return flags.in_install or flags.in_migrate or flags.in_patch or flags.in_import or flags.in_uninstall or getattr(frappe.local, "chat_assistant_in_trigger", False)


def handle(doc, method=None):
	"""doc_events hook for after_insert, on_update, on_submit and on_cancel."""
	event = EVENTS.get(method)
	if not event or doc.doctype in SKIP or _quiet():
		return
	wanted = [rule for rule in _rules().get(doc.doctype) or [] if rule["event"] == event]
	if not wanted:
		return
	fired = getattr(frappe.local, "chat_assistant_triggers_fired", 0) or 0
	for rule in wanted:
		if fired >= MAX_PER_REQUEST:
			frappe.log_error(title="AI Assistant triggers", message=_("More than {0} triggers fired in one request; the rest were skipped.").format(MAX_PER_REQUEST))
			break
		try:
			trigger = frappe.get_cached_doc("AI Trigger", rule["name"])
			if not trigger.enabled or not matches(trigger.condition, doc):
				continue
			fired += 1
			frappe.local.chat_assistant_in_trigger = True
			try:
				act(trigger, doc)
			finally:
				frappe.local.chat_assistant_in_trigger = False
			frappe.db.sql("UPDATE `tabAI Trigger` SET `last_fired` = %s, `last_record` = %s, `fired_count` = IFNULL(`fired_count`, 0) + 1 WHERE `name` = %s",
				(now_datetime(), doc.name, trigger.name))
		except Exception:
			frappe.local.message_log = []
			frappe.log_error(title=f"AI Assistant trigger {rule['name']}", message=frappe.get_traceback(), reference_doctype=doc.doctype, reference_name=doc.name)
	frappe.local.chat_assistant_triggers_fired = fired


def recipients(trigger, doc):
	users = []
	if trigger.action == "Assign" or trigger.send_to == "Chosen Users":
		users += [row.user for row in trigger.get("users") or []]
	if trigger.action != "Assign" and trigger.send_to in ("Record Owner", "Record Owner and Assigned Users"):
		users.append(doc.owner)
	if trigger.action != "Assign" and trigger.send_to in ("Assigned Users", "Record Owner and Assigned Users"):
		users += frappe.get_all("ToDo", filters={"reference_type": doc.doctype, "reference_name": doc.name, "status": "Open"}, pluck="allocated_to")
	enabled = set(frappe.get_all("User", filters={"name": ("in", users or [""]), "enabled": 1}, pluck="name"))
	return [user for user in dict.fromkeys(users) if user in enabled and user not in ("Guest",)]


def act(trigger, doc):
	text = fill(trigger.message, doc).strip() or trigger.title
	if trigger.action == "Comment":
		doc.add_comment("Comment", text=escape_html(text))
		return
	people = recipients(trigger, doc)
	if trigger.action == "Assign":
		from frappe.desk.form.assign_to import _add
		waiting = [user for user in people if not frappe.db.exists("ToDo", {"reference_type": doc.doctype, "reference_name": doc.name, "allocated_to": user, "status": "Open"})]
		if waiting:
			_add({"assign_to": waiting, "doctype": doc.doctype, "name": doc.name, "description": escape_html(text)}, ignore_permissions=True)
		return
	if trigger.action == "Ask AI":
		for user in people[:MAX_ASK]:
			frappe.enqueue("chat_assistant.assistant.triggers.ask", queue="long", timeout=300, enqueue_after_commit=True,
				trigger=trigger.name, user=user, doctype=doc.doctype, name=doc.name, question=fill(trigger.question, doc))
		return
	for user in people:
		notify(user, f"{trigger.title}: {doc.name}", "<p>" + escape_html(text) + "</p>", doc.doctype, doc.name)


def notify(user, subject, html, doctype, name):
	frappe.get_doc({"doctype": "Notification Log", "for_user": user, "type": "Alert", "document_type": doctype, "document_name": name,
		"subject": cstr(subject)[:140], "email_content": html}).insert(ignore_permissions=True)


def ask(trigger, user, doctype, name, question):
	"""Background job: ask the assistant about the record as the person who gets the answer, so they only ever see what they may see."""
	from chat_assistant.api import chat
	from chat_assistant.assistant import guard, provider, schedules
	if not frappe.db.get_value("User", user, "enabled") or not frappe.db.exists(doctype, name):
		return
	if provider.key() and provider.down():
		return
	keep = frappe.session.user
	try:
		frappe.set_user(user)
		if not frappe.has_permission(doctype, "read", doc=name):
			return
		guard.start(guard.JOB_DEADLINE)
		chat._reset()
		frappe.local.chat_assistant_unattended = True
		frappe.local.chat_assistant_in_trigger = True
		reply = chat._think(question, [], chat._me(), {"doctype": doctype, "name": name}, time.time())
	finally:
		frappe.local.chat_assistant_unattended = False
		frappe.local.chat_assistant_in_trigger = False
		frappe.set_user(keep)
	title = frappe.db.get_value("AI Trigger", trigger, "title") or provider.name()
	notify(user, f"{title}: {name}", schedules.html(cstr(reply.get("answer")), reply.get("table")), doctype, name)
	frappe.db.commit()


def validate_trigger(doc):
	meta = frappe.get_meta(doc.reference_doctype)
	if doc.reference_doctype in SKIP or meta.istable or meta.issingle:
		frappe.throw(_("{0} cannot have triggers.").format(doc.reference_doctype))
	if doc.event in ("Submit", "Cancel") and not meta.is_submittable:
		frappe.throw(_("{0} is not submitted, so pick New or Save.").format(doc.reference_doctype))
	if doc.action == "Ask AI" and not cstr(doc.question).strip():
		frappe.throw(_("Write the question the assistant should answer."))
	if doc.action in ("Assign",) and not doc.get("users"):
		frappe.throw(_("Pick who to assign it to."))
	if doc.action not in ("Comment", "Assign") and doc.send_to == "Chosen Users" and not doc.get("users"):
		frappe.throw(_("Pick the users to send it to."))
	unknown = sorted({field for field in FIELD.findall(cstr(doc.message) + " " + cstr(doc.question)) if not meta.get_field(field) and field not in ("name", "owner", "creation", "modified", "docstatus")})
	if unknown:
		frappe.throw(_("{0} has no field called {1}.").format(doc.reference_doctype, ", ".join(unknown)))
	if cstr(doc.condition).strip():
		try:
			matches(doc.condition, frappe.new_doc(doc.reference_doctype))
		except SyntaxError as error:
			frappe.throw(_("Only When is not valid: {0}").format(error))
		except NameError as error:
			frappe.throw(_("Only When uses an unknown name: {0}").format(error))
		except Exception:
			pass


def test(name):
	"""How many of the last records would have made this trigger act. Nothing is sent."""
	doc = frappe.get_doc("AI Trigger", name)
	names = frappe.get_all(doc.reference_doctype, pluck="name", order_by="modified desc", limit_page_length=TEST_LIMIT)
	hits, errors, first = [], 0, None
	for record in names:
		try:
			if matches(doc.condition, frappe.get_doc(doc.reference_doctype, record)):
				hits.append(record)
		except Exception as error:
			errors += 1
			first = first or f"{record}: {cstr(error)[:200]}"
	frappe.local.message_log = []
	people = recipients(doc, frappe.get_doc(doc.reference_doctype, hits[0])) if hits else []
	return {"checked": len(names), "matched": len(hits), "examples": hits[:10], "errors": errors, "first_error": first, "recipients": people,
		"message": fill(doc.message, frappe.get_doc(doc.reference_doctype, hits[0])) if hits and doc.action != "Ask AI" else None}
