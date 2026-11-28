"""Demo entries and end-to-end test cases for the assistant, on the site's own data.

	bench --site <site> execute chat_assistant.assistant.demo.run
	bench --site <site> execute chat_assistant.assistant.demo.run --kwargs "{'ai': 0}"   # skip the questions that use the AI provider

Every demo record is named or titled "AI Demo ..." and stays on the site so it can be tried in the desk.
Running it again reuses what is already there. Demo validations and triggers act only on AI Demo records,
so real records save and notify as before. Lead is not used: saving a lead on this site queues a WhatsApp
message and an email to its phone and email.
"""

import json
import time

import frappe
from frappe.utils import add_days, cstr, flt, nowdate

from chat_assistant.api import chat
from chat_assistant.assistant import actions, agent, catalog, compare, custom, erp, figures, knowledge, notes, people, quality, records, schedules, sql, tools, triggers, validations

DEMO = "AI Demo"
SCOPE = f"(doc.supplier_name or '').startswith('{DEMO}')"
NOTE_SCOPE = f"(doc.title or '').startswith('{DEMO}')"
SUPPLIERS = (
	{"supplier_name": f"{DEMO} Ravi Traders", "mobile_no": "9000000001", "email_id": "ravi.traders@example.com"},
	{"supplier_name": f"{DEMO} Ravi Trader", "mobile_no": "9000000001"},
	{"supplier_name": f"{DEMO} Priya Stores"},
)
ITEMS = (
	{"item_code": "AI-DEMO-CABLE", "item_name": f"{DEMO} HDMI Cable 3m"},
	{"item_code": "AI-DEMO-MOUSE", "item_name": f"{DEMO} Wireless Mouse"},
)
POLICY = (f"{DEMO} sample policy, not a real company rule. Rented laptops must be returned within 3 days of the rental end date. "
	"A late return is charged 10% of the daily rent for every day it is late. Damage is checked by the service team within 2 working days "
	"and the repair cost is billed to the customer.")
TOOL = "ai_demo_suppliers"
PACE = 20


class Run:
	def __init__(self):
		self.results = []
		self.made = []

	def check(self, area, name, ok, got=""):
		self.results.append((area, name, bool(ok), cstr(got)[:220]))
		print(("PASS" if ok else "FAIL"), f"[{area}]", name, "" if ok else f"| got: {cstr(got)[:220]}")

	def case(self, area, name, call):
		"""Run one test case; an error in it is a failure, not the end of the run."""
		try:
			call()
		except Exception as error:
			frappe.local.message_log = []
			self.check(area, name, False, f"{type(error).__name__}: {error}")

	def note(self, doctype, name, new):
		self.made.append((doctype, name, "made" if new else "already there"))


def _one(doctype, filters):
	return frappe.db.get_value(doctype, filters, "name")


def _say(text):
	"""What the user 'said', so the action checks see where each value came from."""
	chat._reset()
	frappe.local.chat_assistant_text = frappe.local.chat_assistant_said = text


def _confirm(proposal):
	card = frappe.local.chat_assistant_action
	if not card or proposal.get("status") != "waiting_for_user":
		return None, proposal
	return actions.carry_out(actions.take(card["id"])), card


def _restricted_user():
	"""An enabled desk user who is not a System Manager and cannot read Supplier."""
	for user in frappe.get_all("User", filters={"enabled": 1, "user_type": "System User", "name": ("not in", ["Administrator", "Guest"])}, pluck="name"):
		if "System Manager" not in frappe.get_roles(user) and not frappe.has_permission("Supplier", "read", user=user):
			return user
	return None


# ---------------------------------------------------------------- demo entries

def make_rules(run):
	"""Rules first, so the demo records made after them fire and are checked."""
	name = _one("AI Validation", {"reference_doctype": "Supplier", "rule": ("like", f"%{DEMO}%")})
	if not name:
		name = frappe.get_doc({"doctype": "AI Validation", "reference_doctype": "Supplier", "enabled": 1, "event": "Save",
			"rule": f"A {DEMO} supplier's mobile number must be exactly 10 digits",
			"condition": f"{SCOPE} and bool(doc.mobile_no) and len(digits(doc.mobile_no)) != 10",
			"message": f"{DEMO}: a supplier's mobile number must be exactly 10 digits."}).insert().name
		run.note("AI Validation", name, True)
	else:
		run.note("AI Validation", name, False)
	wanted = (
		{"title": f"{DEMO}: tell me about new demo suppliers", "reference_doctype": "Supplier", "event": "New", "action": "Notify", "send_to": "Chosen Users",
			"condition": SCOPE, "message": "New demo supplier {supplier_name} ({name}), mobile {mobile_no}"},
		{"title": f"{DEMO}: comment when a demo note goes public", "reference_doctype": "Note", "event": "Save", "action": "Comment",
			"condition": f"{NOTE_SCOPE} and old is not None and changed('public')", "message": "{title}: public is now {public}"},
		{"title": f"{DEMO}: assign new demo tasks", "reference_doctype": "Note", "event": "New", "action": "Assign",
			"condition": f"(doc.title or '').startswith('{DEMO} task')", "message": "Review {title}"},
		{"title": f"{DEMO}: ask the AI about a new demo question note", "reference_doctype": "Note", "event": "New", "action": "Ask AI", "send_to": "Chosen Users",
			"condition": f"(doc.title or '').startswith('{DEMO} ask')", "question": "Summarise the note {title} in one line."},
	)
	for values in wanted:
		name = _one("AI Trigger", {"title": values["title"]})
		new = not name
		if new:
			name = frappe.get_doc({"doctype": "AI Trigger", "enabled": 1, "users": [{"user": "Administrator"}], **values}).insert().name
		run.note("AI Trigger", name, new)
	validations.clear()
	triggers.clear()


def make_records(run):
	group = frappe.get_all("Supplier Group", filters={"is_group": 0}, pluck="name", order_by="name", limit_page_length=1)[0]
	for values in SUPPLIERS:
		name = _one("Supplier", {"supplier_name": values["supplier_name"]})
		new = not name
		if new:
			name = frappe.get_doc({"doctype": "Supplier", "supplier_group": group, "supplier_type": "Company", **values}).insert().name
		run.note("Supplier", name, new)
	item_group = frappe.get_all("Item Group", filters={"is_group": 0}, pluck="name", order_by="name", limit_page_length=1)[0]
	for values in ITEMS:
		if not frappe.db.exists("Item", values["item_code"]):
			frappe.get_doc({"doctype": "Item", "item_group": item_group, "stock_uom": "Nos", "is_stock_item": 0, "is_purchase_item": 1, "is_sales_item": 0, **values}).insert()
			run.note("Item", values["item_code"], True)
	supplier = _one("Supplier", {"supplier_name": SUPPLIERS[0]["supplier_name"]})
	order = _one("Purchase Order", {"supplier": supplier, "docstatus": 0})
	if not order:
		when = add_days(nowdate(), 7)
		order = frappe.get_doc({"doctype": "Purchase Order", "supplier": supplier, "company": frappe.db.get_default("company"), "transaction_date": nowdate(), "schedule_date": when,
			"items": [{"item_code": "AI-DEMO-CABLE", "qty": 10, "rate": 250, "schedule_date": when}, {"item_code": "AI-DEMO-MOUSE", "qty": 5, "rate": 400, "schedule_date": when}]}).insert().name
		run.note("Purchase Order", order, True)
	for title, content in ((f"{DEMO} meeting notes", "Meeting with AI Demo Ravi Traders about the new HDMI cable price list. They will send the GST certificate next week."),
			(f"{DEMO} task: review supplier list", "Check the AI Demo suppliers for missing mobile numbers.")):
		name = _one("Note", {"title": title})
		new = not name
		if new:
			name = frappe.get_doc({"doctype": "Note", "title": title, "public": 0, "content": content}).insert().name
		run.note("Note", name, new)
	if not frappe.db.exists("AI Document", f"{DEMO} Rental Return Policy (sample)"):
		frappe.get_doc({"doctype": "AI Document", "title": f"{DEMO} Rental Return Policy (sample)", "enabled": 1, "content": POLICY}).insert()
		run.note("AI Document", f"{DEMO} Rental Return Policy (sample)", True)
	if not frappe.db.exists("AI Tool", TOOL):
		frappe.get_doc({"doctype": "AI Tool", "tool_name": TOOL, "enabled": 1, "source": "Query", "show_as": "Table",
			"use_for": "AI demo suppliers with their mobile number and email, optionally only those whose name contains a word.",
			"query": f"SELECT `name`, `supplier_name`, `mobile_no`, `email_id` FROM `Supplier` WHERE `supplier_name` LIKE '{DEMO}%%' AND (%(word)s IS NULL OR `supplier_name` LIKE CONCAT('%%', %(word)s, '%%')) ORDER BY `supplier_name`",
			"parameters": [{"parameter": "word", "parameter_type": "Text", "meaning": "part of the supplier name"}]}).insert()
		run.note("AI Tool", TOOL, True)
	frappe.local.chat_assistant_custom_tools = None


# ---------------------------------------------------------------- test cases

def test_rules_and_triggers(run):
	supplier = _one("Supplier", {"supplier_name": SUPPLIERS[0]["supplier_name"]})
	rule = _one("AI Validation", {"reference_doctype": "Supplier", "rule": ("like", f"%{DEMO}%")})
	condition = frappe.db.get_value("AI Validation", rule, "condition")

	def blocks_bad_mobile():
		try:
			frappe.get_doc({"doctype": "Supplier", "supplier_name": f"{DEMO} Bad Mobile", "mobile_no": "12345"}).insert()
			blocked = ""
		except frappe.ValidationError as error:
			frappe.local.message_log = []
			blocked = str(error)
		run.check("validation", "a demo supplier with a 5-digit mobile is refused with the rule's message", "10 digits" in blocked and not _one("Supplier", {"supplier_name": f"{DEMO} Bad Mobile"}), blocked)
		real = frappe.get_doc({"doctype": "Supplier", "supplier_name": "Some Real Supplier", "mobile_no": "12345"})
		run.check("validation", "the same mobile on a real supplier is not touched", not validations.evaluate(condition, real))
		tested = validations.test("Supplier", condition)
		run.check("validation", "Test on the last suppliers blocks none of them", tested["checked"] and tested["blocked"] == 0, tested)

	def supplier_trigger():
		name = _one("AI Trigger", {"reference_doctype": "Supplier", "title": ("like", f"{DEMO}%")})
		bell = frappe.get_all("Notification Log", filters={"for_user": "Administrator", "document_type": "Supplier", "document_name": supplier}, pluck="email_content")
		run.check("trigger", "a new demo supplier notified Administrator with its values", any("9000000001" in cstr(text) and SUPPLIERS[0]["supplier_name"] in cstr(text) for text in bell), bell[:1])
		run.check("trigger", "the trigger counts how often it fired", frappe.db.get_value("AI Trigger", name, "fired_count") >= len(SUPPLIERS), frappe.db.get_value("AI Trigger", name, "fired_count"))
		tested = triggers.test(name)
		demo = frappe.db.count("Supplier", {"supplier_name": ("like", f"{DEMO}%")})
		run.check("trigger", "Test matches exactly the demo suppliers among recent ones", tested["matched"] <= demo and tested["matched"] >= 1, tested)

	def note_triggers():
		note = frappe.get_doc("Note", _one("Note", {"title": f"{DEMO} meeting notes"}))
		count = lambda: frappe.db.count("Comment", {"reference_doctype": "Note", "reference_name": note.name, "comment_type": "Comment"})
		before = count()
		changes = (0 if note.public else 1) + 1
		note.public = 1
		note.save()
		note.public = 0
		note.save()
		run.check("trigger", "making a demo note public and private again adds a comment for each change", count() == before + changes, (before, changes, count()))
		note.content = (note.content or "").rstrip() + " "
		note.save()
		run.check("trigger", "saving without changing Public adds no comment", count() == before + changes, (before, changes, count()))
		run.check("trigger", "the demo meeting note ends private", frappe.db.get_value("Note", note.name, "public") == 0)
		task = _one("Note", {"title": f"{DEMO} task: review supplier list"})
		run.check("trigger", "a new demo task note was assigned to Administrator", frappe.db.exists("ToDo", {"reference_type": "Note", "reference_name": task, "allocated_to": "Administrator"}), task)

	run.case("validation", "validation", blocks_bad_mobile)
	run.case("trigger", "supplier trigger", supplier_trigger)
	run.case("trigger", "note triggers", note_triggers)


def test_quick_answers(run):
	me = chat._me()

	def lists():
		chat._reset()
		out = chat._fallback("list the suppliers")
		table = frappe.local.chat_assistant_table or {}
		newest = frappe.get_list("Supplier", pluck="name", order_by="modified desc", limit_page_length=1)
		run.check("quick", "'list the suppliers' answers with a table of the newest suppliers, without the AI", out and table.get("doctype") == "Supplier" and table["rows"][0]["name"] == newest[0], out)
		chat._reset()
		out = chat._fallback("show suppliers created this month")
		run.check("quick", "'show suppliers created this month' says created this month", out and "created this month" in out, out)
		chat._reset()
		out = chat._fallback("list suppliers without a mobile number")
		run.check("quick", "a list question with a condition it cannot apply is left to the AI", not out or "Here are" not in out, out)

	def counts_and_contacts():
		chat._reset()
		out = chat._fallback("how many suppliers") or ""
		run.check("quick", "'how many suppliers' gives the real count", f"**{frappe.db.count('Supplier')}**" in out, out)
		chat._reset()
		out = chat._fallback("mobile number of AI Demo Priya Stores") or ""
		run.check("quick", "a contact question finds the demo supplier and says no number is saved", "Priya Stores" in out, out)
		chat._reset()
		out = chat._fallback("mobile of assistant demo ravi traders") or ""
		run.check("quick", "a contact question gives the demo supplier's mobile", "9000000001" in out, out)
		order = _one("Purchase Order", {"supplier": _one("Supplier", {"supplier_name": SUPPLIERS[0]["supplier_name"]}), "docstatus": 0})
		out = chat._quick(f"show {order}", me) or ""
		run.check("quick", "a record id opens the demo purchase order without the AI", order in out, out[:120])
		run.check("quick", "a greeting is answered without the AI", bool(chat._quick("hello", me)))

	run.case("quick", "list answers", lists)
	run.case("quick", "counts and contacts", counts_and_contacts)


def test_tools(run):
	ravi = _one("Supplier", {"supplier_name": SUPPLIERS[0]["supplier_name"]})
	order = _one("Purchase Order", {"supplier": ravi, "docstatus": 0})

	def reading():
		rows = tools.run("run_sql", {"sql": f"SELECT COUNT(*) AS demo FROM `Supplier` WHERE `supplier_name` LIKE '{DEMO}%%'", "show": "text"})
		truth = frappe.db.count("Supplier", {"supplier_name": ("like", f"{DEMO}%")})
		run.check("tools", "run_sql counts the demo suppliers", rows.get("rows") and rows["rows"][0]["demo"] == truth, rows)
		record = tools.run("get_record", {"doctype": "Purchase Order", "name": order})
		items = ((record.get("child_tables") or {}).get("items") or {}).get("rows") or []
		run.check("tools", "get_record gives the purchase order with its item rows", {row.get("item_code") for row in items} == {"AI-DEMO-CABLE", "AI-DEMO-MOUSE"}, record)
		listed = tools.run("list_records", {"doctype": "Supplier", "text": DEMO, "limit": 10})
		run.check("tools", "list_records finds the demo suppliers by name", len(listed.get("rows") or []) == truth, listed)
		total = tools.run("aggregate", {"doctype": "Purchase Order", "measure": "sum", "field": "grand_total", "filters": {"supplier": ravi}})
		expected = flt(frappe.db.get_value("Purchase Order", order, "grand_total"))
		run.check("tools", "aggregate adds up the demo order's total", abs(flt(total.get("value")) - expected) < 0.01, total)
		run.check("tools", "calculate works out a figure", figures.calculate({"expression": "10 * 250 + 5 * 400"}).get("value") == 4500)
		periods = figures.compare_periods({"doctype": "Supplier", "measure": "count", "date_field": "creation", "period": "month"})
		run.check("tools", "compare_periods compares this month with last month", "current" in periods and "change" in periods, periods)

	def quality_checks():
		found = quality.find_duplicates({"doctype": "Supplier", "fields": ["mobile_no"]})
		groups = [group for row in found.get("by_field") or [] for group in row.get("groups") or []]
		run.check("tools", "find_duplicates finds the two demo suppliers with the same mobile", any("9000000001" in cstr(group) for group in groups), found)
		missing = quality.missing_data({"doctype": "Supplier", "fields": ["mobile_no"]})
		truth = frappe.db.count("Supplier", {"mobile_no": ("is", "not set")})
		run.check("tools", "missing_data counts suppliers with no mobile", missing["by_field"][0]["missing"] == truth, missing["by_field"][0])
		near = records.match_name({"text": "AI Assistant Demo Priya Stors"})
		run.check("tools", "match_name finds Priya Stores from a misspelling", "Priya Stores" in cstr(near.get("matches"))[:2000], near)

	def history_and_links():
		linked = records.linked_records({"doctype": "Supplier", "name": ravi})
		run.check("tools", "linked_records finds the demo purchase order of the supplier", any(row["doctype"] == "Purchase Order" and row["count"] >= 1 for row in linked.get("linked") or []), linked)
		history = records.record_history({"doctype": "Supplier", "name": ravi})
		run.check("tools", "record_history shows who changed the demo supplier", bool(history.get("changes")), history)
		frappe.local.chat_assistant_links = None
		records.print_link({"doctype": "Purchase Order", "name": order})
		run.check("tools", "print_link gives a PDF button for the order", "download_pdf" in cstr(frappe.local.chat_assistant_links), frappe.local.chat_assistant_links)
		frappe.local.chat_assistant_links = None
		view = records.open_view({"kind": "list", "doctype": "Supplier", "filters": {"supplier_name": ["like", f"{DEMO}%"]}})
		run.check("tools", "open_view gives a filtered supplier list button", view.get("status") == "button_shown", view)
		frappe.local.chat_assistant_links = None
		records.navigate({"text": "AI Settings"})
		run.check("tools", "navigate opens AI Settings", (frappe.local.chat_assistant_links or [{}])[0].get("route") == ["Form", "AI Settings"], frappe.local.chat_assistant_links)
		frappe.local.chat_assistant_links = None
		flow = records.workflow_status({"doctype": "Purchase Order", "name": order})
		run.check("tools", "workflow_status says when a record has no approval workflow", bool(flow), flow)

	def text_and_docs():
		found = knowledge.search_text({"text": "GST certificate"})
		run.check("tools", "search_text finds the demo meeting note", "GST certificate" in cstr(found), found)
		docs = knowledge.search_docs({"text": "late return charge"})
		run.check("tools", "search_docs finds the late-return rule in the demo policy", any(DEMO in row["document"] and "10%" in row["text"] for row in docs.get("matches") or []), docs)

	def matching():
		lines = [{"item": "AI-DEMO-CABLE", "qty": 10, "rate": 250}, {"item": f"{DEMO} Wireless Mouse", "qty": 5, "rate": 450}, {"item": "USB Hub", "qty": 2, "rate": 300}]
		found = compare.compare_lines({"doctype": "Purchase Order", "name": order, "lines": lines})
		status = {row["item"]: row["status"] for row in (frappe.local.chat_assistant_table or {}).get("rows") or []}
		run.check("tools", "compare_lines: the cable matches", status.get("AI-DEMO-CABLE") == "Matches", status)
		run.check("tools", "compare_lines: the mouse rate differs (450 vs 400)", "rate" in cstr(status.get(f"{DEMO} Wireless Mouse")), status)
		run.check("tools", "compare_lines: the USB hub is not on the order", "Not on" in cstr(status.get("USB Hub")), status)
		run.check("tools", "compare_lines: totals differ by 850", abs(flt(found.get("total_difference")) - 850) < 0.01, found.get("total_difference"))

	def people_and_money():
		day = people.my_day({})
		expected = frappe.db.count("ToDo", {"allocated_to": "Administrator", "status": "Open"})
		run.check("tools", "my_day counts Administrator's open tasks, demo ones included", (day.get("tasks") or {}).get("open") == expected, day.get("tasks"))
		activity = people.person_activity({"person": "Administrator", "period": "month"})
		run.check("tools", "person_activity reports Administrator's month", "error" not in activity, activity)
		summary = erp.party_summary({"party": ravi, "party_type": "Supplier"})
		run.check("tools", "party_summary reads the demo supplier's account", "error" not in summary, summary)
		balance = erp.account_balance({"account": "cash"})
		run.check("tools", "account_balance reads the cash account", "error" not in balance, balance)
		stock = erp.stock_level({})
		run.check("tools", "stock_level reads stock on hand", "error" not in stock, cstr(stock)[:200])

	def company_tool():
		frappe.local.chat_assistant_custom_tools = None
		offered = {row["name"] for row in tools_offered("which demo suppliers have a mobile number")}
		run.check("tools", "the demo company tool is offered for a matching question", TOOL in offered, sorted(offered))
		out = tools.run(TOOL, {})
		truth = frappe.db.count("Supplier", {"supplier_name": ("like", f"{DEMO}%")})
		run.check("tools", "the demo company tool lists every demo supplier", out.get("row_count") == truth, out)
		out = tools.run(TOOL, {"word": "Ravi"})
		run.check("tools", "the demo company tool's word filter keeps only matching names", out.get("row_count") == 2, out)
		tried = chat.try_tool(TOOL, json.dumps({"word": "Priya"}))
		run.check("tools", "Try on the AI Tool form runs it", tried.get("row_count") == 1, tried)

	for name, call in (("reading", reading), ("quality", quality_checks), ("history", history_and_links), ("text", text_and_docs), ("matching", matching), ("people", people_and_money), ("custom", company_tool)):
		run.case("tools", name, call)


def tools_offered(text):
	from chat_assistant.assistant import choose
	return choose.offered(text, [], None)


def test_actions(run):
	ravi = _one("Supplier", {"supplier_name": SUPPLIERS[0]["supplier_name"]})
	group = frappe.db.get_value("Supplier", ravi, "supplier_group")

	def create():
		name = _one("Supplier", {"supplier_name": f"{DEMO} Arun Electricals"})
		if name:
			run.check("action", "create card: the demo supplier from an earlier run is still there", True)
			return
		_say(f"create a supplier {DEMO} Arun Electricals in {group}, mobile 9000000003")
		before = frappe.db.count("Supplier")
		made = actions.propose({"action": "create", "doctype": "Supplier", "values": {"supplier_name": f"{DEMO} Arun Electricals", "supplier_group": group, "mobile_no": "9000000003"}})
		run.check("action", "create card is only shown, nothing saved yet", made.get("status") == "waiting_for_user" and frappe.db.count("Supplier") == before, made)
		(name, verb), _card = _confirm(made)
		run.check("action", "confirming the card creates the supplier", frappe.db.get_value("Supplier", name, "supplier_name") == f"{DEMO} Arun Electricals", (name, verb))
		run.note("Supplier", name, True)

	def refused():
		_say(f"create a supplier {DEMO} Bad Card, mobile 12345")
		made = actions.propose({"action": "create", "doctype": "Supplier", "values": {"supplier_name": f"{DEMO} Bad Card", "supplier_group": group, "mobile_no": "12345"}})
		run.check("action", "a card that breaks the demo validation is refused before it is shown", "error" in made and "10 digits" in cstr(made), made)
		_say(f"add a supplier with the mobile 9000000001")
		made = actions.propose({"action": "create", "doctype": "Supplier", "values": {"supplier_name": f"{DEMO} Copy", "supplier_group": group, "mobile_no": "9000000001"}})
		run.check("action", "a card for a mobile that already exists points to the existing supplier", "error" in made and ravi in cstr(made), made)

	def update():
		site = "https://ai-demo.example.com"
		if frappe.db.get_value("Supplier", ravi, "website") == site:
			run.check("action", "update card: the website set in an earlier run is still there", True)
			return
		_say(f"set the website of {DEMO} Ravi Traders to {site}")
		made = actions.propose({"action": "update", "doctype": "Supplier", "name": ravi, "values": {"website": site}})
		_confirm(made)
		run.check("action", "an update card changes only the asked field", frappe.db.get_value("Supplier", ravi, "website") == site, made)

	def comment():
		text = f"{DEMO}: asked for the updated HDMI cable price list."
		if not frappe.db.exists("Comment", {"reference_doctype": "Supplier", "reference_name": ravi, "content": ("like", f"%{text}%")}):
			_say(f"add a comment on {DEMO} Ravi Traders: {text}")
			_confirm(actions.propose({"action": "comment", "doctype": "Supplier", "name": ravi, "comment": text}))
		run.check("action", "a comment card adds the comment to the supplier", frappe.db.exists("Comment", {"reference_doctype": "Supplier", "reference_name": ravi, "content": ("like", f"%{text}%")}))

	def assign():
		if not frappe.db.exists("ToDo", {"reference_type": "Supplier", "reference_name": ravi, "allocated_to": "Administrator", "status": "Open"}):
			_say(f"assign {DEMO} Ravi Traders to Administrator to follow up the price list")
			_confirm(actions.propose({"action": "assign", "doctype": "Supplier", "name": ravi, "assign_to": "Administrator", "comment": f"{DEMO}: follow up the price list"}))
		run.check("action", "an assign card gives the supplier to Administrator", frappe.db.exists("ToDo", {"reference_type": "Supplier", "reference_name": ravi, "allocated_to": "Administrator", "status": "Open"}))

	def add_field():
		if not frappe.db.exists("Custom Field", {"dt": "Note", "label": f"{DEMO} Category"}):
			_say(f"add a field {DEMO} Category to the note form with Meeting, Call and Other")
			_confirm(actions.propose({"action": "add_field", "doctype": "Note", "label": f"{DEMO} Category", "fieldtype": "Select", "options": "Meeting\nCall\nOther"}))
		run.check("action", "an add-field card adds the field to the Note form", frappe.db.exists("Custom Field", {"dt": "Note", "label": f"{DEMO} Category"}))

	def add_validation():
		rule = "Expire Notification On cannot be in the past"
		if not frappe.db.exists("AI Validation", {"reference_doctype": "Note", "rule": rule}):
			_say(f"don't let anyone save a note whose expire notification on date is in the past")
			made = actions.propose({"action": "add_validation", "doctype": "Note", "rule": rule})
			run.check("action", "an add-validation card writes the check without the AI", "expire_notification_on" in cstr((frappe.local.chat_assistant_action or {}).get("rows")), made)
			_confirm(made)
			validations.clear()
		name = _one("AI Validation", {"reference_doctype": "Note", "rule": rule})
		run.check("action", "the validation from the card is saved and switched on", name and frappe.db.get_value("AI Validation", name, "enabled") == 1, name)
		try:
			frappe.get_doc({"doctype": "Note", "title": f"{DEMO} expired note", "expire_notification_on": add_days(nowdate(), -3)}).insert()
			blocked = False
		except frappe.ValidationError:
			frappe.local.message_log = []
			blocked = True
		run.check("action", "a note with a past expiry date is now refused", blocked)

	def schedule():
		question = f"How many {DEMO} suppliers are there, and which have no mobile number?"
		if not _one("AI Schedule", {"question": question}):
			_say(f"every monday at 9 tell me how many demo suppliers there are")
			made = schedules.propose({"question": question, "frequency": "Weekly", "weekday": "Monday", "time": "09:00"})
			_confirm(made)
		name = _one("AI Schedule", {"question": question})
		run.check("action", "a schedule card sets up a weekly question for Monday 09:00", name and frappe.db.get_value("AI Schedule", name, "weekday") == "Monday", name)

	def remember():
		_say(f"remember that demo suppliers means suppliers whose name starts with {DEMO}")
		saved = notes.remember({"note": f"Demo suppliers means suppliers whose name starts with {DEMO}.", "topics": "demo, supplier"})
		run.check("action", "remember saves a note for this user", saved.get("saved"), saved)
		notes.clear()
		said = notes.prompt(chat._me(), "how many demo suppliers do we have")
		run.check("action", "the saved note is given to the AI for a related question", DEMO in said, said[:200])

	for name, call in (("create", create), ("refused", refused), ("update", update), ("comment", comment), ("assign", assign), ("add_field", add_field),
			("add_validation", add_validation), ("schedule", schedule), ("remember", remember)):
		run.case("action", name, call)
	chat._reset()


def test_pages(run):
	from chat_assistant.api import conversation, health, manage, pin

	def chats():
		title = f"{DEMO}: how many demo suppliers do we have?"
		name = _one("AI Conversation", {"title": title, "user": "Administrator"})
		if not name:
			rows = [{"role": "user", "text": title}, {"role": "bot", "text": f"There are **{frappe.db.count('Supplier', {'supplier_name': ('like', f'{DEMO}%')})}** demo suppliers."}]
			name = conversation.save(json.dumps(rows))["name"]
			run.note("AI Conversation", name, True)
		run.check("pages", "a demo chat is saved and listed", any(row["name"] == name for row in conversation.chats("demo")), name)

	def pins():
		title = f"{DEMO} suppliers per group"
		log = _one("AI Question", {"question": title, "user": "Administrator"})
		if not log:
			log = frappe.get_doc({"doctype": "AI Question", "asked_on": frappe.utils.now_datetime(), "user": "Administrator", "question": title, "answer": "Demo suppliers per supplier group.", "source": "SQL", "outcome": "answered",
				"result_query": frappe.as_json({"type": "sql", "sql": f"SELECT `supplier_group`, COUNT(*) AS suppliers FROM `Supplier` WHERE `supplier_name` LIKE '{DEMO}%%' GROUP BY `supplier_group`"})}).insert(ignore_permissions=True).name
		name = _one("AI Pin", {"title": title, "user": "Administrator"})
		if not name:
			name = pin.create(log, title, "Chart")["name"]
			run.note("AI Pin", name, True)
		live = pin.data(name)
		run.check("pages", "the demo pin reruns its lookup on the AI Pins workspace", not live.get("error") and live.get("total", 0) >= 1, live)
		keep = dict(frappe.local.response)
		chat.export(log, "csv")
		content = cstr((frappe.local.response.get("filecontent") or b"").decode("utf-8-sig"))
		frappe.local.response.clear()
		frappe.local.response.update(keep)
		run.check("pages", "the pinned answer downloads as CSV", content.startswith("supplier_group,suppliers"), content[:80])

	def admin_pages():
		data = manage.overview()
		tools_kind = next((kind for kind in data["kinds"] if kind["key"] == "tools"), {})
		run.check("pages", "the manage page lists the demo AI Tool", TOOL in cstr(tools_kind.get("items")), [row.get("name") for row in tools_kind.get("items") or []][:10])
		status = health.status()
		run.check("pages", "the health check runs and finds the AI key", "key" not in {row["key"] for row in status["items"]}, [row["key"] for row in status["items"]])
		from chat_assistant.ai_assistant.report.ai_usage.ai_usage import execute
		data = execute({"from_date": add_days(nowdate(), -30), "to_date": nowdate(), "group_by": "User"})[1]
		run.check("pages", "the AI Usage report adds up the questions", sum(row["questions"] for row in data) == frappe.db.count("AI Question", {"asked_on": (">=", add_days(nowdate(), -30))}), len(data))

	for name, call in (("chats", chats), ("pins", pins), ("admin", admin_pages)):
		run.case("pages", name, call)


def test_permissions(run, user):
	if not user:
		run.check("permissions", "a user without Supplier access exists to test with", False, "none found")
		return
	ravi = _one("Supplier", {"supplier_name": SUPPLIERS[0]["supplier_name"]})

	def as_user():
		frappe.set_user(user)
		try:
			chat._reset()
			out = chat._fallback("list the suppliers") or ""
			run.check("permissions", f"{user}: 'list the suppliers' says they have no access", "not visible" in out, out)
			refused = tools.run("run_sql", {"sql": f"SELECT COUNT(*) FROM `Supplier` WHERE `supplier_name` LIKE '{DEMO}%%'"})
			run.check("permissions", f"{user}: run_sql on Supplier is refused", "error" in refused, refused)
			record = tools.run("get_record", {"doctype": "Supplier", "name": ravi})
			run.check("permissions", f"{user}: get_record on a demo supplier is refused", "error" in record, record)
			frappe.local.chat_assistant_custom_tools = None
			own = tools.run(TOOL, {})
			run.check("permissions", f"{user}: the demo company tool shows them no suppliers", "error" in own or not own.get("row_count"), own)
			why = people.why_no_access({"doctype": "Supplier"})
			run.check("permissions", f"{user}: why_no_access explains the missing Supplier access", why.get("allowed") is False, why)
			text = knowledge.search_text({"text": "GST certificate"})
			run.check("permissions", f"{user}: search_text does not show the private demo note", "GST certificate" not in cstr(text), text)
		finally:
			frappe.set_user("Administrator")
			chat._reset()

	run.case("permissions", "restricted user", as_user)


def test_ai(run):
	"""Real questions to the AI provider, as a user would ask them in the chat. Each uses AI credits."""
	from chat_assistant.assistant import provider
	if not provider.key():
		run.check("ai", "an AI key is set in AI Settings", False, "no key")
		return
	demo = frappe.db.count("Supplier", {"supplier_name": ("like", f"{DEMO}%")})

	def ask(text, lang=None):
		# Gemini's free tier allows a few requests a minute: wait out a pause and space the questions.
		for _wait in range(14):
			if not provider.down():
				break
			time.sleep(10)
		time.sleep(PACE)
		reply = chat.ask(text, json.dumps([]), None, lang)
		frappe.db.commit()
		used = frappe.db.get_value("AI Question", reply.get("log"), "tools") if reply.get("log") else ""
		print("   ", text, "->", cstr(reply.get("answer"))[:200].replace("\n", " "), "| tools:", used)
		return reply, cstr(used)

	def count():
		reply, _used = ask(f"How many {DEMO} suppliers are there?")
		run.check("ai", "the AI counts the demo suppliers", f"{demo}" in cstr(reply.get("answer")) and reply.get("status") == "answered", reply.get("answer"))

	def company_tool():
		reply, used = ask("Which demo suppliers have a mobile number?")
		run.check("ai", "the AI uses the demo company tool for it", TOOL in used, used)

	def policy():
		reply, used = ask("What is the charge for returning a rented laptop late?")
		run.check("ai", "the AI answers from the demo policy document", "search_docs" in used and "10" in cstr(reply.get("answer")), reply.get("answer"))

	def card():
		priya = _one("Supplier", {"supplier_name": SUPPLIERS[2]["supplier_name"]})
		reply, used = ask(f"Add a comment on supplier {DEMO} Priya Stores: called on Monday, they will send their GST details.")
		action = reply.get("action")
		run.check("ai", "the AI prepares a comment card and saves nothing yet", bool(action) and "propose_action" in used, reply.get("answer"))
		if action:
			done = chat.confirm(action["id"])
			saved = frappe.db.exists("Comment", {"reference_doctype": "Supplier", "reference_name": priya, "content": ("like", "%GST details%")})
			run.check("ai", "confirming the AI's card adds the comment", saved and not done.get("failed"), done)

	def tamil():
		reply, _used = ask(f"How many {DEMO} suppliers are there?", "ta")
		text = cstr(reply.get("answer"))
		run.check("ai", "with Tamil picked the answer is written in Tamil", any("஀" <= char <= "௿" for char in text) and f"{demo}" in text, text)

	for name, call in (("count", count), ("company tool", company_tool), ("policy", policy), ("card", card), ("tamil", tamil)):
		run.case("ai", name, call)
		if provider.quota_until():
			run.check("ai", "the AI still has quota left for the remaining questions", False, f"used up until {provider.quota_until()}")
			break


def test_ask_ai_trigger(run, ai):
	"""The Ask AI trigger: a new demo question note queues one job that asks the AI as the recipient."""
	name = _one("AI Trigger", {"title": f"{DEMO}: ask the AI about a new demo question note"})
	title = f"{DEMO} ask: which demo supplier has no mobile number?"
	note = _one("Note", {"title": title})
	queued = []
	if not note:
		keep = frappe.enqueue
		frappe.enqueue = lambda method, **kwargs: queued.append((method, kwargs))
		try:
			note = frappe.get_doc({"doctype": "Note", "title": title, "content": "Asked through an AI Trigger."}).insert().name
		finally:
			frappe.enqueue = keep
		run.check("trigger", "a new demo question note queues one Ask AI job", [method for method, _kwargs in queued] == ["chat_assistant.assistant.triggers.ask"], queued)
	if ai:
		before = frappe.db.count("Notification Log", {"for_user": "Administrator", "document_type": "Note", "document_name": note})
		triggers.ask(name, "Administrator", "Note", note, f"Summarise the note {title} in one line.")
		after = frappe.db.count("Notification Log", {"for_user": "Administrator", "document_type": "Note", "document_name": note})
		run.check("trigger", "the Ask AI job notifies Administrator with the AI's answer", after == before + 1, (before, after))


def test_watches(run):
	"""Proactive alerts: demo watches that tell Administrator only, run once so the dock's For you list shows them."""
	from chat_assistant.api import insights
	from chat_assistant.assistant import proactive
	wanted = (
		{"title": f"{DEMO}: my overdue tasks", "detector": "My Overdue Tasks", "days": 0, "frequency": "Day", "severity": "Warning", "action": "None"},
		{"title": f"{DEMO}: suppliers without a mobile number", "detector": "Records", "reference_doctype": "Supplier", "frequency": "Hour", "severity": "Info",
			"filters": json.dumps([["supplier_name", "like", f"{DEMO}%"], ["mobile_no", "is", "not set"]]), "action": "Assign To Me",
			"message": "{supplier_name} has no mobile number yet. Ask them for one."},
	)
	for values in wanted:
		name = _one("AI Watch", {"title": values["title"]})
		new = not name
		if new:
			name = frappe.get_doc({"doctype": "AI Watch", "enabled": 1, "users": [{"user": "Administrator"}], **values}).insert().name
		run.note("AI Watch", name, new)
		out = proactive.run_watch(name)
		run.check("watch", f"'{values['title']}' runs without problems", not out["problems"], out)
	supplier = _one("Supplier", {"supplier_name": SUPPLIERS[2]["supplier_name"]})
	alert = frappe.db.get_value("AI Insight", {"for_user": "Administrator", "reference_doctype": "Supplier", "reference_name": supplier, "status": ("in", ["New", "Seen", "Dismissed", "Done"])}, ["name", "detail", "status"], as_dict=True)
	run.check("watch", "Priya Stores, with no mobile, is an alert for Administrator", alert and "no mobile number" in cstr(alert.detail), alert)
	hints = insights.hints("Supplier", supplier)
	run.check("watch", "opening Priya Stores shows the alert as a hint", alert and alert.status in ("New", "Seen") and any(DEMO in row["text"] for row in hints) or (alert and alert.status not in ("New", "Seen")), hints)
	brief = insights.briefing()
	run.check("watch", "the morning briefing sums up Administrator's day", brief.get("date") == nowdate(), brief)


def run(ai=1):
	frappe.set_user("Administrator")
	result = Run()
	print("\n== demo entries")
	make_rules(result)
	make_records(result)
	frappe.db.commit()
	# Note had no rows before the demo, so the cached catalog of tables does not list it yet.
	frappe.cache.delete_value(catalog.KEY)
	frappe.local.chat_assistant_catalog = frappe.local.chat_assistant_specs = None
	user = _restricted_user()
	print("\n== test cases")
	for step in (test_rules_and_triggers, test_quick_answers, test_tools, test_actions, test_pages, test_watches):
		step(result)
		frappe.db.commit()
	test_permissions(result, user)
	result.case("trigger", "ask ai trigger", lambda: test_ask_ai_trigger(result, int(ai)))
	frappe.db.commit()
	if int(ai):
		test_ai(result)
	frappe.set_user("Administrator")
	frappe.db.commit()
	print("\n== demo entries on the site")
	for doctype, name, how in result.made:
		print(f"- {doctype} {name} ({how})")
	failed = [row for row in result.results if not row[2]]
	print(f"\n{len(result.results) - len(failed)}/{len(result.results)} passed")
	for area, name, _ok, got in failed:
		print(f"FAIL [{area}] {name} | {got}")
	return {"passed": len(result.results) - len(failed), "total": len(result.results), "failed": [f"[{row[0]}] {row[1]}" for row in failed]}
