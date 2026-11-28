import json
import re
import time
from difflib import SequenceMatcher
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import cstr, get_fullname, strip_html_tags

from chat_assistant.assistant import catalog, extensions, guard

HISTORY = 15
VERSIONS = 100
LINKED = 8
COUNT_LIMIT = 100
FALLBACK_TYPES = 25
MAX_LINKS = 4
MATCHES = 6
MATCH_ROWS = 5000
MATCH_FLOOR = 0.6
MATCH_SECONDS = 8
MAX_LARGE = 6
MAX_TYPES = 40
NAV_FLOOR = 0.7
KIND_WORDS = {"reports?": "Report", "settings": "Settings", "list": "List", "workspace": "Workspace", "page": "Page"}
MASTERS = {"Customer", "Supplier", "Lead", "Contact", "Employee", "Item", "Project", "Opportunity", "Address", "Territory", "Warehouse", "User"}
OPEN = re.compile(r"^\s*(please\s+)?(open|go to|take me to|navigate to|show me the (list|form|report|page))\b", re.I)
SKIP_LINKED = {"Version", "Comment", "Communication", "Activity Log", "Access Log", "ToDo", "File", "Notification Log", "Deleted Document", "Route History", "AI Question"}


def _open(doctype, name):
	from chat_assistant.assistant import tools
	problem = tools._allowed(doctype)
	if problem:
		return None, {"error": problem}
	name = cstr(name).strip()
	if not name or not frappe.db.exists(doctype, name):
		return None, {"error": _("No {0} called {1}.").format(doctype, name)}
	if not frappe.has_permission(doctype, "read", doc=name) or not tools._within_scope(doctype, name):
		return None, {"error": _("{0} {1} is not visible to you.").format(doctype, name)}
	return frappe.get_doc(doctype, name), None


def _value(value):
	return strip_html_tags(cstr(value)).strip()[:200]


def record_history(args):
	doc, problem = _open(args.get("doctype"), args.get("name"))
	if problem:
		return problem
	meta = doc.meta
	allowed = guard.allowed_fields(doc.doctype)
	wanted = cstr(args.get("field")).strip().lower()
	limit = max(1, min(int(args.get("limit") or HISTORY), 50))
	entries = []
	more = False
	for version in frappe.get_all("Version", filters={"ref_doctype": doc.doctype, "docname": doc.name}, fields=["owner", "creation", "data"], order_by="creation desc", limit_page_length=VERSIONS):
		try:
			data = json.loads(version.data or "{}")
		except Exception:
			continue
		changes = []
		for field, old, new in data.get("changed") or []:
			if field in allowed:
				changes.append({"fieldname": field, "field": _(meta.get_label(field)), "from": _value(old), "to": _value(new)})
		for table, _index, _row, inner in data.get("row_changed") or []:
			df = meta.get_field(table)
			if not df or table not in allowed:
				continue
			child = frappe.get_meta(df.options)
			child_allowed = guard.allowed_fields(df.options, doc.doctype)
			for field, old, new in inner or []:
				if field in child_allowed:
					changes.append({"fieldname": f"{table}.{field}", "field": f"{_(df.label)}: {_(child.get_label(field))}", "from": _value(old), "to": _value(new)})
		for kind, verb in (("added", "rows added"), ("removed", "rows removed")):
			counts = {}
			for table, _row in data.get(kind) or []:
				if table in allowed:
					counts[table] = counts.get(table, 0) + 1
			for table, count in counts.items():
				changes.append({"fieldname": table, "field": _(meta.get_label(table)), "from": "", "to": f"{count} {verb}"})
		if wanted:
			changes = [row for row in changes if wanted in row["fieldname"].lower() or wanted in row["field"].lower()]
		if not changes:
			continue
		if len(entries) >= limit:
			more = True
			break
		entries.append({"on": str(version.creation)[:19], "by": get_fullname(version.owner), "changes": changes})
	return {"doctype": doc.doctype, "name": doc.name, "created": {"on": str(doc.creation)[:19], "by": get_fullname(doc.owner)}, "changes": entries, "more": more,
		"note": None if entries else _("No recorded changes match. Changes are only kept for doctypes that track them.")}


def _owner_of(doctype, field):
	meta = frappe.get_meta(doctype)
	if meta.has_field(field) or field in ("name", "owner", "parent"):
		return doctype
	for df in meta.get_table_fields():
		if frappe.get_meta(df.options).has_field(field):
			return df.options
	return None


def _rows(doctype, conditions):
	from chat_assistant.assistant import tools
	filters = []
	for field, value in conditions.items():
		holder = _owner_of(doctype, field)
		if not holder:
			return None
		filters.append([holder, field, "=", value])
	filters += extensions.table_filters(doctype, frappe.session.user)
	meta = frappe.get_meta(doctype)
	title = catalog.title_field(doctype)
	fields = ["name", "docstatus"] + ([title] if title else []) + (["status"] if meta.has_field("status") else [])
	# A link held on a child table (Sales Invoice Item.sales_order) joins that table, so the sort must name the parent's column.
	newest = f"`tab{doctype}`.`creation` desc"
	names = frappe.get_list(doctype, filters=filters, pluck="name", distinct=True, limit_page_length=COUNT_LIMIT + 1, order_by=newest)
	if not names:
		return {"doctype": doctype, "count": 0}
	shown = frappe.get_list(doctype, filters={"name": ("in", names[:LINKED])}, fields=list(dict.fromkeys(fields)), order_by=newest)
	return {"doctype": doctype, "count": len(names[:COUNT_LIMIT]), "more": len(names) > COUNT_LIMIT, "records": [dict(row) for row in shown]}


def _dashboard(doc):
	try:
		links = doc.meta.get_dashboard_data()
	except Exception:
		frappe.local.message_log = []
		return None
	items = [item for group in links.get("transactions") or [] for item in group.get("items") or []]
	if not items:
		return None
	internal = {**(links.get("internal_and_external_links") or {}), **(links.get("internal_links") or {})}
	found = []
	for target in dict.fromkeys(items):
		if not frappe.db.exists("DocType", target):
			continue
		if not frappe.has_permission(target, "read"):
			found.append({"doctype": target, "no_access": True})
			continue
		link = internal.get(target)
		if link:
			names = [doc.get(link)] if isinstance(link, str) else [row.get(link[1]) for row in doc.get(link[0]) or []]
			names = [name for name in dict.fromkeys(names) if name]
			if names:
				visible = frappe.get_list(target, filters=[[target, "name", "in", names]] + extensions.table_filters(target, frappe.session.user), pluck="name", limit_page_length=COUNT_LIMIT)
				found.append({"doctype": target, "count": len(visible), "records": [{"name": name} for name in visible[:LINKED]]})
				continue
		field = (links.get("non_standard_fieldnames") or {}).get(target, links.get("fieldname"))
		conditions = {field: doc.name}
		dynamic = (links.get("dynamic_links") or {}).get(field)
		if dynamic and frappe.get_meta(target).has_field(dynamic[1]):
			conditions[dynamic[1]] = dynamic[0]
		try:
			rows = _rows(target, conditions)
		except Exception:
			frappe.local.message_log = []
			rows = None
		if rows and rows["count"]:
			found.append(rows)
	return found


def _fallback(doc):
	from frappe.desk.form.linked_with import get_linked_doctypes
	found = []
	for target, info in list(get_linked_doctypes(doc.doctype).items())[:FALLBACK_TYPES]:
		if target in SKIP_LINKED or info.get("get_parent") or not frappe.db.exists("DocType", target):
			continue
		if not frappe.has_permission(target, "read"):
			found.append({"doctype": target, "no_access": True})
			continue
		guard.check_time(5)
		fields = info.get("fieldname") or []
		for field in fields if isinstance(fields, list) else [fields]:
			conditions = {field: doc.name}
			if info.get("doctype_fieldname"):
				conditions[info["doctype_fieldname"]] = doc.doctype
			try:
				rows = _rows(target, conditions)
			except Exception:
				frappe.local.message_log = []
				continue
			if rows and rows["count"]:
				found.append({**rows, "via": field})
	return found


def linked_records(args):
	doc, problem = _open(args.get("doctype"), args.get("name"))
	if problem:
		return problem
	found = _dashboard(doc)
	if found is None:
		found = _fallback(doc)
	allowed = guard.allowed_fields(doc.doctype)
	points = []
	for df in doc.meta.fields:
		value = doc.get(df.fieldname)
		if df.fieldtype == "Link" and value and df.fieldname in allowed and df.options and frappe.db.exists("DocType", df.options) and frappe.has_permission(df.options, "read"):
			points.append({"field": _(df.label), "doctype": df.options, "name": value})
	hidden = [row["doctype"] for row in found if row.get("no_access")]
	return {"doctype": doc.doctype, "name": doc.name, "linked": [row for row in found if not row.get("no_access")], "links_from_this_record": points[:20],
		"not_visible_to_user": hidden or None}


def _add_link(link):
	links = getattr(frappe.local, "chat_assistant_links", None) or []
	if len(links) >= MAX_LINKS:
		return {"error": _("Enough buttons are shown already.")}
	link["auto"] = link["kind"] != "url" and not links and bool(OPEN.match(cstr(getattr(frappe.local, "chat_assistant_text", None))))
	frappe.local.chat_assistant_links = links + [link]
	if link["auto"]:
		return {"status": "opened", "note": "It is now open for the user. Never write a URL."}
	return {"status": "button_shown", "note": "Nothing has opened yet: the user sees a button to press. Say so in a few words, and never write a URL."}


def open_view(args):
	from chat_assistant.assistant import actions, reports, tools
	kind, doctype = args.get("kind"), args.get("doctype")
	label = cstr(args.get("label")).strip()[:60]
	if kind == "report":
		report = cstr(args.get("report")).strip()
		if not frappe.db.exists("Report", report) or not reports._usable(report):
			return {"error": _("The report {0} is not visible to you.").format(report)}
		return _add_link({"kind": "report", "report": report, "filters": args.get("report_filters") or {}, "label": label or _("Open {0}").format(_(report))})
	problem = tools._allowed(doctype)
	if problem:
		return {"error": problem}
	if kind == "form":
		doc, problem = _open(doctype, args.get("name"))
		if problem:
			return problem
		return _add_link({"kind": "form", "doctype": doctype, "name": doc.name, "label": label or _("Open {0}").format(doc.name)})
	if kind == "new":
		if not frappe.has_permission(doctype, "create"):
			return {"error": _("You cannot create {0} records.").format(doctype)}
		values, problem = actions._clean(frappe.get_meta(doctype), args.get("values"), False)
		if problem:
			return problem
		return _add_link({"kind": "new", "doctype": doctype, "values": values, "label": label or _("New {0}").format(_(doctype))})
	raw = args.get("filters") or {}
	filters = tools._filters(doctype, raw)
	dropped = [key for key in raw if key not in filters]
	if dropped:
		return {"error": _("These fields cannot be filtered on: {0}.").format(", ".join(dropped))}
	return _add_link({"kind": "list", "doctype": doctype, "filters": filters, "label": label or _("Open {0} list").format(_(doctype))})


def print_link(args):
	doc, problem = _open(args.get("doctype"), args.get("name"))
	if problem:
		return problem
	if not frappe.has_permission(doc.doctype, "print", doc=doc.name):
		return {"error": _("You cannot print {0}.").format(doc.name)}
	wanted = cstr(args.get("print_format")).strip()
	if wanted:
		if not frappe.db.exists("Print Format", {"name": wanted, "doc_type": doc.doctype, "disabled": 0}):
			return {"error": _("No print format {0} for {1}.").format(wanted, doc.doctype), "formats": frappe.get_all("Print Format", filters={"doc_type": doc.doctype, "disabled": 0}, pluck="name")}
	else:
		wanted = doc.meta.default_print_format or "Standard"
	url = "/api/method/frappe.utils.print_format.download_pdf?" + urlencode({"doctype": doc.doctype, "name": doc.name, "format": wanted})
	return _add_link({"kind": "url", "url": url, "label": cstr(args.get("label")).strip()[:60] or _("PDF of {0}").format(doc.name)})


def _plain(text):
	return re.sub(r"[^a-z0-9]", "", cstr(text).lower())


def _named(doctype):
	meta = frappe.get_meta(doctype)
	if meta.is_submittable or meta.istable or meta.issingle:
		return None
	title = catalog.title_field(doctype)
	if title and meta.get_field(title).fieldtype in ("Data", "Read Only"):
		return title
	if str(meta.autoname or "").lower().startswith(("field:", "prompt")):
		return "name"
	return None


def _candidates(asked):
	from chat_assistant.assistant import sql
	if asked:
		return asked
	own = set(catalog.own())
	names = [name for name in sql.tables(frappe.session.user) if not sql.specs()[name].get("parent") and name not in SKIP_LINKED]
	return sorted(names, key=lambda name: (name not in MASTERS, name not in own, name))[:MAX_TYPES]


def _name_fields(doctype, asked):
	named = _named(doctype)
	fields = [named] if named else []
	if asked:
		allowed = guard.allowed_fields(doctype)
		fields += [df.fieldname for df in frappe.get_meta(doctype).fields
			if df.fieldtype in ("Data", "Read Only") and df.fieldname.endswith("_name") and df.fieldname != named and df.fieldname in allowed][:3]
	return fields


def match_name(args):
	from chat_assistant.assistant import tools
	text = cstr(args.get("text"))
	wanted = _plain(text)
	if len(wanted) < 2:
		return {"error": _("Give the name to look for.")}
	asked = [name for name in args.get("doctypes") or [] if name]
	pieces = {piece for word in re.findall(r"[a-z0-9]+", text.lower()) if len(word) >= 3 for piece in (word[:3], word[-3:])}
	found = {}
	stop = time.time() + MATCH_SECONDS
	partial = False
	large = 0
	for doctype in _candidates(asked):
		if time.time() > stop:
			partial = True
			break
		if tools._allowed(doctype):
			continue
		big = frappe.db.estimate_count(doctype) > MATCH_ROWS
		if big:
			large += 1
			if not pieces or large > MAX_LARGE:
				partial = partial or bool(pieces)
				continue
		for field in _name_fields(doctype, asked):
			narrow = [[doctype, field, "like", f"%{piece}%"] for piece in pieces] if big else None
			rows = frappe.get_list(doctype, fields=list(dict.fromkeys(["name", field])), filters=extensions.table_filters(doctype, frappe.session.user), or_filters=narrow,
				limit_page_length=MATCH_ROWS, as_list=True)
			for row in rows:
				title = cstr(row[-1])
				plain = _plain(title)
				if not plain:
					continue
				score = SequenceMatcher(None, wanted, plain).ratio()
				if wanted in plain and len(wanted) >= 3:
					score = max(score, 0.75)
				if score < MATCH_FLOOR:
					continue
				entry = found.setdefault(plain, {"title": title, "similarity": round(score, 2), "records": []})
				if len(entry["records"]) < 4:
					entry["records"].append({"doctype": doctype, "name": row[0], "field": field})
	ranked = sorted(found.values(), key=lambda entry: -entry["similarity"])[:MATCHES]
	return {"matches": ranked, "partial": partial, "note": "similarity 1 is exact; below 0.8 is only a guess, so say which name you used. field says which column holds the name."}


def _workspaces():
	if not frappe.db.table_exists("Workspace"):
		return []
	roles = set(frappe.get_roles())
	blocked = set(frappe.get_cached_doc("User", frappe.session.user).get_blocked_modules())
	limited = {}
	for row in frappe.get_all("Has Role", filters={"parenttype": "Workspace"}, fields=["parent", "role"]):
		limited.setdefault(row.parent, set()).add(row.role)
	out = []
	for row in frappe.get_all("Workspace", fields=["name", "title", "public", "for_user", "module"]):
		if row.module in blocked or (not row.public and row.for_user != frappe.session.user):
			continue
		if limited.get(row.name) and not limited[row.name] & roles:
			continue
		out.append((row.title or row.name, [row.name.lower().replace(" ", "-")], _("Workspace")))
	return out


def _targets():
	from chat_assistant.assistant import reports
	out = []
	for row in frappe.get_all("DocType", filters={"istable": 0}, fields=["name", "issingle"]):
		if frappe.has_permission(row.name, "read"):
			out.append((row.name, ["Form", row.name] if row.issingle else ["List", row.name], _("Settings") if row.issingle else _("List")))
	for row in frappe.get_all("Report", filters={"disabled": 0}, fields=["name", "report_type", "ref_doctype"]):
		if reports._usable(row.name):
			out.append((row.name, ["List", row.ref_doctype, "Report", row.name] if row.report_type == "Report Builder" else ["query-report", row.name], _("Report")))
	for row in frappe.get_all("Page", fields=["name", "title"]):
		try:
			if frappe.get_doc("Page", row.name).is_permitted():
				out.append((row.title or row.name, [row.name], _("Page")))
		except Exception:
			frappe.local.message_log = []
	return out + _workspaces()


def navigate(args):
	raw = cstr(args.get("text"))
	hint = next((kind for word, kind in KIND_WORDS.items() if re.search(rf"(?i)\b{word}\b", raw)), None)
	text = re.sub(r"(?i)\b(open|go|to|take|me|navigate|show|the|please|page|screen|reports?|list|workspace)\b", " ", raw)
	wanted = _plain(text)
	if len(wanted) < 2:
		return {"error": _("Say what to open.")}
	words = [word for word in re.findall(r"[a-z0-9]+", text.lower()) if len(word) > 1]
	scored = []
	for label, route, kind in _targets():
		plain = _plain(label)
		score = SequenceMatcher(None, wanted, plain).ratio()
		if words and all(word in label.lower() for word in words):
			score = max(score, 0.85)
		if hint and kind == hint:
			score += 0.1
		if score >= NAV_FLOOR:
			scored.append((round(score, 2), label, route, kind))
	scored.sort(key=lambda item: (-item[0], len(item[1])))
	if not scored:
		return {"error": _("Nothing to open matches {0}.").format(cstr(args.get("text")))}
	if args.get("exact") and hint:
		scored = [row for row in scored if row[3] == hint]
		if not scored:
			return {"error": _("No exact match.")}
	best = scored[0]
	if args.get("exact") and _plain(best[1]) != wanted:
		return {"error": _("No exact match.")}
	close = [row for row in scored[1:4] if best[0] - row[0] < 0.05 and row[1] != best[1]]
	if close:
		return {"error": _("Several match. Ask which one."), "matches": [{"label": row[1], "kind": row[3]} for row in [best] + close]}
	return {**_add_link({"kind": "route", "route": best[2], "label": cstr(args.get("label")).strip()[:60] or _("Open {0}").format(best[1])}), "opened": best[1], "kind": best[3]}


def workflow_status(args):
	from frappe.model.workflow import get_transitions, get_workflow_name
	doctype, name = args.get("doctype"), str(args.get("name") or "").strip()
	if not doctype or doctype not in catalog.parents():
		return {"error": _("{0} is not a document type on this site.").format(doctype)}
	if not name or not frappe.db.exists(doctype, name):
		return {"error": _("No {0} called {1}.").format(doctype, name)}
	if not frappe.has_permission(doctype, "read", doc=name):
		return {"error": _("{0} {1} is not visible to you.").format(doctype, name)}
	workflow = get_workflow_name(doctype)
	doc = frappe.get_doc(doctype, name)
	status = {0: "Draft", 1: "Submitted", 2: "Cancelled"}[doc.docstatus]
	if not workflow:
		return {"doctype": doctype, "name": name, "workflow": None, "docstatus": status, "status": doc.get("status"), "note": "This document type has no approval workflow."}
	flow = frappe.get_doc("Workflow", workflow)
	field = flow.workflow_state_field or "workflow_state"
	state = doc.get(field)
	mine = [{"action": row.get("action"), "next_state": row.get("next_state")} for row in get_transitions(doc)]
	people = frappe.has_permission("User", "read")
	waiting = []
	for row in flow.transitions:
		if row.state != state:
			continue
		entry = {"action": row.action, "next_state": row.next_state, "role": row.allowed}
		if people:
			users = frappe.get_all("Has Role", filters={"role": row.allowed, "parenttype": "User"}, pluck="parent", limit_page_length=50)
			entry["users"] = frappe.get_all("User", filters={"name": ("in", users or [""]), "enabled": 1, "user_type": "System User"}, pluck="full_name", limit_page_length=6)
		waiting.append(entry)
	since = frappe.get_all("Version", filters={"ref_doctype": doctype, "docname": name, "data": ("like", f'%"{field}"%')}, fields=["creation", "owner"], order_by="creation desc", limit_page_length=1)
	return {"doctype": doctype, "name": name, "workflow": workflow, "state": state, "docstatus": status, "in_state_since": since[0].creation if since else doc.modified,
		"you_can": mine, "who_can_act": waiting, "note": "you_can lists what this user may do now; propose_action with action workflow does one of them." if mine else "This user cannot move it on from here."}
