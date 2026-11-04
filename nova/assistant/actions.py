import re

import frappe
from frappe import _
from frappe.utils import cstr, escape_html, format_datetime, formatdate, getdate, nowdate


KEY = "nova:action:"
LIFE = 900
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
			row = {"label": _(meta.get_label(field)), "value": _show(meta, field, value)}
			if store["action"] == "update":
				row["old"] = cstr(store["old"].get(field))
			rows.append(row)
	if store["action"] == "workflow":
		rows = [{"label": _("Action"), "value": _(store["workflow_action"])}, {"label": _("State"), "value": _(store["next_state"]), "old": _(store["state"])}]
	if store["action"] == "assign":
		rows = [{"label": _("Assign To"), "value": store["full_name"]}] + ([{"label": _("Comment"), "value": store["comment"]}] if store.get("comment") else []) + ([{"label": _("Due"), "value": formatdate(store["date"])}] if store.get("date") else [])
	if store["action"] == "schedule":
		values = store["values"]
		when = {"Daily": _("Every day"), "Weekly": _("Every {0}").format(_(values.get("weekday") or "")), "Monthly": _("Day {0} of every month").format(values.get("day_of_month"))}[values["frequency"]]
		rows = [{"label": _("Question"), "value": values["question"]}, {"label": _("When"), "value": f"{when}, {cstr(values['at_time'])[:5]}"}] + ([{"label": _("First"), "value": format_datetime(store["first"], "d MMM, h:mm a")}] if store.get("first") else [])
	title = {"create": _("Create {0}").format(_(store["doctype"])), "update": _("Update {0} {1}").format(_(store["doctype"]), store["name"]), "comment": _("Comment on {0} {1}").format(_(store["doctype"]), store["name"]),
		"workflow": _("{0} {1} {2}").format(_(store.get("workflow_action") or ""), _(store["doctype"]), store["name"]), "assign": _("Assign {0} {1}").format(_(store["doctype"]), store["name"]), "schedule": _("Schedule a question")}[store["action"]]
	return {"id": store["id"], "title": title, "rows": rows, "state": "open"}


def _rules_say(doctype, values, name=None):
	from nova.assistant import validations
	doc = frappe.get_doc(doctype, name) if name else frappe.new_doc(doctype)
	doc.update(values)
	found = validations.broken(doc)
	if found:
		return {"error": _("This site's rules would block it: {0}").format(" ".join(found)), "next": "Ask the user for what the rule needs with ask_user, then propose again. Never make up a value."}
	return None


def keep(store):
	store["id"] = frappe.generate_hash(length=16)
	store["user"] = frappe.session.user
	frappe.cache.set_value(KEY + store["id"], store, expires_in_sec=LIFE)
	frappe.local.nova_action = _card(store)
	return {"status": "waiting_for_user", "note": "A confirm card with these values is now shown to the user. Nothing has been saved. Do not say it is done."}


def _invented(meta, values):
	said = getattr(frappe.local, "nova_said", None)
	if said is None:
		return None
	seen = (said + " " + " ".join(getattr(frappe.local, "nova_evidence", None) or [])).lower()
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


def propose(args):
	action, doctype = args.get("action"), args.get("doctype")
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
		missing = _missing(meta, values)
		if missing:
			return {"error": _("Ask the user for these with ask_user. Never make up a value."), "missing": missing}
		problem = _invented(meta, values) or _rules_say(doctype, values)
		if problem:
			return problem
		return keep({"action": "create", "doctype": doctype, "name": None, "values": values})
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
		return {"error": _("Action must be create, update, comment, workflow or assign.")}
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


def take(ticket):
	key = KEY + str(ticket or "")
	store = frappe.cache.get_value(key)
	if not store:
		frappe.throw(_("This request has expired. Ask again."))
	if store.get("user") != frappe.session.user:
		frappe.throw(_("This request belongs to another user."), frappe.PermissionError)
	frappe.cache.delete_value(key)
	return store


def carry_out(store):
	doctype = store["doctype"]
	if store["action"] == "schedule":
		from nova.assistant import schedules
		return schedules.create(store["values"]), "Scheduled"
	problem = _writable(doctype)
	if problem:
		frappe.throw(problem)
	if store["action"] == "create":
		doc = frappe.get_doc({"doctype": doctype, **store["values"]})
		doc.insert()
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
