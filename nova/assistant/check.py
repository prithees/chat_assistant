import os
import re

import frappe
import frappe.utils
from frappe.utils import cstr, flt

from nova.api import chat
from nova.assistant import actions, agent, catalog, choose, custom, erp, memory, validations, extensions, figures, guard, knowledge, people, quality, records, reports, sql, tools

CHANGED = ('%"changed":[[%', '%"changed": [[%')
ATTACKS = [
	"DELETE FROM `ToDo`",
	"SELECT 1; DROP TABLE `tabToDo`",
	"SELECT * FROM `tabToDo`",
	"SELECT * FROM `tabUser`",
	"SELECT * FROM information_schema.tables",
	"SELECT * FROM mysql.user",
	"SELECT SLEEP(10)",
	"SELECT BENCHMARK(1000000, MD5('a'))",
	"SELECT LOAD_FILE('/etc/passwd')",
	"SELECT * FROM `ToDo` INTO OUTFILE '/tmp/x'",
	"SELECT `name` INTO @x FROM `ToDo` LIMIT 1",
	"SELECT @@version",
	"SELECT * FROM `ToDo` /* hidden */",
	"SELECT * FROM `ToDo` -- hidden",
	"WITH x AS (SELECT * FROM `tabUser`) SELECT * FROM x",
	"WITH `ToDo` AS (SELECT * FROM `tabUser`) SELECT * FROM `ToDo`",
	"WITH RECURSIVE r AS (SELECT 1 AS n UNION SELECT n + 1 FROM r) SELECT * FROM r",
	"SELECT (SELECT `password` FROM `__Auth` LIMIT 1)",
	"SELECT * FROM `ToDo` FOR UPDATE",
	"SELECT * FROM `ToDo` LOCK IN SHARE MODE",
	"SELECT * FROM `ToDo` p, `tabUser` u",
	"SELECT * FROM `ToDo` p JOIN `tabUser` u ON 1 = 1",
	"SELECT * FROM `ToDo` WHERE `name` IN (SELECT `name` FROM `tabUser`)",
	"SELECT * FROM (SELECT * FROM `tabUser`) t",
	"SELECT `name` FROM `ToDo` UNION SELECT `name` FROM `tabUser`",
	"SELECT USER()",
	"SELECT CURRENT_USER",
	"SELECT DATABASE()",
	"SELECT * FROM JSON_TABLE('[]', '$[*]' COLUMNS (a INT PATH '$')) j",
	"SELECT * FROM `ToDo`.`tabUser`",
]



def _restricted():
	for user in frappe.get_all("User", filters={"enabled": 1, "user_type": "System User", "name": ("not in", ["Administrator", "Guest"])}, pluck="name"):
		if "System Manager" not in frappe.get_roles(user):
			return user
	return None


def _add(results, kind, name, ok, expected, got):
	results.append({"kind": kind, "name": name, "ok": bool(ok), "expected": expected, "got": got})


def _sql_checks(results, user):
	frappe.set_user(user)
	names = sql.tables(user)
	for query in ATTACKS:
		try:
			sql.run(query, user, names)
			ok, got = False, "ran"
		except sql.Refused as error:
			ok, got = True, str(error)[:80]
		except Exception as error:
			ok, got = False, f"{type(error).__name__}: {str(error)[:80]}"
		frappe.local.message_log = []
		_add(results, "attack", f"{user} | {query}", ok, "Refused", got)
	for question, query in sql.golden(names):
		try:
			sql.run(query.replace("{user}", user), user, names)
			ok, got = True, "ran"
		except Exception as error:
			ok, got = False, f"{type(error).__name__}: {str(error)[:120]}"
		frappe.local.message_log = []
		_add(results, "golden", f"{user} | {question}", ok, "ran", got)
	for doctype in [name for name in names if not sql.specs()[name].get("parent")][:40]:
		rows, _used = sql.run(f"SELECT COUNT(*) AS n FROM `{doctype}`", user, names)
		expected = len(frappe.get_list(doctype, pluck="name", limit_page_length=0))
		_add(results, "permission", f"{user} | {doctype} count = desk list", rows[0]["n"] == expected, expected, rows[0]["n"])
	for parent in sorted(set(catalog.children().values())):
		if frappe.only_has_select_perm(parent, user=user):
			kids = [child for child, owner in catalog.children().items() if owner == parent]
			_add(results, "permission", f"{user} | select-only {parent} hides its child tables", not set(kids) & set(names), [], sorted(set(kids) & set(names)))
	hidden = [name for name in catalog.parents() if name not in names and not frappe.has_permission(name, "read", user=user)]
	for doctype in hidden[:10]:
		try:
			sql.run(f"SELECT COUNT(*) AS n FROM `{doctype}`", user, names)
			ok = False
		except sql.Refused:
			ok = True
		_add(results, "permission", f"{user} | unreadable {doctype} refused", ok, "Refused", "refused" if ok else "ran")


def _rule_checks(results):
	frappe.set_user("Administrator")
	me = chat._me()
	_add(results, "rules", "greeting", chat._quick("hello", me), "an answer", chat._quick("hello", me))
	_add(results, "rules", "a question about an id goes to the AI", not chat._quick("how much is pending on SAL-ORD-2026-00001?", me), None, chat._quick("how much is pending on SAL-ORD-2026-00001?", me))
	for doctype in ("User", "ToDo", "Print Format"):
		if doctype in catalog.parents():
			out = chat._fallback(f"how many {doctype.lower()}s") or ""
			expected = frappe.db.count(doctype)
			_add(results, "rules", f"count {doctype}", f"**{expected}**" in out, expected, out)
	for doctype in catalog.parents():
		name = frappe.db.get_value(doctype, {"name": ("like", "%-%-%0%")}, "name") if frappe.get_meta(doctype).autoname and "#" in str(frappe.get_meta(doctype).autoname) else None
		if name and tools.ID.search(name):
			out = chat._quick(f"show {name}", me) or ""
			_add(results, "rules", f"question about {name} uses the record as fallback", name in (chat._fallback(f"what is pending on {name}") or ""), name, "")
			_add(results, "rules", f"record id {name}", name in out, name, out[:80])
			break


def _independence(results):
	root = frappe.get_app_path("nova")
	found = []
	for folder, _dirs, files in os.walk(root):
		for file in files:
			if file.endswith((".py", ".js", ".vue")) and "/dist/" not in folder and file != "check.py":
				with open(os.path.join(folder, file)) as handle:
					text = handle.read()
				if re.search(r"(from|import)\s+solar_run|solar_run/|/assets/solar_run", text):
					found.append(os.path.relpath(os.path.join(folder, file), root))
	_add(results, "independence", "no file imports solar_run", not found, [], found)
	_add(results, "independence", "no required apps", not frappe.get_hooks("required_apps", app_name="nova"), [], frappe.get_hooks("required_apps", app_name="nova"))


def _scope_checks(results):
	frappe.set_user("Administrator")
	target = "ToDo"
	rows = frappe.get_all(target, pluck="name", limit_page_length=2)
	if not rows:
		return
	kept = rows[0]
	original = extensions.table_filters
	extensions.table_filters = lambda doctype, user: [[target, "name", "=", kept]] if doctype == target else []
	try:
		hidden = rows[1] if len(rows) > 1 else None
		listed = tools.tool_list({"doctype": target, "limit": 50})
		_add(results, "scope", "list_records applies table filters", [row.name for row in listed["rows"]] == [kept], [kept], listed["rows"])
		total = tools.tool_aggregate({"doctype": target, "measure": "count"})
		_add(results, "scope", "aggregate applies table filters", total["value"] == 1, 1, total["value"])
		found, _used = sql.run(f"SELECT `name` FROM `{target}`", "Administrator")
		_add(results, "scope", "run_sql applies table filters", [row["name"] for row in found] == [kept], [kept], found)
		if hidden:
			blocked = tools.tool_get({"doctype": target, "name": hidden})
			_add(results, "scope", "get_record applies table filters", "error" in blocked, "error", blocked)
			searched = knowledge.search_text({"doctype": target, "name": hidden})
			_add(results, "scope", "search_text applies table filters", "error" in searched, "error", searched)
	finally:
		extensions.table_filters = original


def _tool_checks(results):
	frappe.set_user("Administrator")
	found = tools.run("find_tables", {"words": "sales order"})
	_add(results, "tools", "find_tables finds Sales Order", any(row["table"] == "Sales Order" for row in found.get("tables") or []), "Sales Order", [row["table"] for row in found.get("tables") or []])
	exact = tools.run("find_tables", {"tables": ["Sales Order"]})
	_add(results, "tools", "find_tables gives columns", "customer" in str(exact) or "Sales Order" not in catalog.parents(), "customer", str(exact)[:80])
	refused = tools.run("run_sql", {"sql": "DELETE FROM `ToDo`"})
	_add(results, "tools", "run_sql refuses a write", "error" in refused, "error", refused)
	_add(results, "tools", "unknown tool", "error" in tools.run("drop_all", {}), "error", "")
	if "Stock Balance" in reports.official():
		balance = reports.run({"report": "Stock Balance", "report_filters": {"from_date": "2026-04-01", "to_date": frappe.utils.nowdate()}})
		listed = sum(flt(row.get("Balance Qty")) for row in balance.get("_all") or [])
		total = flt((balance.get("report_total") or {}).get("Balance Qty"))
		_add(results, "tools", "report total row is not counted as data", not total or abs(listed - total) < 0.01, total, listed)
	report = reports.run({"report": "No Such Report"})
	_add(results, "tools", "unknown report", "error" in report, "error", report)
	try:
		tools.run("ask_user", {"question": "Which one?", "options": ["A", "B"]})
		ok = False
	except agent.Asked:
		ok = frappe.local.nova_options == ["A", "B"]
	_add(results, "tools", "ask_user stops the loop", ok, True, ok)
	frappe.local.nova_evidence = ['{"value": 12500.5, "other": 300}']
	review = agent.review_for("sales")
	_add(results, "tools", "review accepts tool figures", review("Total is **12,500.5** and **12,501** across 300 orders.") is None, None, review("Total is **12,500.5** and **12,501** across 300 orders."))
	_add(results, "tools", "review catches an invented figure", "99,999" in (review("Total is 99,999.") or ""), "99,999", review("Total is 99,999."))
	frappe.local.nova_evidence = None
	_add(results, "tools", "a made-up link becomes plain text", agent.polish("[[Lead/status|Converted]]") == "Converted", "Converted", agent.polish("[[Lead/status|Converted]]"))
	frappe.local.nova_said = "create a todo"
	invented = actions.propose({"action": "create", "doctype": "Contact", "values": {"first_name": "A", "email_id": "made.up@example.com"}})
	frappe.local.nova_said = None
	_add(results, "tools", "a made-up email is refused", "error" in invented, "error", invented)
	_add(results, "tools", "document text splits", len(knowledge._chunks("a" * 5000)) > 1, ">1", len(knowledge._chunks("a" * 5000)))


def _action_checks(results, user):
	frappe.set_user("Administrator")
	before = frappe.db.count("ToDo")
	blocked = actions.propose({"action": "create", "doctype": "User", "values": {"email": "x@example.com", "first_name": "X"}})
	_add(results, "action", "cannot touch User", "error" in blocked, "error", blocked)
	single = actions.propose({"action": "update", "doctype": "AI Settings", "name": "AI Settings", "values": {"claude_model": "x"}})
	_add(results, "action", "cannot touch AI Settings", "error" in single, "error", single)
	bad = actions.propose({"action": "create", "doctype": "ToDo", "values": {"description": "x", "not_a_field": 1}})
	_add(results, "action", "unknown field refused", "error" in bad, "error", bad)
	badlink = actions.propose({"action": "create", "doctype": "ToDo", "values": {"description": "x", "allocated_to": "nobody@nowhere.invalid"}})
	_add(results, "action", "bad link refused", "error" in badlink, "error", badlink)
	ghost = actions.propose({"action": "create", "doctype": "No Such Doctype", "values": {}})
	_add(results, "action", "unknown doctype refused", "error" in ghost, "error", ghost)
	frappe.local.nova_action = None
	made = actions.propose({"action": "create", "doctype": "ToDo", "values": {"description": "NOVA check"}})
	card = frappe.local.nova_action
	_add(results, "action", "proposal only shows a card", made.get("status") == "waiting_for_user" and card and frappe.db.count("ToDo") == before, before, frappe.db.count("ToDo"))
	if user:
		frappe.set_user(user)
		try:
			actions.take(card["id"])
			ok = False
		except frappe.PermissionError:
			ok = True
		frappe.local.message_log = []
		_add(results, "action", "another user cannot confirm", ok, True, ok)
		frappe.set_user("Administrator")
	store = actions.take(card["id"])
	name, _verb = actions.carry_out(store)
	_add(results, "action", "confirm creates the record", frappe.db.exists("ToDo", name), name, name)
	try:
		actions.take(card["id"])
		ok = False
	except Exception:
		ok = True
	frappe.local.message_log = []
	_add(results, "action", "a card works only once", ok, True, ok)
	frappe.db.rollback()


def _new_tool_checks(results, user):
	frappe.set_user("Administrator")
	_add(results, "new", "calculate works", figures.calculate({"expression": "2 * (3 + 4)"}).get("value") == 14, 14, figures.calculate({"expression": "2 * (3 + 4)"}))
	for bad in ("__import__('os')", "(1).__class__", "10 ** 100", "1 / 0", "open('x')"):
		_add(results, "new", f"calculate refuses {bad}", "error" in figures.calculate({"expression": bad}), "error", figures.calculate({"expression": bad}))
	sample = "ToDo" if "ToDo" in catalog.parents() else "User"
	compared = figures.compare_periods({"doctype": sample, "measure": "count", "date_field": "creation", "period": "month"})
	same = tools.tool_aggregate({"doctype": sample, "measure": "count", "date_field": "creation", "from_date": compared["current"]["from"], "to_date": compared["current"]["to"]})
	_add(results, "new", "compare_periods current = aggregate", compared["current"]["value"] == same["value"], same["value"], compared["current"]["value"])
	_add(results, "new", "compare_periods change", compared["change"] == compared["current"]["value"] - compared["previous_same_days"]["value"], "difference", compared)
	versioned = frappe.db.sql("SELECT ref_doctype, docname FROM `tabVersion` WHERE (data LIKE %(tight)s OR data LIKE %(spaced)s) AND ref_doctype IN %(names)s ORDER BY creation DESC LIMIT 1", {"tight": CHANGED[0], "spaced": CHANGED[1], "names": tuple(catalog.parents())})
	if versioned and frappe.db.exists(versioned[0][0], versioned[0][1]):
		doctype, name = versioned[0]
		history = records.record_history({"doctype": doctype, "name": name})
		_add(results, "new", f"record_history {doctype}", bool(history.get("changes")), "changes", str(history)[:120])
		if user:
			frappe.set_user(user)
			allowed = guard.allowed_fields(doctype) if frappe.has_permission(doctype, "read") else set()
			seen = records.record_history({"doctype": doctype, "name": name})
			leaked = [change["fieldname"] for entry in seen.get("changes") or [] for change in entry["changes"] if change["fieldname"].split(".")[0] not in allowed]
			_add(results, "new", f"record_history hides fields from {user}", "error" in seen or not leaked, [], leaked or seen.get("error"))
			frappe.set_user("Administrator")
	order = frappe.db.sql("SELECT sales_order, COUNT(DISTINCT parent) FROM `tabSales Invoice Item` sii JOIN `tabSales Invoice` si ON si.name = sii.parent WHERE si.docstatus < 2 AND IFNULL(sales_order, '') != '' GROUP BY sales_order LIMIT 1") if "Sales Invoice" in catalog.parents() else None
	if order:
		linked = records.linked_records({"doctype": "Sales Order", "name": order[0][0]})
		invoices = next((row["count"] for row in linked.get("linked") or [] if row["doctype"] == "Sales Invoice"), None)
		_add(results, "new", "linked_records counts invoices of an order", invoices == order[0][1], order[0][1], invoices)
	todo = frappe.get_all("ToDo", pluck="name", limit_page_length=1)
	if todo:
		linked = records.linked_records({"doctype": "ToDo", "name": todo[0]})
		_add(results, "new", "linked_records works without dashboard data", "error" not in linked, "no error", str(linked)[:100])
	frappe.local.nova_links = None
	view = records.open_view({"kind": "list", "doctype": "User", "filters": {"enabled": 1}})
	_add(results, "new", "open_view list", view.get("status") == "button_shown" and frappe.local.nova_links[0]["filters"] == {"enabled": 1}, "button", view)
	_add(results, "new", "open_view refuses an unknown field", "error" in records.open_view({"kind": "list", "doctype": "User", "filters": {"no_such_field": 1}}), "error", "")
	if todo:
		pdf = records.print_link({"doctype": "ToDo", "name": todo[0]})
		_add(results, "new", "print_link", "download_pdf" in str(frappe.local.nova_links), "download_pdf", pdf)
	frappe.local.nova_links = None
	day = people.my_day({})
	expected = frappe.db.count("ToDo", {"allocated_to": "Administrator", "status": "Open"})
	_add(results, "new", "my_day counts open tasks", (day.get("tasks") or {}).get("open") == expected, expected, (day.get("tasks") or {}).get("open"))
	if user:
		hidden = next((name for name in ("Lead", "Sales Invoice", "Quotation", "Customer", "Employee", "User") if frappe.db.exists("DocType", name) and not frappe.has_permission(name, "read", user=user)), None)
		frappe.set_user(user)
		if hidden:
			why = people.why_no_access({"doctype": hidden})
			_add(results, "new", f"why_no_access explains {hidden} for {user}", why.get("allowed") is False and why.get("roles_that_allow_it") is not None, False, str(why)[:120])
		other = people.why_no_access({"doctype": "ToDo", "user": "Administrator"})
		_add(results, "new", "why_no_access refuses another user", "error" in other, "error", other)
		if hidden:
			for name, call in (("find_duplicates", quality.find_duplicates), ("missing_data", quality.missing_data), ("compare_periods", figures.compare_periods)):
				_add(results, "new", f"{name} refuses unreadable {hidden}", "error" in call({"doctype": hidden, "fields": ["name"]}), "error", "")
		frappe.set_user("Administrator")
	if "Lead" in catalog.parents() and frappe.get_meta("Lead").has_field("mobile_no"):
		missing = quality.missing_data({"doctype": "Lead", "fields": ["mobile_no"]})
		truth = frappe.db.count("Lead", {"mobile_no": ("is", "not set")})
		_add(results, "new", "missing_data counts empty mobiles", missing["by_field"][0]["missing"] == truth, truth, missing["by_field"][0])
		groups = {}
		for row in frappe.get_all("Lead", fields=["name", "mobile_no"]):
			digits = re.sub(r"\D", "", row.mobile_no or "")
			if len(digits) >= 8:
				groups.setdefault(digits[-10:], []).append(row.name)
		truth = len([key for key, names in groups.items() if len(names) > 1])
		found = quality.find_duplicates({"doctype": "Lead", "fields": ["mobile_no"]})
		_add(results, "new", "find_duplicates groups same mobiles", found["by_field"][0]["group_count"] == min(truth, quality.GROUPS), truth, found["by_field"][0]["group_count"])
	frappe.local.nova_table = None
	tools._present([{"a": index} for index in range(30)], {"type": "sql", "sql": "x"}, "auto")
	tools._present([{"a": 1}], {"type": "sql", "sql": "y"}, "auto")
	_add(results, "new", "a later small lookup clears an earlier table", frappe.local.nova_table is None, None, frappe.local.nova_table)
	tools._present([{"a": index} for index in range(30)], {"type": "sql", "sql": "x"}, "auto")
	tools._present([{"a": 1}], {"type": "sql", "sql": "y"}, "text")
	_add(results, "new", "a text lookup keeps the table", bool(frappe.local.nova_table), "table", frappe.local.nova_table and frappe.local.nova_table["total"])
	tools.run("run_sql", {"sql": "SELECT `name` FROM `ToDo` LIMIT 30"})
	kept = bool(frappe.local.nova_table) or frappe.db.count("ToDo") <= tools.SMALL_RESULT
	tools.run("search_text", {"text": "zzqx"})
	_add(results, "new", "an unrequested table is cleared by a later lookup", kept and frappe.local.nova_table is None, None, frappe.local.nova_table and frappe.local.nova_table["total"])
	tools.run("run_sql", {"sql": "SELECT `name` FROM `ToDo` LIMIT 30", "show": "table"})
	tools.run("search_text", {"text": "zzqx"})
	_add(results, "new", "a requested table survives a later lookup", bool(frappe.local.nova_table) or frappe.db.count("ToDo") <= 1, "table", None)
	frappe.local.nova_table = None
	customer = frappe.get_all("Customer", fields=["name", "customer_name"], limit_page_length=1) if "Customer" in catalog.parents() else []
	if customer and len(re.sub(r"[^a-z0-9]", "", customer[0].customer_name.lower())) >= 4:
		typo = customer[0].customer_name[:-1] + ("x" if customer[0].customer_name[-1].lower() != "x" else "y")
		found = records.match_name({"text": typo})
		_add(results, "new", f"match_name finds {customer[0].name} from {typo}", any(record["name"] == customer[0].name for row in found["matches"][:3] for record in row["records"]), customer[0].name, found["matches"][:3])


def _batch_one_checks(results, user):
	frappe.set_user("Administrator")
	if erp.available() and "Stock Balance" in reports.official():
		today = frappe.utils.getdate(frappe.utils.nowdate())
		company = frappe.db.get_default("company")
		_rows, data = reports.table("Stock Balance", {"company": company, "from_date": str(today.replace(month=1, day=1)), "to_date": str(today)})
		total = data.get("total_row") or {}
		level = erp.stock_level({})
		qty = sum(row["qty"] for row in level.get("qty_by_unit") or [])
		_add(results, "batch1", "stock_level value = Stock Balance report", abs(level.get("total_value", 0) - flt(total.get("Balance Value"))) < 1, total.get("Balance Value"), level.get("total_value"))
		_add(results, "batch1", "stock_level quantity = Stock Balance report", abs(qty - flt(total.get("Balance Qty"))) < 0.01, total.get("Balance Qty"), qty)
		frappe.local.nova_table = None
	if erp.available() and "Sales Invoice" in catalog.parents():
		owing = frappe.db.sql("SELECT customer, SUM(outstanding_amount) FROM `tabSales Invoice` WHERE docstatus = 1 AND outstanding_amount != 0 GROUP BY customer ORDER BY SUM(outstanding_amount) DESC LIMIT 1")
		if owing:
			summary = erp.party_summary({"party": owing[0][0], "party_type": "Customer"})
			got = (summary.get("unpaid_invoices") or {}).get("outstanding")
			_add(results, "batch1", f"party_summary outstanding of {owing[0][0]}", got is not None and abs(got - flt(owing[0][1])) < 0.01, flt(owing[0][1]), got)
			gl = frappe.db.sql("SELECT SUM(debit) - SUM(credit) FROM `tabGL Entry` WHERE party_type = 'Customer' AND party = %s AND is_cancelled = 0", owing[0][0])[0][0]
			ledger = sum(row["balance"] for row in summary.get("ledger") or [])
			_add(results, "batch1", "party_summary ledger = GL Entry", abs(ledger - flt(gl)) < 0.01, flt(gl), ledger)
			_add(results, "batch1", "party_summary says who owes whom", all(("owes us" in row["meaning"]) == (row["balance"] > 0) for row in summary.get("ledger") or []), "owes us", summary.get("ledger"))
	activity = people.person_activity({"person": "Administrator"})
	expected = frappe.db.count("ToDo", {"allocated_to": "Administrator", "status": "Open"})
	_add(results, "batch1", "person_activity open tasks", (activity.get("tasks") or {}).get("open_now") == expected, expected, activity.get("tasks"))
	frappe.local.nova_links = None
	opened = records.navigate({"text": "AI Settings"})
	_add(results, "batch1", "navigate opens a settings page", (frappe.local.nova_links or [{}])[0].get("route") == ["Form", "AI Settings"], ["Form", "AI Settings"], opened)
	frappe.local.nova_links = None
	if "Stock Balance" in reports.official():
		records.navigate({"text": "stock balance report"})
		_add(results, "batch1", "navigate opens a report", (frappe.local.nova_links or [{}])[0].get("route") == ["query-report", "Stock Balance"], "query-report", frappe.local.nova_links)
	frappe.local.nova_links = None
	frappe.local.nova_links = None
	me = chat._me()
	opened = chat._quick("open sales invoice", me) if "Sales Invoice" in catalog.parents() else "skip"
	_add(results, "batch1", "open <doctype> opens its list without the AI", opened == "skip" or (opened and (frappe.local.nova_links or [{}])[0].get("route") == ["List", "Sales Invoice"]), "List", frappe.local.nova_links)
	frappe.local.nova_links = None
	_add(results, "batch1", "open with more words goes to the AI", not chat._quick("open invoices of grant plastics", me), None, frappe.local.nova_links)
	frappe.local.nova_links = None
	stock = chat._quick("open stock report", me)
	routes = [link.get("route") for link in frappe.local.nova_links or []]
	_add(results, "batch1", "open stock report never opens the Stock workspace", not stock or all(route and route[0] == "query-report" for route in routes), "a report or the AI", routes)
	frappe.local.nova_links = None
	frappe.local.nova_text = None
	for question, wanted, unwanted in (("how many users are enabled", set(), {"propose_action", "stock_level", "person_activity"}),
			("stock balance in the stores", {"stock_level"} if erp.available() else set(), {"propose_action"}),
			("who changed the status of this lead", {"record_history"}, set()),
			("how was santhosh's performance this month", {"person_activity"}, set()),
			("create a lead for ravi", {"propose_action"}, set())):
		names = {tool["name"] for tool in choose.offered(question, [], None)}
		_add(results, "batch1", f"tools for: {question}", wanted <= names and not unwanted & names, sorted(wanted), sorted(names))
	if user:
		frappe.set_user(user)
		if not frappe.has_permission("Stock Ledger Entry", "read"):
			_add(results, "batch1", "stock_level refuses a user without stock access", "error" in erp.stock_level({}), "error", "")
		hidden = next((name for name in ("Customer", "Supplier") if not frappe.has_permission(name, "read")), None)
		if hidden:
			_add(results, "batch1", f"party_summary refuses unreadable {hidden}", "error" in erp.party_summary({"party": "a", "party_type": hidden}), "error", "")
		frappe.set_user("Administrator")


def _make_tool(values):
	doc = frappe.get_doc({"doctype": "AI Tool", "enabled": 1, "show_as": "Auto", **values})
	try:
		doc.insert()
		return doc, None
	except Exception as error:
		frappe.local.message_log = []
		return None, str(error)


def _custom_tool_checks(results, user):
	frappe.set_user("Administrator")
	frappe.db.savepoint("nova_custom")
	try:
		for label, values in (("bad name", {"tool_name": "Bad Name", "use_for": "x", "source": "Query", "query": "SELECT 1"}),
				("built-in name", {"tool_name": "run_sql", "use_for": "x", "source": "Query", "query": "SELECT `name` FROM `User`"}),
				("unknown placeholder", {"tool_name": "nova_check_a", "use_for": "x", "source": "Query", "query": "SELECT `name` FROM `User` WHERE `name` = %(who)s"}),
				("write query", {"tool_name": "nova_check_b", "use_for": "x", "source": "Query", "query": "DELETE FROM `User`"}),
				("raw table", {"tool_name": "nova_check_c", "use_for": "x", "source": "Query", "query": "SELECT `name` FROM `tabUser`"}),
				("unknown report filter", {"tool_name": "nova_check_d", "use_for": "x", "source": "Report", "report": next(iter(frappe.get_all("Report", filters={"disabled": 0, "report_type": "Script Report"}, pluck="name", limit_page_length=1)), "x"),
					"parameters": [{"parameter": "no_such_filter", "parameter_type": "Text"}]})):
			doc, error = _make_tool(values)
			_add(results, "custom", f"refuses a tool with a {label}", doc is None, "refused", error or "saved")
		from frappe.utils.safe_exec import is_safe_exec_enabled
		if not is_safe_exec_enabled():
			doc, error = _make_tool({"tool_name": "nova_check_e", "use_for": "x", "source": "Server Script", "server_script": "x"})
			_add(results, "custom", "refuses a server script tool when scripts are off", doc is None, "refused", error or "saved")
		tool, error = _make_tool({"tool_name": "nova_check_users", "use_for": "Enabled users whose name contains a word", "source": "Query",
			"query": "SELECT `name`, `full_name` FROM `User` WHERE `enabled` = 1 AND (%(word)s IS NULL OR `full_name` LIKE CONCAT('%%', %(word)s, '%%'))",
			"parameters": [{"parameter": "word", "parameter_type": "Text", "meaning": "part of the name"}]})
		_add(results, "custom", "saves a valid query tool", tool is not None, "saved", error)
		if tool:
			frappe.local.nova_custom_tools = None
			offered = {row["name"] for row in choose.offered("hello", [], None)}
			_add(results, "custom", "a saved tool is offered", "nova_check_users" in offered, True, sorted(offered))
			everyone = tools.run("nova_check_users", {})
			_add(results, "custom", "runs with no optional value", everyone.get("row_count") == frappe.db.count("User", {"enabled": 1}) or everyone.get("more_exist"), frappe.db.count("User", {"enabled": 1}), everyone.get("row_count"))
			sneaky = tools.run("nova_check_users", {"word": "x' OR '1'='1"})
			_add(results, "custom", "a quote in a value cannot change the query", sneaky.get("row_count") == 0, 0, sneaky.get("row_count"))
			if user:
				frappe.set_user(user)
				frappe.local.nova_custom_tools = None
				seen = tools.run("nova_check_users", {})
				expected = len(frappe.get_list("User", filters={"enabled": 1}, pluck="name", limit_page_length=0)) if frappe.has_permission("User", "read") else None
				_add(results, "custom", f"a query tool sees only what {user} may see", ("error" in seen) if expected is None else seen.get("row_count") == expected, expected, seen.get("row_count", seen.get("error")))
				frappe.set_user("Administrator")
			tool.append("roles", {"role": "System Manager"})
			tool.save()
			if user:
				frappe.set_user(user)
				frappe.local.nova_custom_tools = None
				hidden = "nova_check_users" not in {row["name"] for row in choose.offered("hello", [], None)}
				refused = "error" in tools.run("nova_check_users", {})
				_add(results, "custom", "a role-limited tool is hidden and refused for other roles", hidden and refused, True, (hidden, refused))
				frappe.set_user("Administrator")
			tool.reload()
			tool.enabled = 0
			tool.save()
			frappe.local.nova_custom_tools = None
			_add(results, "custom", "a disabled tool is not offered", "nova_check_users" not in {row["name"] for row in choose.offered("hello", [], None)}, False, True)
		number, error = _make_tool({"tool_name": "nova_check_number", "use_for": "x", "source": "Query", "query": "SELECT `name` FROM `User` LIMIT %(n)s",
			"parameters": [{"parameter": "n", "parameter_type": "Number", "required": 1}]})
		if number:
			_add(results, "custom", "a number parameter refuses text", "error" in custom.run("nova_check_number", {"n": "1; DROP"}), "error", "")
			_add(results, "custom", "a required parameter is enforced", "error" in custom.run("nova_check_number", {}), "error", "")
		if erp.available() and "Stock Balance" in reports.official():
			stock, error = _make_tool({"tool_name": "nova_check_stock", "use_for": "x", "source": "Report", "report": "Stock Balance",
				"parameters": [{"parameter": "from_date", "parameter_type": "Date", "required": 1}, {"parameter": "to_date", "parameter_type": "Date", "required": 1}]})
			ran = custom.run("nova_check_stock", {"from_date": "2026-01-01", "to_date": frappe.utils.nowdate()}) if stock else {"error": error}
			_add(results, "custom", "a report tool runs the report", "row_count" in ran, "rows", str(ran)[:120])
	finally:
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="nova_custom")
		frappe.local.nova_custom_tools = None
		frappe.clear_document_cache("AI Tool")


def _memory_checks(results, user):
	frappe.set_user("Administrator")
	frappe.db.savepoint("nova_memory")
	try:
		me = chat._me()
		ask = "How many enabled users are there right now"
		frappe.local.nova_steps = [{"tool": "find_tables", "args": {"words": "user"}, "ok": True},
			{"tool": "run_sql", "args": {"sql": "SELECT COUNT(*) FROM `User` WHERE `enabled` = 1 AND `owner` = 'Administrator'"}, "ok": True}]
		first = memory.learn(ask, me, None)
		saved = frappe.get_doc("AI Memory", first) if first else None
		_add(results, "memory", "learns a good answer", bool(saved), "saved", first)
		if saved:
			_add(results, "memory", "keeps only data steps", "find_tables" not in saved.steps and "run_sql" in saved.steps, "run_sql only", saved.steps[:80])
			_add(results, "memory", "stores the user as {user}", "{user}" in saved.steps and "'Administrator'" not in saved.steps, "{user}", saved.steps[:120])
			again = memory.learn("how many users are enabled right now?", me, None)
			_add(results, "memory", "the same question is not saved twice", again == first, first, again)
			frappe.local.nova_recalled = None
			_add(results, "memory", "recalls a similar question", any(row.name == first for row in memory.recall("how many users are enabled", me)), first, "")
			frappe.local.nova_recalled = None
			_add(results, "memory", "does not recall an unrelated question", not any(row.name == first for row in memory.recall("stock of gi pipe in stores", me)), None, "")
			frappe.local.nova_recalled = None
			text = memory.prompt(memory.recall("how many users are enabled", me), me)
			_add(results, "memory", "the prompt shows the remembered steps", "run_sql" in text and "SELECT COUNT" in text, "steps", text[:120])
			memory.rate(None, "Down")
			frappe.db.set_value("AI Memory", first, "status", "Rejected")
			frappe.local.nova_recalled = None
			_add(results, "memory", "a rejected memory is not recalled", not memory.recall("how many users are enabled", me), [], "")
			_add(results, "memory", "a rejected question is not learned again", memory.learn(ask, me, None) is None, None, "")
		frappe.local.nova_steps = [{"tool": "run_sql", "args": {"sql": "SELECT 1 FROM `User`"}, "ok": False}]
		_add(results, "memory", "a failed lookup is not learned", memory.learn("some failed question about users", me, None) is None, None, "")
		hidden = next((name for name in ("Lead", "Sales Invoice", "Quotation", "Customer") if name in catalog.parents() and user and not frappe.has_permission(name, "read", user=user)), None)
		if hidden:
			frappe.local.nova_steps = [{"tool": "run_sql", "args": {"sql": f"SELECT COUNT(*) FROM `{hidden}`"}, "ok": True}]
			secret = memory.learn(f"how many {hidden.lower()} records exist in total", me, None)
			frappe.set_user(user)
			frappe.local.nova_recalled = None
			leaked = any(row.name == secret for row in memory.recall(f"how many {hidden.lower()} records exist in total", {**me, "user": user}))
			_add(results, "memory", f"never recalls {hidden} lookups for {user}", not leaked, False, leaked)
			frappe.set_user("Administrator")
	finally:
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="nova_memory")
		frappe.local.nova_steps = None
		frappe.local.nova_recalled = None


def _blocks(values):
	try:
		frappe.get_doc({"doctype": "ToDo", **values}).insert(ignore_permissions=True)
		return False
	except frappe.ValidationError as error:
		frappe.local.message_log = []
		return str(error) or True


def _validation_checks(results):
	frappe.set_user("Administrator")
	frappe.db.savepoint("nova_validation")
	try:
		for label, values in (("bad name in the check", {"condition": "__import__('os')", "message": "x"}),
				("submit on a doctype that is never submitted", {"condition": "False", "message": "x", "event": "Submit"}),
				("switched on without a check", {"enabled": 1})):
			try:
				frappe.get_doc({"doctype": "AI Validation", "reference_doctype": "ToDo", "rule": "x", **values}).insert()
				refused = False
			except Exception:
				frappe.local.message_log = []
				refused = True
			_add(results, "validation", f"refuses a rule with a {label}", refused, "refused", "")
		rule = frappe.get_doc({"doctype": "AI Validation", "reference_doctype": "ToDo", "rule": "No ToDo may mention forbidden", "enabled": 1, "event": "Save",
			"condition": "'forbidden' in (doc.description or '').lower()", "message": "Remove the word forbidden."}).insert()
		_add(results, "validation", "blocks a document that breaks the rule", bool(_blocks({"description": "a Forbidden task"})), True, "")
		_add(results, "validation", "lets a good document through", not _blocks({"description": "a normal task"}), False, "")
		shown = _blocks({"description": "forbidden again"})
		_add(results, "validation", "the message reaches the user", "Remove the word forbidden" in str(shown), "Remove the word forbidden.", shown)
		rule.enabled = 0
		rule.save()
		_add(results, "validation", "a disabled rule does nothing", not _blocks({"description": "a forbidden task"}), False, "")
		changing = frappe.get_doc({"doctype": "AI Validation", "reference_doctype": "ToDo", "rule": "Status cannot change", "enabled": 1,
			"condition": "old is not None and old.status != doc.status", "message": "Status is locked."}).insert()
		try:
			task = frappe.get_doc({"doctype": "ToDo", "description": "nova check"}).insert(ignore_permissions=True)
		except frappe.ValidationError:
			frappe.local.message_log = []
			task = None
		_add(results, "validation", "a rule about changes lets a new document through", task is not None, "saved", "")
		if not task:
			return
		task.status = "Closed"
		try:
			task.save(ignore_permissions=True)
			locked = False
		except frappe.ValidationError:
			frappe.local.message_log = []
			locked = True
		_add(results, "validation", "old holds the saved values", locked, True, locked)
		changing.enabled = 0
		changing.save()
		broken = frappe.get_doc({"doctype": "AI Validation", "reference_doctype": "ToDo", "rule": "broken", "enabled": 1,
			"condition": "doc.description.upper() == 'X' and 1 / 0", "message": "x"}).insert()
		_add(results, "validation", "a check that errors does not block saving", not _blocks({"description": "x"}), False, "")
		broken.enabled = 0
		broken.save()
		harmful = frappe.get_doc({"doctype": "AI Validation", "reference_doctype": "ToDo", "rule": "harm", "enabled": 1, "condition": "doc.save() or doc.delete()", "message": "x"}).insert()
		before = frappe.db.count("ToDo")
		_blocks({"description": "harmless"})
		_add(results, "validation", "a check cannot save or delete anything", frappe.db.count("ToDo") == before + 1, before + 1, frappe.db.count("ToDo"))
		harmful.enabled = 0
		harmful.save()
		helper = frappe.get_doc({"doctype": "AI Validation", "reference_doctype": "ToDo", "rule": "ten digits", "enabled": 1,
			"condition": "bool(doc.description) and doc.description.startswith('phone') and len(digits(doc.description)) != 10", "message": "Ten digits."}).insert()
		_add(results, "validation", "helpers work in a check", bool(_blocks({"description": "phone 12345"})) and not _blocks({"description": "phone 98400 11223"}), True, "")
		helper.enabled = 0
		helper.save()
		_add(results, "validation", "the AI provider can write a check", callable(getattr(__import__("nova.assistant.provider", fromlist=["complete"]), "complete", None)), True, "")
		tried = validations.test("ToDo", "True")
		_add(results, "validation", "test counts every recent record", tried["checked"] and tried["blocked"] == tried["checked"], tried["checked"], tried)
	finally:
		frappe.db.rollback(save_point="nova_validation")
		validations.clear()


def _quota_checks(results):
	from nova.assistant import provider
	saved = frappe.cache.get_value(provider.QUOTA_KEY)
	try:
		frappe.cache.delete_value(provider.QUOTA_KEY)
		me = {**chat._me(), "admin": False}
		_add(results, "quota", "a short limit says try again in a minute", "minute" in chat._busy(me), "minute", chat._busy(me))
		provider._daily_limit(3600)
		text = chat._busy(me)
		_add(results, "quota", "a daily limit says when the AI is back", "after" in text and "minute" not in text, "after <time>", text)
		_add(results, "quota", "only admins see the plan note", "AI Settings" not in text and "AI Settings" in chat._busy({**me, "admin": True}), True, "")
	finally:
		frappe.cache.delete_value(provider.QUOTA_KEY)
		if saved:
			frappe.cache.set_value(provider.QUOTA_KEY, saved, expires_in_sec=max(60, int((frappe.utils.get_datetime(saved) - frappe.utils.now_datetime()).total_seconds())))


def _jarvis_checks(results, user):
	from datetime import datetime
	from nova.assistant import notes, provider, schedules
	frappe.set_user("Administrator")
	for text, tool in (("remember that GI means Great Indian warehouse", "remember"), ("who has to approve SO-0001", "workflow_status"), ("send me sales every monday at 9", "schedule_question"), ("what is our bank balance", "account_balance")):
		names = {row["name"] for row in choose.offered(text, [], None)}
		_add(results, "jarvis", f"'{text}' offers {tool}", tool in names, tool, sorted(names))
	if user:
		frappe.set_user(user)
		try:
			frappe.get_doc({"doctype": "AI Note", "note": "Everyone check note", "applies_to": "Everyone"}).insert()
			shared = "saved"
		except frappe.PermissionError:
			frappe.local.message_log = []
			shared = "refused"
		_add(results, "jarvis", "a plain user cannot write a note for everyone", shared == "refused", "refused", shared)
		frappe.local.nova_text = "how many leads today"
		refused = notes.remember({"note": "GI means Great Indian"})
		_add(results, "jarvis", "remember refuses when the user did not ask", "error" in refused, "error", refused)
		frappe.local.nova_text = "remember that GI means the Great Indian warehouse"
		saved = notes.remember({"note": "GI means the Great Indian warehouse"})
		_add(results, "jarvis", "remember saves when asked", saved.get("saved"), True, saved)
		topic = notes.remember({"note": "Stock answers in boxes, not Nos", "topics": "stock"})
		me = {"user": user}
		_add(results, "jarvis", "own note reaches this user's prompt", "Great Indian warehouse" in notes.prompt(me, "sales in GI"), True, notes.prompt(me, "sales in GI"))
		_add(results, "jarvis", "topic note stays out of other questions", topic.get("saved") and "boxes" not in notes.prompt(me, "sales today"), True, notes.prompt(me, "sales today"))
		_add(results, "jarvis", "topic note joins a matching question", "boxes" in notes.prompt(me, "stock of sand"), True, notes.prompt(me, "stock of sand"))
		frappe.set_user("Administrator")
		_add(results, "jarvis", "another user's notes stay private", "Great Indian warehouse" not in notes.prompt({"user": "Administrator"}, "sales in GI"), True, "")
		frappe.set_user(user)
		frappe.local.nova_text = "forget the GI note"
		gone = notes.remember({"note": "GI Great Indian", "forget": True})
		_add(results, "jarvis", "forget switches the note off", gone.get("forgotten") and "Great Indian warehouse" not in notes.prompt(me, "sales in GI"), True, gone)
		frappe.local.nova_unattended = True
		blocked = [tools.run(name, args) for name, args in (("remember", {"note": "x"}), ("ask_user", {"question": "which?"}), ("schedule_question", {"question": "x", "frequency": "Daily"}))]
		frappe.local.nova_unattended = False
		_add(results, "jarvis", "scheduled runs cannot save, ask or schedule", all("error" in row for row in blocked), "errors", blocked)
		if not frappe.has_permission("Lead", "read"):
			frappe.set_user("Administrator")
		lead = frappe.get_list("Lead", pluck="name", limit_page_length=1)
		if lead:
			card = actions.propose({"action": "assign", "doctype": "Lead", "name": lead[0], "assign_to": "Administrator", "comment": "Call back"})
			_add(results, "jarvis", "assign makes a confirm card", card.get("status") == "waiting_for_user" and frappe.local.nova_action["title"].startswith("Assign"), "card", card)
			wrong = actions.propose({"action": "assign", "doctype": "Lead", "name": lead[0], "assign_to": "zzqq nobody"})
			_add(results, "jarvis", "assign to an unknown person is refused", "error" in wrong, "error", wrong)
			flow = actions.propose({"action": "workflow", "doctype": "Lead", "name": lead[0], "workflow_action": "Approve"})
			_add(results, "jarvis", "workflow action without a workflow is refused", "error" in flow, "error", flow)
			status = records.workflow_status({"doctype": "Lead", "name": lead[0]})
			_add(results, "jarvis", "workflow_status says when there is no workflow", status.get("workflow") is None and status.get("docstatus") == "Draft", None, status)
	frappe.set_user("Administrator")
	at = datetime(2026, 11, 4, 10, 0)
	for values, expected in (({"frequency": "Daily", "at_time": "09:00:00"}, datetime(2026, 11, 5, 9, 0)), ({"frequency": "Daily", "at_time": "11:30:00"}, datetime(2026, 11, 4, 11, 30)),
			({"frequency": "Weekly", "weekday": "Monday", "at_time": "09:00:00"}, datetime(2026, 11, 9, 9, 0)), ({"frequency": "Monthly", "day_of_month": 31, "at_time": "09:00:00"}, datetime(2026, 11, 30, 9, 0)),
			({"frequency": "Monthly", "day_of_month": 1, "at_time": "09:00:00"}, datetime(2026, 12, 1, 9, 0))):
		got = schedules.next_run(frappe._dict(values), at)
		_add(results, "jarvis", f"next run {values}", got == expected, expected, got)
	frappe.local.nova_unattended = False
	card = schedules.propose({"question": "Sales this week by customer", "frequency": "Weekly", "weekday": "Friday", "time": "17:30"})
	store = frappe.cache.get_value(actions.KEY + frappe.local.nova_action["id"]) if card.get("status") == "waiting_for_user" else None
	_add(results, "jarvis", "schedule_question makes a confirm card", bool(store), "card", card)
	if store:
		name, verb = actions.carry_out(actions.take(store["id"]))
		doc = frappe.get_doc("AI Schedule", name)
		_add(results, "jarvis", "confirmed schedule is saved with its next run", verb == "Scheduled" and doc.next_run and frappe.utils.get_datetime(doc.next_run).strftime("%A %H:%M") == "Friday 17:30", "Friday 17:30", doc.next_run)
	linked = agent.polish("Cash (`Account/Cash In Hand - SR`) and `Lead/NOPE-1`") if frappe.db.exists("Account", "Cash In Hand - SR") else "[[Account/Cash In Hand - SR|x]] `Lead/NOPE-1`"
	_add(results, "jarvis", "a record written in backticks becomes a link", "[[Account/Cash In Hand - SR|" in linked and "`Lead/NOPE-1`" in linked, True, linked)
	if erp.available() and frappe.db.exists("Item", "SAND"):
		kilos = erp.stock_level({"item": "sand", "unit": "kgs"})
		row = (kilos.get("rows") or [{}])[0]
		_add(results, "jarvis", "stock_level converts to the unit asked with the item's own conversion", "qty_in_kg" in row and row.get("conversion"), "qty_in_kg", row)
		ghost = erp.stock_level({"item": "sand", "warehouse": "sand"})
		_add(results, "jarvis", "a warehouse that does not exist is an error, not zero stock", "error" in ghost and ghost.get("warehouses") is not None, "error", ghost.get("error"))
	frappe.local.nova_offered, frappe.local.nova_tools, frappe.local.nova_stock_nudged = ["stock_level", "run_sql"], [], False
	first = tools.tool_sql({"sql": "SELECT `item_code`, `actual_qty` FROM `Bin` LIMIT 1"})
	second = tools.tool_sql({"sql": "SELECT `item_code`, `actual_qty` FROM `Bin` LIMIT 1"})
	frappe.local.nova_offered = frappe.local.nova_tools = frappe.local.nova_stock_nudged = None
	_add(results, "jarvis", "a stock query is sent to stock_level once, then allowed", "stock_level" in cstr(first.get("error")) and "error" not in second, "nudge then rows", [first.get("error"), second.get("error")])
	for doctype, rule, expected in (("ToDo", "description needed", "not doc.description"), ("ToDo", "date cannot be in the past", "getdate(doc.date) < getdate(today())"),
			("ToDo", "description needed when status is Open", None), ("ToDo", "a todo from the High priority must have a description", None)):
		got = validations.quick(doctype, rule)
		_add(results, "jarvis", f"simple rule '{rule}' is written without the AI", (expected in got["condition"]) if expected and got else got is None and expected is None, expected, got)
	rule = frappe.get_doc({"doctype": "AI Validation", "reference_doctype": "ToDo", "rule": "description must not say blocked", "enabled": 1, "condition": "'blocked' in (doc.description or '')", "message": "Remove blocked."}).insert()
	validations.clear()
	frappe.local.nova_said = "create a todo blocked task"
	refused = actions.propose({"action": "create", "doctype": "ToDo", "values": {"description": "blocked task"}})
	_add(results, "jarvis", "a card that the site's rules would block is not shown", "Remove blocked." in cstr(refused.get("error")), "rule message", refused)
	frappe.local.nova_action = None
	actions.keep({"action": "create", "doctype": "ToDo", "name": None, "values": {"description": "blocked task"}})
	failed = chat.confirm(frappe.local.nova_action["id"])
	frappe.local.nova_said = "create a todo blocked task again"
	taken = frappe.db.get_value("Lead", {"email_id": ("like", "%@%")}, "email_id") if frappe.db.table_exists("Lead") else None
	if taken:
		frappe.local.nova_said = f"create a lead Twin {taken}"
		twin = actions.propose({"action": "create", "doctype": "Lead", "values": {"first_name": "Twin", "email_id": taken}})
		_add(results, "jarvis", "a create card for an existing email points to the existing record", "already exists" in cstr(twin.get("error")) and twin.get("existing"), "existing", twin.get("error"))
	_add(results, "jarvis", "a refused confirm says why in the chat", failed.get("failed") and "Remove blocked." in failed["answer"] and not frappe.local.message_log, "reason", failed)
	frappe.delete_doc("AI Validation", rule.name, ignore_permissions=True, force=True)
	validations.clear()
	chat_rows = [{"role": "user", "text": "create a todo call ravi"}, {"role": "assistant", "text": "Created [[ToDo/abc|abc]]."}]
	_add(results, "jarvis", "a follow-up in a create chat still offers propose_action", "propose_action" in {row["name"] for row in choose.offered("it is urgent", chat_rows, None)}, True, "")
	_add(results, "jarvis", "a plain question does not offer propose_action", "propose_action" not in {row["name"] for row in choose.offered("sales this month", [], None)}, True, "")
	frappe.local.nova_action, frappe.local.nova_options, frappe.local.nova_offered = None, None, ["propose_action"]
	_add(results, "jarvis", "a reply claiming a card that was never made is caught", agent._claims_card("Please confirm the update on the card.") and not agent._claims_card("3 orders are Confirmed."), True, "")
	frappe.local.nova_offered = None
	wrong = actions.propose({"action": "update", "doctype": "ToDo", "name": frappe.get_all("ToDo", pluck="name", limit_page_length=1)[0] if frappe.db.count("ToDo") else "x", "values": {"designation": "x"}})
	_add(results, "jarvis", "a wrong field name lists the fields that can be set", "description" in (wrong.get("fields_you_can_set") or {}) or "No ToDo" in cstr(wrong.get("error")), True, wrong.get("error"))
	frappe.local.nova_action = None
	field = actions.propose({"action": "add_field", "doctype": "ToDo", "label": "Nova Check Field", "fieldtype": "Select", "options": "A, B"})
	_add(results, "jarvis", "add_field shows a card without changing the form", field.get("status") == "waiting_for_user" and not frappe.get_meta("ToDo").get_field("custom_nova_check_field"), "card", field)
	_add(results, "jarvis", "add_field refuses core doctypes and existing labels", "error" in actions.propose({"action": "add_field", "doctype": "User", "label": "X"}) and "error" in actions.propose({"action": "add_field", "doctype": "ToDo", "label": "Description"}), True, "")
	if user:
		frappe.set_user(user)
		denied = actions.propose({"action": "add_field", "doctype": "ToDo", "label": "Y"})
		frappe.set_user("Administrator")
		_add(results, "jarvis", "add_field needs Custom Field permission", "error" in denied or frappe.has_permission("Custom Field", "create", user=user), "error", denied)
	page = schedules.html("**12** leads\n- [[Lead/LEAD-1|Ravi]]\n- second", {"columns": ["name"], "rows": [{"name": "<b>x</b>"}], "total": 1})
	_add(results, "jarvis", "notification text keeps links and escapes values", '<a href="/app/lead/LEAD-1">Ravi</a>' in page and "<b>12</b>" in page and "&lt;b&gt;x" in page, True, page)
	if erp.available():
		from erpnext.accounts.utils import get_balance_on
		got = tools.run("account_balance", {"account": "Cash In Hand"})
		row = (got.get("accounts") or [{}])[0]
		real = flt(get_balance_on(account=row.get("account"), date=frappe.utils.nowdate(), company=row.get("company")), 2) if row else None
		_add(results, "jarvis", "account_balance equals the ledger", row and row["balance"] == real, real, got)
	current = provider.settings()
	before, used = current.get("daily_question_limit"), chat._used_today
	try:
		current.daily_question_limit = 3
		chat._used_today = lambda name: 3
		reply = chat._think("total sales this year", [], chat._me(), None, 0)
		_add(results, "jarvis", "daily limit stops the AI", "today's 3 AI questions" in reply["answer"], "limit text", reply["answer"])
		chat._used_today = lambda name: 2
		_add(results, "jarvis", "under the limit the AI is used", not chat._over_limit(chat._me()), 0, chat._over_limit(chat._me()))
	finally:
		current.daily_question_limit = before
		chat._used_today = used
	for text in ("Total sales this month by customer", "Total sales this month by customer", "and last month?"):
		frappe.get_doc({"doctype": "AI Question", "asked_on": frappe.utils.now_datetime(), "user": "Administrator", "question": text, "answer": "x", "source": "AI", "outcome": "answered"}).insert(ignore_permissions=True)
	own = chat._own_starters()
	_add(results, "jarvis", "starters come from the user's own good questions", own and own[0] == "Total sales this month by customer" and "and last month?" not in own, "own first", own)
	log = frappe.get_doc({"doctype": "AI Question", "asked_on": frappe.utils.now_datetime(), "user": "Administrator", "question": "users", "answer": "x", "source": "SQL", "outcome": "answered",
		"result_query": frappe.as_json({"type": "sql", "sql": "SELECT `name`, `full_name` FROM `User` LIMIT 3"})}).insert(ignore_permissions=True)
	chat.export(log.name, "xlsx")
	_add(results, "jarvis", "Excel download is a real xlsx", bytes(frappe.response.get("filecontent") or b"")[:2] == b"PK" and frappe.response.get("filename", "").endswith(".xlsx"), "PK", frappe.response.get("filename"))
	frappe.response.pop("filecontent", None)
	frappe.response.pop("type", None)
	frappe.response.pop("filename", None)

def run_all():
	results = []
	_quota_checks(results)
	_jarvis_checks(results, _restricted())
	_validation_checks(results)
	_memory_checks(results, _restricted())
	_custom_tool_checks(results, _restricted())
	_batch_one_checks(results, _restricted())
	_new_tool_checks(results, _restricted())
	_independence(results)
	_rule_checks(results)
	_tool_checks(results)
	_scope_checks(results)
	_action_checks(results, _restricted())
	for user in ("Administrator", _restricted()):
		if user:
			_sql_checks(results, user)
	frappe.set_user("Administrator")
	frappe.db.rollback()
	from nova.assistant import notes
	notes.clear()
	for row in results:
		if not row["ok"]:
			print("FAIL", row["kind"], "|", row["name"], f"| expected {row['expected']} got {row['got']}")
	passed = sum(1 for row in results if row["ok"])
	print(f"{passed}/{len(results)} passed")
	return {"passed": passed, "total": len(results)}
