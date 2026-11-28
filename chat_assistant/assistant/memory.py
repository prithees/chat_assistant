import json
import re
from difflib import SequenceMatcher

import frappe
from frappe.utils import cstr, formatdate, getdate, now_datetime, nowdate

from chat_assistant.assistant import sql

POOL = 500
SHOWN = 3
FLOOR = 0.45
MAX_STEPS = 3
STEP_TEXT = 700
FROM = re.compile(r"(?:FROM|JOIN)\s+`([^`]+)`", re.I)
SKIP = {"find_tables", "match_name", "ask_user", "calculate", "open_view", "navigate", "print_link", "propose_action", "why_no_access", "my_day", "remember", "schedule_question"}
STOP = {"the", "and", "for", "are", "was", "with", "that", "this", "from", "have", "has", "not", "you", "how", "what", "when", "who", "why", "can", "our", "any",
	"show", "give", "tell", "list", "please", "much", "many", "all", "there", "is", "of", "in", "to", "me", "my", "a", "an"}


def _stem(word):
	for end in ("ing", "es", "s"):
		if word.endswith(end) and len(word) - len(end) >= 3:
			return word[: -len(end)]
	return word


def _words(text):
	return [_stem(word) for word in re.findall(r"[a-z0-9]+", cstr(text).lower()) if len(word) > 2 and word not in STOP]


def key(text):
	return " ".join(sorted(set(_words(text))))[:140]


def tables_of(steps):
	out = []
	for step in steps:
		args = step.get("args") or {}
		if step["tool"] == "run_sql":
			out += FROM.findall(cstr(args.get("sql")))
		elif step["tool"] == "stock_level":
			out += ["Stock Ledger Entry", "Item"]
		elif step["tool"] == "party_summary":
			out += [args.get("party_type") or "Customer"]
		elif step["tool"] == "run_report" and args.get("report"):
			out.append(frappe.db.get_value("Report", args["report"], "ref_doctype") or "")
		elif args.get("doctype"):
			out.append(args["doctype"])
	return [name for name in dict.fromkeys(out) if name]


def _general(value, me):
	text = json.dumps(value, ensure_ascii=False, default=str)
	for real, mark in ((me.get("user"), "{user}"), (me.get("employee"), "{employee}")):
		if real:
			text = text.replace(real, mark)
	return json.loads(text)


def learn(text, me, log):
	steps = [step for step in getattr(frappe.local, "chat_assistant_steps", None) or [] if step["ok"] and step["tool"] not in SKIP][-MAX_STEPS:]
	if not steps or not frappe.db.table_exists("AI Memory"):
		return None
	steps = _general([{"tool": step["tool"], "args": step["args"]} for step in steps], me)
	found = frappe.db.get_value("AI Memory", {"memory_key": key(text)}, ["name", "status"], as_dict=True)
	if found and found.status == "Rejected":
		return None
	if found:
		doc = frappe.get_doc("AI Memory", found.name)
		if doc.status == "Approved":
			return doc.name
		doc.update({"question": text, "steps": json.dumps(steps, indent=1, ensure_ascii=False), "learned_from": log})
	else:
		doc = frappe.get_doc({"doctype": "AI Memory", "question": text, "status": "Learned", "steps": json.dumps(steps, indent=1, ensure_ascii=False), "learned_from": log})
	doc.flags.ignore_permissions = True
	doc.save() if not doc.is_new() else doc.insert()
	return doc.name


def rate(log, rating):
	if not frappe.db.table_exists("AI Memory"):
		return
	for name in frappe.get_all("AI Memory", filters={"learned_from": log}, pluck="name"):
		status = {"Up": "Approved", "Down": "Rejected"}.get(rating, "Learned")
		frappe.db.set_value("AI Memory", name, "status", status, update_modified=False)


def _usable(row, user):
	from chat_assistant.assistant import custom, tools
	readable = set(sql.tables(user))
	for name in [part.strip() for part in cstr(row.tables).split(",") if part.strip()]:
		if name not in readable and not frappe.has_permission(name, "read", user=user):
			return False
	for step in json.loads(row.steps or "[]"):
		if step.get("tool") not in {tool["name"] for tool in tools.TOOLS} and not custom.schema(step.get("tool")):
			return False
	return True


def recall(text, me):
	if not frappe.db.table_exists("AI Memory"):
		return []
	cached = getattr(frappe.local, "chat_assistant_recalled", None)
	if cached is not None:
		return cached
	words = set(_words(text))
	plain = key(text)
	scored = []
	for row in frappe.get_all("AI Memory", filters={"status": ("!=", "Rejected")}, fields=["name", "question", "steps", "tables", "status", "modified", "memory_key"],
			order_by="modified desc", limit_page_length=POOL):
		theirs = set(cstr(row.memory_key).split())
		if not words or not theirs:
			continue
		score = len(words & theirs) / len(words | theirs) * 0.7 + SequenceMatcher(None, plain, cstr(row.memory_key)).ratio() * 0.3
		if row.status == "Approved":
			score += 0.1
		if score >= FLOOR:
			scored.append((score, row))
	scored.sort(key=lambda item: -item[0])
	out = []
	for score, row in scored:
		if len(out) >= SHOWN:
			break
		try:
			if _usable(row, me["user"]):
				out.append(row)
		except Exception:
			frappe.local.message_log = []
	frappe.local.chat_assistant_recalled = out
	return out


def tools_in(rows):
	return {step.get("tool") for row in rows for step in json.loads(row.steps or "[]")}


def prompt(rows, me):
	if not rows:
		return ""
	lines = ["\nQuestions like this one were answered well before. Use the same tools and approach, but redo dates, names and periods for this question and today"
		f" (user id {me.get('user')}" + (f", employee {me['employee']}" if me.get("employee") else "") + "; {user} and {employee} in the steps stand for them):"]
	for row in rows:
		lines.append(f"Q ({'approved' if row.status == 'Approved' else 'learned'}, {formatdate(getdate(row.modified))}): {row.question}")
		for step in json.loads(row.steps or "[]"):
			lines.append(f"  {step['tool']}: {json.dumps(step.get('args') or {}, ensure_ascii=False)[:STEP_TEXT]}")
	return "\n".join(lines)


def used(rows):
	for row in rows:
		frappe.db.set_value("AI Memory", row.name, {"uses": (frappe.db.get_value("AI Memory", row.name, "uses") or 0) + 1, "last_used": now_datetime()}, update_modified=False)
