import re

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, cstr, escape_html, format_datetime, formatdate, get_datetime, getdate, now_datetime, nowdate, strip_html_tags

# Every proposed change is an AI Proposal record: it survives restarts, is listed under Approvals, and is used once.
PROPOSAL = "AI Proposal"
LIFE = 900
MAX_LIFE = 7 * 24 * 3600
BLOCKED_MODULES = {"Core", "Custom", "Integrations", "Email", "Printing", "Automation", "Website", "AI Assistant"}
LAYOUT = {"Section Break", "Column Break", "Tab Break", "HTML", "Button", "Fold", "Heading", "Password", "Image", "Geolocation", "Signature", "Barcode"}


def _writable(doctype):
	if not doctype or not isinstance(doctype, str) or not frappe.db.exists("DocType", doctype):
		return _("{0} is not a document type on this site.").format(doctype)
	meta = frappe.get_meta(doctype)
	if meta.issingle or meta.istable or meta.is_virtual or meta.module in BLOCKED_MODULES:
		return _("I cannot change {0} records from chat.").format(doctype)
	return None


def _check_value(df, value):
	if df.fieldtype == "Link" and value and df.options:
		if not frappe.db.exists(df.options, value):
			like = frappe.get_list(df.options, filters={"name": ("like", f"%{cstr(value)[:40]}%")}, pluck="name", limit_page_length=5) if frappe.has_permission(df.options, "read") else []
			return _("No {0} called {1}.").format(df.options, value), like
	if df.fieldtype == "Select" and value:
		options = [option for option in (df.options or "").split("\n") if option]
		if options and value not in options:
			return _("{0} must be one of: {1}.").format(df.label, ", ".join(options[:20])), []
	return None, []


def _clean(meta, values, table_ok=True):
	clean = {}
	for key, value in (values or {}).items():
		df = meta.get_field(key)
		if not df or df.fieldtype in LAYOUT or df.read_only:
			return None, {"error": _("{0} cannot be set here.").format(key), "fields_you_can_set": {row.fieldname: row.label for row in meta.fields if row.fieldtype not in LAYOUT and not row.read_only and not row.hidden and row.label}}
		if df.fieldtype in ("Table", "Table MultiSelect"):
			if not table_ok or not isinstance(value, list):
				return None, {"error": _("{0} cannot be set here.").format(df.label)}
			rows = []
			for row in value:
				inner, problem = _clean(frappe.get_meta(df.options), row if isinstance(row, dict) else {}, False)
				if problem:
					return None, problem
				rows.append(inner)
			clean[key] = rows
			continue
		if isinstance(value, (dict, list)):
			return None, {"error": _("{0} must be a single value.").format(df.label)}
		problem, like = _check_value(df, value)
		if problem:
			return None, {"error": problem, "matches": like}
		clean[key] = value
	return clean, None


def _show(meta, field, value):
	df = meta.get_field(field)
	if isinstance(value, list):
		return f"{len(value)} {_('rows')}"
	return cstr(value) if df else cstr(value)


def _card(store):
	meta = frappe.get_meta(store["doctype"])
	rows = []
	if store["action"] == "comment":
		rows.append({"label": _("Comment"), "value": store["comment"]})
	elif store["action"] in ("create", "update"):
		for field, value in store["values"].items():
			if isinstance(value, list) and store["action"] == "create":
				continue
			row = {"label": _(meta.get_label(field)), "value": _show(meta, field, value)}
			if store["action"] == "update":
				row["old"] = cstr(store["old"].get(field))
			rows.append(row)
	if store["action"] == "add_field":
		field = store["field"]
		rows = [{"label": _("Label"), "value": field["label"]}, {"label": _("Type"), "value": _(field["fieldtype"])}] + ([{"label": _("Options"), "value": field["options"].replace("\n", ", ")}] if field.get("options") else []) + [{"label": _("After"), "value": _(store["after_label"])}]
	if store["action"] == "add_validation":
		tested = store["tested"]
		rows = [{"label": _("Rule"), "value": store["rule"]}, {"label": _("Check On"), "value": _(store["event"])}, {"label": _("Blocks When"), "value": store["condition"]},
			{"label": _("Message"), "value": store["message"]}, {"label": _("Test"), "value": _("{0} of the last {1} records would be blocked").format(tested["blocked"], tested["checked"])
				+ (" (" + _("the check failed on {0}").format(tested["errors"]) + ")" if tested["errors"] else "")}]
	if store["action"] == "workflow":
		rows = [{"label": _("Action"), "value": _(store["workflow_action"])}, {"label": _("State"), "value": _(store["next_state"]), "old": _(store["state"])}]
	if store["action"] == "assign":
		rows = [{"label": _("Assign To"), "value": store["full_name"]}] + ([{"label": _("Comment"), "value": store["comment"]}] if store.get("comment") else []) + ([{"label": _("Due"), "value": formatdate(store["date"])}] if store.get("date") else [])
	if store["action"] == "schedule":
		values = store["values"]
		when = {"Daily": _("Every day"), "Weekly": _("Every {0}").format(_(values.get("weekday") or "")), "Monthly": _("Day {0} of every month").format(values.get("day_of_month"))}[values["frequency"]]
		rows = [{"label": _("Question"), "value": values["question"]}, {"label": _("When"), "value": f"{when}, {cstr(values['at_time'])[:5]}"}] + ([{"label": _("First"), "value": format_datetime(store["first"], "d MMM, h:mm a")}] if store.get("first") else [])
	title = {"create": _("Create {0}").format(_(store["doctype"])), "update": _("Update {0} {1}").format(_(store["doctype"]), store["name"]), "comment": _("Comment on {0} {1}").format(_(store["doctype"]), store["name"]),
		"workflow": _("{0} {1} {2}").format(_(store.get("workflow_action") or ""), _(store["doctype"]), store["name"]), "assign": _("Assign {0} {1}").format(_(store["doctype"]), store["name"]), "schedule": _("Schedule a question"), "add_field": _("Add a field to {0}").format(_(store["doctype"])),
		"add_validation": _("Add a validation to {0}").format(_(store["doctype"]))}[store["action"]]
	card = {"id": store["id"], "title": title, "rows": rows, "state": "open"}
	if store["action"] == "create":
		card["tables"] = [_table_card(meta, field, value) for field, value in store["values"].items() if isinstance(value, list) and value]
		if store.get("files"):
			rows.append({"label": _("Attach"), "value": ", ".join(row["file_name"] for row in store["files"])})
		if meta.is_submittable:
			card["note"] = _("Saved as a draft. Check it and submit it yourself.")
	return card


CONTACT = re.compile(r"e_?mail|mobile|phone|cell", re.I)


def _same(meta, doctype, values):
	title = meta.title_field or "name"
	for field, value in values.items():
		df = meta.get_field(field)
		if not isinstance(value, str) or len(value.strip()) < 5 or not df or df.fieldtype in ("Table", "Table MultiSelect"):
			continue
		if df.options in ("Email", "Phone") or CONTACT.search(field):
			found = frappe.get_all(doctype, filters={field: value.strip()}, fields=["name", title], limit_page_length=3)
			if found:
				return {"error": _("A {0} with this {1} already exists: {2}.").format(doctype, df.label, ", ".join(f"{row.name} ({row.get(title)})" for row in found)),
					"existing": [row.name for row in found], "next": "If the user means that record, use action update with its id and only the new values. Create a new one only if the user clearly asks for another record; then call again with new_anyway true."}
	return None


def _rules_say(doctype, values, name=None):
	from chat_assistant.assistant import validations
	doc = frappe.get_doc(doctype, name) if name else frappe.new_doc(doctype)
	doc.update(values)
	found = validations.broken(doc)
	if found:
		return {"error": _("This site's rules would block it: {0}").format(" ".join(found)), "next": "Ask the user for what the rule needs with ask_user, then propose again. Never make up a value."}
	return None


def life():
	"""How long a proposal waits, from AI Settings (15 minutes unless an admin changes it)."""
	from chat_assistant.assistant import provider
	minutes = cint(provider.settings().get("proposal_minutes"))
	return max(300, min(minutes * 60, MAX_LIFE)) if minutes > 0 else LIFE


def keep(store):
	store["id"] = frappe.generate_hash(length=16)
	store["user"] = frappe.session.user
	card = _card(store)
	frappe.get_doc({"doctype": PROPOSAL, "ticket": store["id"], "title": cstr(card["title"])[:140], "status": "Open", "user": store["user"], "action": store["action"],
		"reference_doctype": store["doctype"] if frappe.db.exists("DocType", store["doctype"]) else None, "reference_name": cstr(store.get("name"))[:140] or None,
		"expires_on": add_to_date(now_datetime(), seconds=life()), "card": frappe.as_json(card), "store": frappe.as_json(store)}).insert(ignore_permissions=True)
	frappe.local.chat_assistant_action = card
	return {"status": "waiting_for_user", "note": "A confirm card with these values is now shown to the user. Nothing has been saved. Do not say it is done."}


def _invented(meta, values):
	said = getattr(frappe.local, "chat_assistant_said", None)
	if said is None:
		return None
	seen = (said + " " + " ".join(getattr(frappe.local, "chat_assistant_evidence", None) or [])).lower()
	digits = re.sub(r"\D", "", seen)
	for field, value in values.items():
		df = meta.get_field(field)
		if not isinstance(value, str) or not value or not (df.options in ("Email", "Phone") or re.search(r"email|mobile|phone", field)):
			continue
		if value.lower() in seen or (re.sub(r"\D", "", value) and re.sub(r"\D", "", value) in digits):
			continue
		return {"error": _("The user did not give {0}. Ask them with ask_user. Never make up a value.").format(df.label), "missing": [{"fieldname": field, "label": df.label}]}
	return None


def _missing(meta, values):
	out = []
	for df in meta.fields:
		if df.reqd and df.fieldtype not in LAYOUT and not df.default and not df.fetch_from and not values.get(df.fieldname):
			out.append({"fieldname": df.fieldname, "label": df.label})
	return out


CARD_ROWS = 20
BILL_PARTY = ("supplier", "customer")


def _gaps(doctype, values):
	"""Required values still missing once the site fills its own defaults (as ERPNext does on save), in item rows too.

	Gives (top-level fieldnames still empty, messages for every gap), or None when the check itself could not run.
	Runs inside a savepoint that is always rolled back, so nothing it touches is kept."""
	frappe.db.savepoint("chat_assistant_gaps")
	try:
		doc = frappe.new_doc(doctype)
		doc.update(values)
		if hasattr(doc, "set_missing_values"):
			try:
				doc.set_missing_values()
			except Exception:
				# Defaults could not all be filled (often because a required value is missing): still list what is missing.
				frappe.local.message_log = []
		missing = [(doc.meta, field, message) for field, message in doc._get_missing_mandatory_fields()]
		for row in doc.get_all_children():
			missing.extend((row.meta, field, message) for field, message in row._get_missing_mandatory_fields() if field not in ("parent", "parenttype"))
		# Values fetched from a link are filled on save.
		# Values fetched from a link, and read-only or hidden ones the site works out itself, are filled on save.
		shown = [(meta, field, message) for meta, field, message in missing if not ((df := meta.get_field(field)) and (df.fetch_from or df.read_only or df.hidden))]
		top = {field for meta, field, _message in shown if meta is doc.meta}
		return top, list(dict.fromkeys(re.sub(r"^\s*" + re.escape(_("Error")) + r":\s*", "", strip_html_tags(cstr(message))) for _meta, _field, message in shown))
	except Exception:
		# The check itself failed: the save will say what is wrong.
		frappe.local.message_log = []
		return None
	finally:
		frappe.db.rollback(save_point="chat_assistant_gaps")


def _same_bill(meta, doctype, values):
	"""The same supplier bill (or customer order) number already entered on another live record."""
	number = next((field for field in ("bill_no", "po_no") if meta.get_field(field) and values.get(field)), None)
	party = next((field for field in BILL_PARTY if meta.get_field(field) and values.get(field)), None)
	if not number or not party:
		return None
	found = frappe.get_all(doctype, filters={party: values[party], number: values[number], "docstatus": ["<", 2]}, pluck="name", limit_page_length=3)
	if not found:
		return None
	return {"error": _("{0} {1} from {2} is already entered as {3}.").format(_(meta.get_label(number)), values[number], values[party], ", ".join(found)),
		"existing": found, "next": "Tell the user it is already entered and link it. Create another only if the user clearly asks; then call again with new_anyway true."}


def _source_files():
	"""Files attached to this question that were read, to attach to the record being created."""
	return [{"name": row["name"], "file_name": row["file_name"]} for row in getattr(frappe.local, "chat_assistant_files", None) or [] if row.get("kind") in ("text", "image")]


def _table_card(meta, field, rows):
	"""A child table on the confirm card: its filled columns, the first rows, and a total when rows have qty and rate."""
	df = meta.get_field(field)
	child = frappe.get_meta(df.options)
	columns = [key for key in dict.fromkeys(key for row in rows for key in row) if child.get_field(key)][:6]
	total = None
	if rows and all(isinstance(row.get("qty"), (int, float)) and isinstance(row.get("rate"), (int, float)) for row in rows):
		total = sum(row["qty"] * row["rate"] for row in rows)
	return {"label": _(df.label), "columns": [_(child.get_label(key)) for key in columns],
		"rows": [[cstr(row.get(key)) for key in columns] for row in rows[:CARD_ROWS]], "more": max(0, len(rows) - CARD_ROWS), "total": total}


def propose(args):
	action, doctype = args.get("action"), args.get("doctype")
	if action == "add_field":
		return _add_field(args)
	if action == "add_validation":
		return _add_validation(args)
	problem = _writable(doctype)
	if problem:
		return {"error": problem}
	meta = frappe.get_meta(doctype)
	if action == "create":
		if not frappe.has_permission(doctype, "create"):
			return {"error": _("You cannot create {0} records.").format(doctype)}
		values, problem = _clean(meta, args.get("values"))
		if problem:
			return problem
		problem = None if args.get("new_anyway") else _same(meta, doctype, values) or _same_bill(meta, doctype, values)
		if problem:
			return problem
		gaps = _gaps(doctype, values)
		# Only what stays empty after the site's own defaults (series, accounts, dates) needs asking for.
		missing = [row for row in _missing(meta, values) if gaps is None or row["fieldname"] in gaps[0]]
		if missing:
			return {"error": _("Ask the user for these with ask_user. Never make up a value."), "missing": missing}
		problem = _invented(meta, values) or _rules_say(doctype, values)
		if problem:
			return problem
		if gaps and gaps[1]:
			return {"error": _("It cannot be saved yet: {0}").format("; ".join(gaps[1][:6])), "next": "Fill these from the file or the records if they are there; otherwise ask the user with ask_user. Never make up a value."}
		return keep({"action": "create", "doctype": doctype, "name": None, "values": values, "files": _source_files(), "new_anyway": bool(args.get("new_anyway"))})
	name = str(args.get("name") or "").strip()
	if not name or not frappe.db.exists(doctype, name):
		return {"error": _("No {0} called {1}.").format(doctype, name)}
	if action == "comment":
		text = re.sub(r"\s+", " ", str(args.get("comment") or "")).strip()
		if not text:
			return {"error": _("Give the comment text.")}
		if not frappe.has_permission(doctype, "read", doc=name):
			return {"error": _("{0} {1} is not visible to you.").format(doctype, name)}
		return keep({"action": "comment", "doctype": doctype, "name": name, "comment": text})
	if action == "workflow":
		return _workflow(doctype, name, args)
	if action == "assign":
		return _assign(doctype, name, args)
	if action != "update":
		return {"error": _("Action must be create, update, comment, workflow, assign, add_field or add_validation.")}
	if not frappe.has_permission(doctype, "write", doc=name):
		return {"error": _("You cannot change {0} {1}.").format(doctype, name)}
	doc = frappe.get_doc(doctype, name)
	if doc.docstatus != 0:
		return {"error": _("{0} is submitted or cancelled, so it cannot be changed from chat.").format(name)}
	values, problem = _clean(meta, args.get("values"), False)
	if problem:
		return problem
	allowed = meta.get_permlevel_access("write") if hasattr(meta, "get_permlevel_access") else [0]
	for field in values:
		if meta.get_field(field).permlevel not in allowed:
			return {"error": _("You cannot change {0}.").format(meta.get_label(field))}
	if not values:
		return {"error": _("Give the values to change.")}
	problem = _invented(meta, values) or _rules_say(doctype, values, name)
	if problem:
		return problem
	return keep({"action": "update", "doctype": doctype, "name": name, "values": values, "old": {field: cstr(doc.get(field)) for field in values}})


def _workflow(doctype, name, args):
	from frappe.model.workflow import get_transitions, get_workflow_name
	workflow = get_workflow_name(doctype)
	if not workflow:
		return {"error": _("{0} has no approval workflow.").format(doctype)}
	if not frappe.has_permission(doctype, "read", doc=name):
		return {"error": _("{0} {1} is not visible to you.").format(doctype, name)}
	doc = frappe.get_doc(doctype, name)
	state = doc.get(frappe.db.get_value("Workflow", workflow, "workflow_state_field") or "workflow_state")
	choices = get_transitions(doc)
	wanted = cstr(args.get("workflow_action")).strip().lower()
	chosen = next((row for row in choices if cstr(row.get("action")).lower() == wanted), None)
	if not chosen:
		return {"error": _("You cannot do {0} on {1} now.").format(args.get("workflow_action") or _("that"), name), "you_can": [row.get("action") for row in choices]}
	return keep({"action": "workflow", "doctype": doctype, "name": name, "workflow_action": chosen["action"], "state": state, "next_state": chosen["next_state"]})


def _person(text):
	text = cstr(text).strip()
	if not text:
		return None, []
	if frappe.db.get_value("User", {"name": text, "enabled": 1, "user_type": "System User"}):
		return text, []
	rows = frappe.get_all("User", filters={"enabled": 1, "user_type": "System User", "full_name": ("like", f"%{text}%")}, fields=["name", "full_name"], limit_page_length=6)
	if not rows and len(text) > 4:
		rows = frappe.get_all("User", filters={"enabled": 1, "user_type": "System User", "full_name": ("like", f"%{text[:4]}%")}, fields=["name", "full_name"], limit_page_length=6)
	return (rows[0].name, []) if len(rows) == 1 else (None, [f"{row.full_name} ({row.name})" for row in rows])


def _assign(doctype, name, args):
	if not frappe.has_permission(doctype, "read", doc=name):
		return {"error": _("{0} {1} is not visible to you.").format(doctype, name)}
	user, like = _person(args.get("assign_to"))
	if not user:
		return {"error": _("Ask the user who to assign it to."), "matches": like} if like else {"error": _("No user called {0}.").format(args.get("assign_to") or "")}
	if frappe.db.exists("ToDo", {"reference_type": doctype, "reference_name": name, "allocated_to": user, "status": "Open"}):
		return {"error": _("{0} is already assigned to {1}.").format(name, user)}
	day = None
	if args.get("date"):
		try:
			day = str(getdate(args["date"]))
		except Exception:
			return {"error": _("Give the due date as YYYY-MM-DD.")}
		if day < nowdate():
			return {"error": _("The due date is in the past.")}
	comment = re.sub(r"\s+", " ", cstr(args.get("comment"))).strip()[:500]
	return keep({"action": "assign", "doctype": doctype, "name": name, "assign_to": user, "full_name": frappe.utils.get_fullname(user), "comment": comment, "date": day})


FIELD_TYPES = ("Data", "Small Text", "Text", "Int", "Float", "Currency", "Percent", "Date", "Datetime", "Time", "Check", "Select", "Link", "Phone", "Attach", "Attach Image")


def _add_field(args):
	from frappe.model import core_doctypes_list
	doctype = args.get("doctype")
	if not frappe.has_permission("Custom Field", "create"):
		return {"error": _("You cannot add fields. Ask a System Manager.")}
	if not doctype or not isinstance(doctype, str) or not frappe.db.exists("DocType", doctype):
		return {"error": _("{0} is not a document type on this site.").format(doctype)}
	meta = frappe.get_meta(doctype)
	if doctype in core_doctypes_list or meta.is_virtual or meta.module in BLOCKED_MODULES or meta.istable and meta.module in BLOCKED_MODULES:
		return {"error": _("Fields cannot be added to {0} from chat.").format(doctype)}
	label = re.sub(r"\s+", " ", cstr(args.get("label"))).strip()[:100]
	if not label:
		return {"error": _("Give the field's label.")}
	fieldtype = args.get("fieldtype") or "Data"
	if fieldtype not in FIELD_TYPES:
		return {"error": _("Type must be one of: {0}.").format(", ".join(FIELD_TYPES))}
	fieldname = "custom_" + frappe.scrub(label)[:50]
	if meta.get_field(fieldname) or any(cstr(df.label).lower() == label.lower() for df in meta.fields):
		return {"error": _("{0} already has a field called {1}.").format(doctype, label)}
	options = cstr(args.get("options")).strip()
	if fieldtype == "Link" and not frappe.db.exists("DocType", options):
		return {"error": _("A Link field needs the document type it points to, for example Customer.")}
	if fieldtype == "Select":
		choices = [part.strip() for part in re.split(r"[,\n]", options) if part.strip()]
		if not choices:
			return {"error": _("A Select field needs its choices.")}
		options = "\n".join(choices)
	elif fieldtype != "Link":
		options = ""
	after = cstr(args.get("insert_after")).strip()
	shown = [df for df in meta.fields if df.fieldtype not in LAYOUT]
	place = meta.get_field(after) or next((df for df in shown if cstr(df.label).lower() == after.lower()), None) if after else None
	if after and not place:
		return {"error": _("{0} has no field called {1}.").format(doctype, after), "fields": {df.fieldname: df.label for df in shown if df.label}}
	place = place or (shown[-1] if shown else None)
	return keep({"action": "add_field", "doctype": doctype, "name": None, "field": {"label": label, "fieldname": fieldname, "fieldtype": fieldtype, "options": options or None,
		"insert_after": place.fieldname if place else None}, "after_label": cstr(place.label or place.fieldname) if place else ""})


def _add_validation(args):
	from chat_assistant.assistant import validations
	if not frappe.has_permission("AI Validation", "create"):
		return {"error": _("You cannot add validations. Ask a System Manager.")}
	doctype = cstr(args.get("doctype")).strip()
	if not doctype or not frappe.db.exists("DocType", doctype):
		return {"error": _("{0} is not a document type on this site.").format(doctype)}
	meta = frappe.get_meta(doctype)
	if doctype in validations.SKIP or meta.istable or meta.is_virtual:
		return {"error": _("{0} cannot have rules.").format(doctype)}
	rule = re.sub(r"\s+", " ", cstr(args.get("rule"))).strip()[:1000]
	if not rule:
		return {"error": _("Give the rule in plain words, for example: Source is required."), "next": "Pass the user's rule as rule."}
	if frappe.db.exists("AI Validation", {"reference_doctype": doctype, "rule": rule}):
		return {"error": _("{0} already has this rule.").format(doctype)}
	try:
		found = validations.write(doctype, rule)
	except frappe.ValidationError as error:
		frappe.local.message_log = []
		return {"error": strip_html_tags(cstr(error)) or _("The rule could not be turned into a check."), "next": "Ask the user to say the rule more plainly with ask_user."}
	event = found.get("event") if found.get("event") == "Submit" and meta.is_submittable else "Save"
	tested = validations.test(doctype, found["condition"])
	return keep({"action": "add_validation", "doctype": doctype, "name": None, "rule": rule, "condition": found["condition"],
		"message": found.get("message") or _("Blocked by the rule: {0}").format(rule), "event": event, "tested": tested})


def take(ticket, decision="Executing"):
	"""The card's change, once. The proposal row is locked and moved out of Open in one transaction, so two quick clicks
	(or two tabs) never both run it: the second waits for the first and then finds it already decided."""
	ticket = cstr(ticket)
	row = frappe.db.sql(f"SELECT `name`, `user`, `status`, `expires_on`, `store` FROM `tab{PROPOSAL}` WHERE `name` = %s FOR UPDATE", ticket, as_dict=True) if ticket else None
	row = row[0] if row else None
	if not row:
		frappe.throw(_("This request has expired. Ask again."))
	if row.user != frappe.session.user:
		frappe.throw(_("This request belongs to another user."), frappe.PermissionError)
	if row.status == "Expired" or (row.status == "Open" and row.expires_on and get_datetime(row.expires_on) < now_datetime()):
		frappe.throw(_("This request has expired. Ask again."))
	if row.status != "Open":
		frappe.throw(_("This request was already used."))
	frappe.db.set_value(PROPOSAL, row.name, {"status": decision, "decided_on": now_datetime()}, update_modified=False)
	store = frappe.parse_json(row.store)
	store["id"] = row.name
	return store


def finish(store, status, result=""):
	frappe.db.set_value(PROPOSAL, store["id"], {"status": status, "result": strip_html_tags(cstr(result))[:1000]}, update_modified=False)


def message_of(row):
	"""The text of one entry of frappe.local.message_log, which may be a dict or its JSON."""
	if isinstance(row, dict):
		return row.get("message")
	if isinstance(row, str) and row.startswith("{"):
		return frappe.parse_json(row).get("message")
	return row


def problem(store):
	"""Why approving this now would be refused, without using the proposal; None when it would go ahead."""
	try:
		recheck(store)
		return None
	except Exception as error:
		said = [strip_html_tags(cstr(message_of(row))) for row in (frappe.local.message_log or [])]
		frappe.local.message_log = []
		return (said[-1] if said else "") or strip_html_tags(cstr(error)) or _("It can no longer be done.")
	finally:
		frappe.local.message_log = []


def expire():
	"""Hourly: open proposals past their time become Expired, so Approvals and the log show what was never decided."""
	if frappe.db.table_exists(PROPOSAL):
		frappe.db.sql(f"UPDATE `tab{PROPOSAL}` SET `status` = 'Expired' WHERE `status` = 'Open' AND `expires_on` < %s", now_datetime())


def _stale(message):
	frappe.throw(message + " " + _("Ask again to see the change as it is now."), title=_("Changed since the card was shown"))


def recheck(store):
	"""Right before saving: the record, the person's rights and the site's rules as they are now, not as they were when
	the card was shown. Anything that moved since then stops the change; nothing stale is ever written."""
	doctype, name, action = store["doctype"], store.get("name"), store["action"]
	if name and action not in ("add_field", "add_validation", "schedule") and not frappe.db.exists(doctype, name):
		_stale(_("{0} {1} no longer exists.").format(_(doctype), name))
	if action == "update":
		doc = frappe.get_doc(doctype, name)
		doc.check_permission("write")
		allowed = doc.meta.get_permlevel_access("write") if hasattr(doc.meta, "get_permlevel_access") else [0]
		for field in store["values"]:
			df = doc.meta.get_field(field)
			if not df or df.permlevel not in allowed:
				frappe.throw(_("You can no longer change {0}.").format(_(doc.meta.get_label(field))), frappe.PermissionError)
		moved = [field for field, old in (store.get("old") or {}).items() if cstr(doc.get(field)) != cstr(old)]
		if moved:
			_stale(_("Someone changed {0} on {1} after this card was shown.").format(", ".join(_(doc.meta.get_label(field)) for field in moved), name))
	elif action == "workflow":
		from frappe.model.workflow import get_transitions, get_workflow_name
		doc = frappe.get_doc(doctype, name)
		state = doc.get(frappe.db.get_value("Workflow", get_workflow_name(doctype), "workflow_state_field") or "workflow_state")
		if cstr(state) != cstr(store.get("state")):
			_stale(_("{0} moved from {1} to {2} after this card was shown.").format(name, _(cstr(store.get("state"))), _(cstr(state))))
		if not any(row.get("action") == store["workflow_action"] for row in get_transitions(doc)):
			frappe.throw(_("You can no longer do {0} on {1}.").format(_(store["workflow_action"]), name), frappe.PermissionError)
	elif action in ("assign", "comment"):
		if not frappe.has_permission(doctype, "read", doc=name):
			frappe.throw(_("{0} {1} is no longer visible to you.").format(_(doctype), name), frappe.PermissionError)
		if action == "assign":
			if not frappe.db.get_value("User", {"name": store["assign_to"], "enabled": 1}):
				_stale(_("{0} is no longer an active user.").format(store["assign_to"]))
			if frappe.db.exists("ToDo", {"reference_type": doctype, "reference_name": name, "allocated_to": store["assign_to"], "status": "Open"}):
				_stale(_("{0} is already assigned to {1}.").format(name, store["full_name"]))
	elif action == "create" and not store.get("new_anyway"):
		meta = frappe.get_meta(doctype)
		found = _same(meta, doctype, store["values"]) or _same_bill(meta, doctype, store["values"])
		if found:
			_stale(cstr(found["error"]))
	elif action == "add_field":
		if frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": store["field"]["fieldname"]}):
			_stale(_("{0} already has a field called {1}.").format(_(doctype), store["field"]["label"]))
	elif action == "add_validation":
		if frappe.db.exists("AI Validation", {"reference_doctype": doctype, "rule": store["rule"]}):
			_stale(_("{0} already has this rule.").format(_(doctype)))


def _attach(doc, files):
	"""Attach the file the record was made from, as another File row on the same stored file."""
	for row in files:
		if not frappe.db.exists("File", row["name"]):
			continue
		source = frappe.get_doc("File", row["name"])
		if not frappe.has_permission("File", "read", doc=source):
			continue
		frappe.get_doc({"doctype": "File", "file_name": source.file_name, "file_url": source.file_url, "is_private": source.is_private,
			"attached_to_doctype": doc.doctype, "attached_to_name": doc.name}).insert(ignore_permissions=True)


def carry_out(store):
	name, verb = _carry_out(store)
	finish(store, "Done", f"{verb} {store['doctype']} {name}")
	return name, verb


def _carry_out(store):
	recheck(store)
	doctype = store["doctype"]
	if store["action"] == "schedule":
		from chat_assistant.assistant import schedules
		return schedules.create(store["values"]), "Scheduled"
	if store["action"] == "add_field":
		frappe.get_doc({"doctype": "Custom Field", "dt": doctype, **{key: value for key, value in store["field"].items() if value is not None}}).insert()
		frappe.clear_cache(doctype=doctype)
		return store["field"]["label"], "Added field"
	if store["action"] == "add_validation":
		rule = frappe.get_doc({"doctype": "AI Validation", "reference_doctype": doctype, "rule": store["rule"], "condition": store["condition"],
			"message": store["message"], "event": store["event"], "enabled": 1}).insert()
		return rule.name, "Added validation"
	problem = _writable(doctype)
	if problem:
		frappe.throw(problem)
	if store["action"] == "create":
		doc = frappe.get_doc({"doctype": doctype, **store["values"]})
		doc.insert()
		_attach(doc, store.get("files") or [])
		return doc.name, "Created"
	doc = frappe.get_doc(doctype, store["name"])
	if store["action"] == "workflow":
		from frappe.model.workflow import apply_workflow
		apply_workflow(doc, store["workflow_action"])
		return doc.name, "Updated"
	if store["action"] == "assign":
		from frappe.desk.form.assign_to import add
		add({"assign_to": [store["assign_to"]], "doctype": doctype, "name": doc.name, "description": store.get("comment") or None, "date": store.get("date")})
		return doc.name, "Assigned"
	if store["action"] == "comment":
		doc.check_permission("read")
		doc.add_comment("Comment", text=escape_html(store["comment"]))
		return doc.name, "Commented on"
	doc.check_permission("write")
	if doc.docstatus != 0:
		frappe.throw(_("{0} is submitted or cancelled, so it cannot be changed from chat.").format(doc.name))
	doc.update(store["values"])
	doc.save()
	return doc.name, "Updated"
