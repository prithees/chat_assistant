import csv
import io
import re
import time

import frappe
from frappe import _
from frappe.utils import add_days, cint, cstr, flt, format_datetime, get_fullname, now_datetime, nowdate, strip_html_tags

from nova.assistant import actions, agent, extensions, guard, memory, provider, reports, sql, tools

STARTERS = ["What is assigned to me?", "How many users are enabled?", "Reports per module", "Orders this month"]
GREETING = re.compile(r"^\s*(hi|hii+|hello|hey|good (morning|afternoon|evening)|vanakkam|namaste)\b[\s!.]*$", re.I)
THANKS = re.compile(r"^\s*(thanks|thank you|thx|ok|okay|great|cool|super)\b[\s!.]*$", re.I)
WHO = re.compile(r"\b(who|what) are you\b|\byour name\b", re.I)
OPEN = re.compile(r"^\s*(please\s+)?(open|go to|take me to)\s+(?P<target>[^?]+?)[\s.!]*$", re.I)
JOB = "nova:job:"
JOB_LIFE = 900
EXPORT_LIMIT = 5000
CSV_RISK = ("=", "+", "-", "@", "\t", "\r")
OWN_STARTERS = 4
FOLLOW_UP = re.compile(r"^\s*(and|what about|how about|same|also|then|ok|yes|no|this|that|it|them)\b", re.I)


def _company():
	return frappe.db.get_default("company") or frappe.db.get_single_value("System Settings", "app_name") or frappe.local.site


def _me():
	user = frappe.session.user
	employee = None
	if frappe.db.table_exists("Employee") and frappe.get_meta("Employee").get_field("user_id"):
		employee = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")
	return {"user": user, "full_name": get_fullname(user), "employee": employee, "company": _company(), "admin": "System Manager" in frappe.get_roles(user)}


def _help():
	lines = [_("I am NOVA. I answer from the live data you are allowed to see. Ask me things like:")]
	lines += [f"- {_(text)}" for text in STARTERS]
	lines.append("- " + _("Any record id, for example SAL-ORD-2026-00001"))
	lines.append("- " + _("Why sales changed this month, or how a process works"))
	lines.append("- " + _("Create a lead, or add a comment to a record"))
	return "\n".join(lines)


def _has(low):
	return lambda *words: any(re.search(rf"\b{re.escape(word)}\b", low) for word in words)


def _quick(text, me):
	if GREETING.match(text):
		return _("Hi {0}! What would you like to know?").format((me["full_name"] or "").split(" ")[0]).replace("Hi !", "Hi!")
	if THANKS.match(text):
		return _("Happy to help.")
	if WHO.search(text):
		return _help()
	return extensions.rules(text, me) or _open(text) or tools.instant(text)


def _open(text):
	match = OPEN.match(text)
	if not match:
		return None
	from nova.assistant import records
	frappe.local.nova_text = text
	result = records.navigate({"text": match.group("target"), "exact": True})
	if result.get("error") or not getattr(frappe.local, "nova_links", None):
		frappe.local.nova_links = None
		return None
	return _("Opening {0}.").format(_(result["opened"]))


def _fallback(text):
	return tools.fallback(text, _has(text.lower()))


def _context(value):
	if isinstance(value, str):
		try:
			value = frappe.parse_json(value) if value.strip() else None
		except Exception:
			return None
	if not isinstance(value, (list, tuple)) or len(value) < 2:
		return None
	route = [str(part)[:140] for part in value[:3]]
	kind = route[0].lower()
	try:
		if kind == "form" and len(route) == 3 and frappe.db.exists("DocType", route[1]) and frappe.db.exists(route[1], route[2]) and frappe.has_permission(route[1], "read", doc=route[2]):
			return {"doctype": route[1], "name": route[2]}
		if kind == "list" and frappe.db.exists("DocType", route[1]) and frappe.has_permission(route[1], "read"):
			return {"doctype": route[1]}
		if kind == "query-report" and frappe.db.exists("Report", route[1]):
			return {"report": route[1]}
	except Exception:
		frappe.local.message_log = []
	return None


def _cost(usage):
	if not usage:
		return 0
	current = provider.settings()
	return round((usage["input"] * flt(current.get("assistant_input_price")) + usage["output"] * flt(current.get("assistant_output_price"))) / 1_000_000, 6)


def _reply(text, answer, source, started, outcome="answered"):
	log = None
	usage = getattr(frappe.local, "nova_usage", None) or {}
	queries = getattr(frappe.local, "nova_queries", None) or []
	query = getattr(frappe.local, "nova_result_query", None)
	table = getattr(frappe.local, "nova_table", None)
	action = getattr(frappe.local, "nova_action", None)
	used = getattr(frappe.local, "nova_tools", None) or []
	if source == "ai" and queries:
		source = "sql"
	try:
		doc = frappe.get_doc({"doctype": "AI Question", "asked_on": now_datetime(), "user": frappe.session.user, "question": text, "answer": answer[:5000],
			"source": {"ai": "AI", "sql": "SQL"}.get(source, "Rules"), "model": (usage.get("model") or "")[:140],
			"tools": ", ".join(used)[:500], "sql": "\n\n".join(queries) or None, "row_count": table["total"] if table else getattr(frappe.local, "nova_last_rows", None), "result_query": frappe.as_json(query, indent=None) if query else None,
			"duration_ms": int((time.time() - started) * 1000), "outcome": outcome,
			"tokens_in": usage.get("input") or 0, "tokens_out": usage.get("output") or 0, "cost": _cost(usage)})
		doc.insert(ignore_permissions=True)
		log = doc.name
	except Exception:
		frappe.log_error(title="NOVA log", message=frappe.get_traceback())
	if log and outcome == "answered" and source in ("ai", "sql"):
		try:
			memory.used(getattr(frappe.local, "nova_recalled", None) or [])
			memory.learn(text, _me(), log)
		except Exception:
			frappe.log_error(title="NOVA memory", message=frappe.get_traceback())
	agent.remember()
	if action and log:
		frappe.cache.set_value("nova:action_log:" + action["id"], log, expires_in_sec=actions.LIFE)
	return {"answer": answer, "suggest": getattr(frappe.local, "nova_options", None) or (STARTERS if not used else []), "source": source, "log": log, "status": outcome, "table": table, "action": action, "links": getattr(frappe.local, "nova_links", None),
		"asked": bool(getattr(frappe.local, "nova_options", None) is not None)}


def _reset():
	for name in ("nova_tools", "nova_queries", "nova_usage", "nova_table", "nova_action", "nova_options", "nova_result_query", "nova_evidence", "nova_said", "nova_selectable", "nova_links", "nova_text", "nova_last_rows", "nova_custom_tools", "nova_steps", "nova_recalled", "nova_stock_nudged", "nova_offered"):
		setattr(frappe.local, name, None)


def _used_today(user):
	return frappe.db.count("AI Question", {"user": user, "asked_on": (">=", nowdate()), "source": ("in", ["AI", "SQL"])})


def _over_limit(me):
	limit = cint(provider.settings().get("daily_question_limit"))
	return limit if limit and _used_today(me["user"]) >= limit else 0


def _think(text, rows, me, context, started):
	limit = _over_limit(me) if provider.key() else 0
	if limit:
		quick = _fallback(text)
		note = _("You have used today's {0} AI questions. Quick answers still work; the AI answers again tomorrow.").format(limit)
		return _reply(text, quick + "\n\n" + note if quick else note, "rules", started, "answered" if quick else "failed")
	if provider.key() and provider.down():
		quick = _fallback(text)
		busy = _busy(me)
		return _reply(text, quick + "\n\n" + busy if quick else busy, "rules", started, "answered" if quick else "failed")
	if provider.key():
		try:
			answer = agent.answer(text, rows, me, context)
			if answer:
				return _reply(text, answer, "ai", started)
		except agent.Asked as asked:
			return _reply(text, str(asked), "ai", started)
		except guard.DeadlineExceeded:
			frappe.local.message_log = []
		except Exception as error:
			frappe.local.message_log = []
			provider.unavailable(error)
			frappe.log_error(title="NOVA", message=frappe.get_traceback())
		quick = _fallback(text)
		if provider.quota_until():
			busy = _busy(me)
			return _reply(text, quick + "\n\n" + busy if quick else busy, "rules", started, "answered" if quick else "failed")
		if quick:
			return _reply(text, quick + "\n\n" + _("Quick answer: the AI could not answer this right now."), "rules", started)
		return _reply(text, _("The AI could not answer this right now. Try again in a minute.") + "\n\n" + _help(), "rules", started, "failed")
	quick = _fallback(text)
	if quick:
		return _reply(text, quick, "rules", started)
	answer = _("I did not get that.") + "\n" + _help()
	if me["admin"]:
		answer += "\n" + _("For free-form questions, add an API key in AI Settings.")
	return _reply(text, answer, "rules", started, "failed")


def _busy(me):
	until = provider.quota_until()
	if not until:
		return _("The AI is busy right now. Try again in a minute.")
	text = _("The AI has used up today's limit. It will answer again after {0}.").format(format_datetime(until, "d MMM, h:mm a"))
	if me["admin"]:
		text += "\n" + _("The key in AI Settings is on a limited plan; a paid plan or another provider removes this limit.")
	return text


def _worker_free():
	try:
		from frappe.utils.background_jobs import get_workers
		return any(worker.get_state() == "idle" and any(queue.endswith(":short") for queue in worker.queue_names()) for worker in get_workers())
	except Exception:
		return False


@frappe.whitelist(methods=["POST"])
def ask(text=None, history=None, context=None):
	guard.start()
	text = guard.text(text, _("Your question"), guard.MAX_TEXT, required=True)
	rows = guard.history(history)
	place = _context(context)
	me = _me()
	_reset()
	started = time.time()
	quick = _quick(text, me)
	if quick:
		return _reply(text, quick, "rules", started)
	if provider.key() and _worker_free():
		ticket = frappe.generate_hash(length=16)
		frappe.cache.set_value(JOB + ticket, {"user": frappe.session.user, "done": False}, expires_in_sec=JOB_LIFE)
		frappe.enqueue("nova.api.chat.run_job", queue="short", timeout=240, ticket=ticket, text=text, rows=rows, place=place)
		return {"queued": True, "ticket": ticket}
	return _think(text, rows, me, place, started)


def run_job(ticket, text, rows, place):
	guard.start(guard.JOB_DEADLINE)
	_reset()
	frappe.local.nova_ticket = ticket
	started = time.time()
	try:
		reply = _think(text, rows, _me(), place, started)
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title="NOVA job", message=frappe.get_traceback())
		reply = {"answer": _("Sorry, I could not answer that just now. Please try again."), "suggest": [], "status": "failed"}
	frappe.cache.set_value(JOB + ticket, {"user": frappe.session.user, "done": True, "reply": reply}, expires_in_sec=JOB_LIFE)


@frappe.whitelist()
def result(ticket):
	ticket = guard.text(ticket, _("Answer"), 40, required=True)
	job = frappe.cache.get_value(JOB + ticket)
	if not job:
		return {"done": True, "lost": True}
	if job["user"] != frappe.session.user:
		frappe.throw(_("This answer belongs to another user."), frappe.PermissionError)
	if not job["done"]:
		return {"done": False, "step": frappe.cache.get_value("nova:step:" + ticket)}
	return {"done": True, "reply": job["reply"]}


def _message(row):
	if isinstance(row, dict):
		return row.get("message")
	if isinstance(row, str) and row.startswith("{"):
		return frappe.parse_json(row).get("message")
	return row


@frappe.whitelist(methods=["POST"])
def confirm(ticket):
	store = actions.take(guard.text(ticket, _("Request"), 40, required=True))
	try:
		name, verb = actions.carry_out(store)
	except Exception as error:
		frappe.db.rollback()
		said = [strip_html_tags(cstr(_message(row))) for row in (frappe.local.message_log or [])]
		frappe.local.message_log = []
		reason = (said[-1] if said else "") or strip_html_tags(cstr(error)) or _("Something on the site refused it.")
		return {"answer": _("Not saved: {0}").format(reason) + "\n" + _("Tell me what to change and I will prepare it again."), "failed": True}
	log = frappe.cache.get_value("nova:action_log:" + store["id"])
	if log:
		frappe.db.set_value("AI Question", log, "action", f"{verb} {store['doctype']} {name}"[:140], update_modified=False)
	link = f"[[{store['doctype']}/{name}|{name}]]" if store["action"] != "add_field" else ""
	if store["action"] == "workflow":
		return {"answer": _("{0} done on {1}.").format(_(store["workflow_action"]), link) + " " + _("It is now {0}.").format(_(frappe.get_doc(store["doctype"], name).get(frappe.db.get_value("Workflow", {"document_type": store["doctype"], "is_active": 1}, "workflow_state_field") or "workflow_state") or store["next_state"]))}
	if store["action"] == "assign":
		return {"answer": _("Assigned {0} to {1}.").format(link, store["full_name"])}
	if store["action"] == "add_field":
		return {"answer": _("Added the field **{0}** to {1}. Reload the {1} form to see it.").format(store["field"]["label"], _(store["doctype"]))}
	if store["action"] == "schedule":
		return {"answer": _("Scheduled. You will get the answer as a notification; change or stop it in {0}.").format(link)}
	return {"answer": f"{_(verb)} {link}."}


@frappe.whitelist(methods=["POST"])
def decline(ticket):
	actions.take(guard.text(ticket, _("Request"), 40, required=True))
	return {"answer": _("Okay, nothing was changed.")}


def _csv_cell(value):
	value = "" if value is None else value
	if isinstance(value, str) and value.startswith(CSV_RISK):
		return "'" + value
	return value


def _xlsx_cell(value):
	if value is None or isinstance(value, (int, float, str)):
		return _csv_cell(value)
	return str(value)


@frappe.whitelist()
def export(log, format="csv"):
	log = guard.text(log, _("Answer"), 40, required=True)
	row = frappe.db.get_value("AI Question", log, ["user", "result_query"], as_dict=True)
	if not row or row.user != frappe.session.user or not row.result_query:
		frappe.throw(_("You can only download your own answers."), frappe.PermissionError)
	query = frappe.parse_json(row.result_query)
	if query.get("type") == "report":
		rows = reports.table(query["report"], query.get("filters") or {})[0][:EXPORT_LIMIT]
	else:
		rows = sql.run(query["sql"], frappe.session.user, limit=EXPORT_LIMIT)[0]
	columns = list(rows[0].keys()) if rows else []
	if format == "xlsx":
		from frappe.utils.xlsxutils import make_xlsx
		data = [[column.replace("_", " ").capitalize() for column in columns]] + [[_xlsx_cell(item.get(column)) for column in columns] for item in rows]
		frappe.response["type"] = "binary"
		frappe.response["filename"] = f"nova-{log}.xlsx"
		frappe.response["filecontent"] = make_xlsx(data, "NOVA").getvalue()
		return
	buffer = io.StringIO()
	writer = csv.writer(buffer)
	writer.writerow(columns)
	for item in rows:
		writer.writerow([_csv_cell(item.get(column)) for column in columns])
	frappe.response["type"] = "download"
	frappe.response["filename"] = f"nova-{log}.csv"
	frappe.response["filecontent"] = buffer.getvalue().encode("utf-8-sig")


@frappe.whitelist(methods=["POST"])
def try_tool(name, values=None):
	from nova.assistant import custom
	frappe.only_for("System Manager")
	guard.start()
	_reset()
	values = frappe.parse_json(values) if isinstance(values, str) else (values or {})
	result = custom.run(guard.text(name, _("Tool"), 140, required=True), values if isinstance(values, dict) else {}, ignore_enabled=True)
	table = getattr(frappe.local, "nova_table", None)
	if table:
		result = {**result, "rows": table["rows"][:20], "row_count": table["total"]}
	frappe.db.rollback()
	return result


@frappe.whitelist(methods=["POST"])
def rate(name, rating):
	name = guard.text(name, _("Answer"), 40, required=True)
	if rating not in ("Up", "Down", ""):
		frappe.throw(_("Rating must be Up or Down."))
	row = frappe.db.get_value("AI Question", name, ["user"], as_dict=True)
	if not row or row.user != frappe.session.user:
		frappe.throw(_("You can only rate your own questions."), frappe.PermissionError)
	frappe.db.set_value("AI Question", name, "rating", rating, update_modified=False)
	memory.rate(name, rating)
	return {"rating": rating}


@frappe.whitelist()
def starters():
	hidden = [line.strip() for line in str(provider.settings().get("hidden_routes") or "").splitlines() if line.strip()]
	return {"suggest": _own_starters() or STARTERS, "smart": bool(provider.key()), "log": bool(frappe.has_permission("AI Question", "read")), "hidden": hidden}


def _own_starters():
	count, last = ({"COUNT": "name", "as": "times"}, {"MAX": "asked_on", "as": "last"}) if cint(frappe.__version__.split(".")[0]) >= 16 else ("count(`name`) as times", "max(`asked_on`) as last")
	rows = frappe.get_all("AI Question", filters={"user": frappe.session.user, "outcome": "answered", "source": ("in", ["AI", "SQL"]), "rating": ("!=", "Down"), "asked_on": (">=", add_days(nowdate(), -90))},
		fields=["question", count, last], group_by="question", order_by="times desc, last desc", limit_page_length=30)
	out = []
	for row in rows:
		text = re.sub(r"\s+", " ", row.question or "").strip()
		if 12 <= len(text) <= 80 and not FOLLOW_UP.match(text) and text.lower() not in {item.lower() for item in out}:
			out.append(text)
		if len(out) >= OWN_STARTERS:
			break
	return out + [item for item in STARTERS if item not in out][:max(0, OWN_STARTERS - len(out))] if out else []
