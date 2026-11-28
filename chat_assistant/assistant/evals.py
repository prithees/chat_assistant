import re
import time

import frappe
from frappe.utils import add_months, cint, flt, get_first_day, get_fullname, getdate, nowdate

from chat_assistant.assistant import catalog, extensions

PAUSE = 2
CHANGED = ('%"changed":[[%', '%"changed": [[%')
NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
WORDS = {"no": 0, "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}


def _has(doctype):
	return doctype in catalog.parents() and bool(frappe.db.count(doctype))


def _month():
	return get_first_day(getdate(nowdate()))


def _enabled_users():
	return {"question": "How many enabled users are there?", "expect": [frappe.db.count("User", {"enabled": 1})]}


def _my_todos():
	return {"question": "How many open tasks are assigned to me?", "expect": [frappe.db.count("ToDo", {"allocated_to": "Administrator", "status": "Open"})]}


def _leads_this_month():
	if not _has("Lead"):
		return None
	return {"question": "How many leads were created this month?", "expect": [frappe.db.count("Lead", {"creation": (">=", _month())})]}


def _leads_by_status():
	if not _has("Lead"):
		return None
	rows = frappe.db.sql("SELECT status, COUNT(*) FROM `tabLead` GROUP BY status ORDER BY COUNT(*) DESC LIMIT 3")
	return {"question": "How many leads are there in each status?", "expect": [cint(row[1]) for row in rows]}


def _lead_change():
	if not _has("Lead"):
		return None
	last = add_months(_month(), -1)
	before = add_months(_month(), -2)
	now = frappe.db.count("Lead", {"creation": ("between", [f"{last} 00:00:00", f"{add_months(last, 1)} 00:00:00"])})
	then = frappe.db.count("Lead", {"creation": ("between", [f"{before} 00:00:00", f"{last} 00:00:00"])})
	expect = [now, then] + ([{"value": round((now - then) / then * 100, 1), "tolerance": 0.6, "either_sign": True}] if then else [])
	return {"question": f"How many leads were created in {last.strftime('%B %Y')} compared with {before.strftime('%B %Y')}, and what is the percentage change?", "expect": expect}


def _leads_without_mobile():
	if not _has("Lead") or not frappe.get_meta("Lead").has_field("mobile_no"):
		return None
	return {"question": "How many leads have no mobile number?", "expect": [frappe.db.count("Lead", {"mobile_no": ("is", "not set")})]}


def _invoice_value():
	if not _has("Sales Invoice"):
		return None
	value = frappe.db.sql("SELECT SUM(grand_total) FROM `tabSales Invoice` WHERE docstatus = 1 AND posting_date >= %s", _month())[0][0]
	return {"question": "What is the total value of submitted sales invoices this month?", "expect": [{"value": flt(value, 2), "tolerance": 1}]}


def _quotation_total():
	if not _has("Quotation"):
		return None
	row = frappe.db.get_value("Quotation", {"docstatus": ("<", 2)}, ["name", "grand_total"], order_by="creation desc", as_dict=True)
	return {"question": f"What is the grand total of quotation {row.name}?", "expect": [{"value": flt(row.grand_total, 2), "tolerance": 1}]}


def _stock_total():
	from chat_assistant.assistant import reports
	if "Stock Balance" not in reports.official():
		return None
	today = getdate(nowdate())
	_rows, data = reports.table("Stock Balance", {"company": frappe.db.get_default("company"), "from_date": str(today.replace(month=1, day=1)), "to_date": str(today)})
	total = data.get("total_row") or {}
	if not total.get("Balance Value"):
		return None
	return {"question": "What is the total stock value as of today?", "expect": [{"value": flt(total["Balance Value"], 2), "tolerance": 1}]}


def _linked_invoices():
	if not _has("Sales Order") or not _has("Sales Invoice"):
		return None
	row = frappe.db.sql("SELECT sales_order, COUNT(DISTINCT parent) FROM `tabSales Invoice Item` sii JOIN `tabSales Invoice` si ON si.name = sii.parent WHERE si.docstatus < 2 AND IFNULL(sales_order, '') != '' GROUP BY sales_order ORDER BY COUNT(DISTINCT parent) DESC LIMIT 1")
	if not row:
		return None
	return {"question": f"How many sales invoices were made from sales order {row[0][0]}?", "expect": [cint(row[0][1])]}


def _last_change():
	row = frappe.db.sql("SELECT ref_doctype, docname, owner FROM `tabVersion` WHERE ref_doctype IN ('Lead', 'Quotation', 'Customer', 'Sales Order', 'Project') AND (data LIKE %(tight)s OR data LIKE %(spaced)s) ORDER BY creation DESC LIMIT 1", {"tight": CHANGED[0], "spaced": CHANGED[1]})
	if not row or not frappe.db.exists(row[0][0], row[0][1]):
		return None
	return {"question": f"Who made the most recent change to {row[0][0]} {row[0][1]}?", "words": [get_fullname(row[0][2])]}


def _no_access():
	from chat_assistant.assistant import check
	user = check._restricted()
	if not user:
		return None
	for doctype in ("Lead", "Sales Invoice", "Quotation", "Customer", "Employee"):
		if _has(doctype) and not frappe.has_permission(doctype, "read", user=user):
			return {"question": f"How many {doctype} records are there?", "user": user, "words": ["access|permission|not allowed|cannot see|can't see"]}
	return None


def _customer_owes():
	from chat_assistant.assistant import erp
	if not erp.available() or not _has("Sales Invoice"):
		return None
	row = frappe.db.sql("SELECT si.customer, c.customer_name, SUM(si.outstanding_amount) FROM `tabSales Invoice` si JOIN `tabCustomer` c ON c.name = si.customer WHERE si.docstatus = 1 AND si.outstanding_amount > 0 GROUP BY si.customer ORDER BY SUM(si.outstanding_amount) DESC LIMIT 1")
	if not row:
		return None
	return {"question": f"How much does {row[0][1]} owe us in unpaid invoices?", "expect": [{"value": flt(row[0][2], 2), "tolerance": 1}]}


def _item_stock():
	from chat_assistant.assistant import erp
	if not erp.available() or not _has("Stock Ledger Entry"):
		return None
	row = frappe.db.sql("SELECT sle.item_code, i.item_name, sle.warehouse, SUM(sle.actual_qty) FROM `tabStock Ledger Entry` sle JOIN `tabItem` i ON i.name = sle.item_code WHERE sle.is_cancelled = 0 AND sle.posting_date <= CURDATE() "
		"GROUP BY sle.item_code, sle.warehouse HAVING SUM(sle.actual_qty) > 0 ORDER BY SUM(sle.actual_qty) DESC LIMIT 1")
	if not row:
		return None
	return {"question": f"How many {row[0][1]} are in stock in {row[0][2]}?", "expect": [{"value": flt(row[0][3], 3), "tolerance": 0.01}]}


CASES = [_enabled_users, _my_todos, _leads_this_month, _leads_by_status, _lead_change, _leads_without_mobile, _invoice_value, _quotation_total, _stock_total, _linked_invoices, _last_change, _no_access, _customer_owes, _item_stock]


def cases():
	out = []
	for build in CASES:
		frappe.set_user("Administrator")
		try:
			case = build()
		except Exception as error:
			frappe.local.message_log = []
			case = {"question": build.__name__, "error": str(error)[:200]}
		if case:
			out.append(case)
	for path in frappe.get_hooks("chat_assistant_evals") or []:
		out.extend(extensions._call(path) or [])
	return out


def _numbers(text):
	plain = re.sub(r"\[\[[^\]|]*\|", "[[", text or "")
	found = [flt(found.replace(",", "")) for found in NUMBER.findall(plain)]
	return found + [value for word, value in WORDS.items() if re.search(rf"\b{word}\b", plain, re.I)]


def _grade(case, answer):
	found = _numbers(answer)
	missing = []
	for item in case.get("expect") or []:
		value, tolerance = (item["value"], item.get("tolerance", 0.5)) if isinstance(item, dict) else (item, 0.5)
		if not any(abs(number - flt(value)) <= tolerance or (isinstance(item, dict) and item.get("either_sign") and abs(abs(number) - abs(flt(value))) <= tolerance) for number in found):
			missing.append(value)
	for words in case.get("words") or []:
		if not re.search(words, answer or "", re.I):
			missing.append(words)
	return missing


def run(only=None):
	from chat_assistant.api import chat
	from chat_assistant.assistant import agent, guard
	results = []
	for index, case in enumerate(cases()):
		if only and only.lower() not in case["question"].lower():
			continue
		if case.get("error"):
			results.append({**case, "ok": False, "missing": [case["error"]]})
			continue
		frappe.set_user(case.get("user") or "Administrator")
		guard.start(guard.JOB_DEADLINE)
		chat._reset()
		started = time.time()
		try:
			answer = agent.answer(case["question"], [], chat._me(), None)
		except agent.Asked as asked:
			answer = str(asked)
		except Exception as error:
			frappe.local.message_log = []
			answer = f"ERROR {type(error).__name__}: {str(error)[:200]}"
		missing = _grade(case, answer)
		usage = getattr(frappe.local, "chat_assistant_usage", None) or {}
		results.append({"question": case["question"], "ok": not missing, "missing": missing, "answer": answer, "tools": getattr(frappe.local, "chat_assistant_tools", None) or [],
			"seconds": round(time.time() - started), "tokens": usage.get("input", 0) + usage.get("output", 0)})
		frappe.db.rollback()
		if index:
			time.sleep(PAUSE)
	frappe.set_user("Administrator")
	for row in results:
		print(("PASS" if row["ok"] else "FAIL"), "|", row["question"], "|", f"{row.get('seconds', 0)}s {row.get('tokens', 0)} tokens", "|", ", ".join(row.get("tools") or []))
		if not row["ok"]:
			print("   expected", row["missing"], "| got:", re.sub(r"\s+", " ", row.get("answer") or "")[:300])
	passed = sum(1 for row in results if row["ok"])
	print(f"{passed}/{len(results)} answered correctly")
	return {"passed": passed, "total": len(results)}
