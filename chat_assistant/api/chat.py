import csv
import io
import re
import time

import frappe
from frappe import _
from frappe.utils import add_days, cint, cstr, flt, format_datetime, get_fullname, now_datetime, nowdate, strip_html_tags

from chat_assistant.assistant import actions, agent, extensions, guard, memory, provider, reports, sql, tools
from chat_assistant.assistant import files as attachments

STARTERS = ["What is assigned to me?", "How many users are enabled?", "Reports per module", "Orders this month"]
GREETING = re.compile(r"^\s*(hi+|hai|hello|helo|hey+|yo|good (morning|afternoon|evening)|vanakkam|namaste)(\s+(there|assistant|all|everyone|team|buddy|friend))?[\s!.,]*$", re.I)
THANKS = re.compile(r"^\s*(thanks|thank you|thx|ok|okay|great|cool|super)\b[\s!.]*$", re.I)
WHO = re.compile(r"\b(who|what) are you\b|\byour name\b", re.I)
OPEN = re.compile(r"^\s*(please\s+)?(open|go to|take me to)\s+(?P<target>[^?]+?)[\s.!]*$", re.I)
JOB = "chat_assistant:job:"
JOB_LIFE = 900
EXPORT_LIMIT = 5000
CSV_RISK = ("=", "+", "-", "@", "\t", "\r")
OWN_STARTERS = 4
LANGUAGES = {"en": "English", "ta": "Tamil", "hi": "Hindi", "te": "Telugu", "kn": "Kannada", "ml": "Malayalam", "mr": "Marathi", "bn": "Bengali", "gu": "Gujarati",
	"ur": "Urdu", "ar": "Arabic", "fr": "French", "es": "Spanish", "de": "German", "zh": "Simplified Chinese"}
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
	lines = [_("I am {0}. I answer from the live data you are allowed to see. Ask me things like:").format(provider.name())]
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
	from chat_assistant.assistant import records
	frappe.local.chat_assistant_text = text
	result = records.navigate({"text": match.group("target"), "exact": True})
	if result.get("error") or not getattr(frappe.local, "chat_assistant_links", None):
		frappe.local.chat_assistant_links = None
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
	usage = getattr(frappe.local, "chat_assistant_usage", None) or {}
	queries = getattr(frappe.local, "chat_assistant_queries", None) or []
	query = getattr(frappe.local, "chat_assistant_result_query", None)
	table = getattr(frappe.local, "chat_assistant_table", None)
	action = getattr(frappe.local, "chat_assistant_action", None)
	used = getattr(frappe.local, "chat_assistant_tools", None) or []
	from chat_assistant.assistant import evidence
	sources = evidence.collect()
	if source == "ai" and queries:
		source = "sql"
	try:
		doc = frappe.get_doc({"doctype": "AI Question", "asked_on": now_datetime(), "user": frappe.session.user, "question": text, "answer": answer[:5000],
			"source": {"ai": "AI", "sql": "SQL"}.get(source, "Rules"), "model": (usage.get("model") or "")[:140],
			"tools": ", ".join(used + [f"file:{row['file_name']}" for row in getattr(frappe.local, "chat_assistant_files", None) or []])[:500], "sql": "\n\n".join(queries) or None, "row_count": table["total"] if table else getattr(frappe.local, "chat_assistant_last_rows", None), "result_query": frappe.as_json(query, indent=None) if query else None,
			"duration_ms": int((time.time() - started) * 1000), "outcome": outcome,
			"tokens_in": usage.get("input") or 0, "tokens_out": usage.get("output") or 0, "cost": _cost(usage),
			"evidence": frappe.as_json(sources, indent=None) if sources else None})
		doc.insert(ignore_permissions=True)
		log = doc.name
	except Exception:
		frappe.log_error(title="AI Assistant log", message=frappe.get_traceback())
	if log and outcome == "answered" and source in ("ai", "sql") and not getattr(frappe.local, "chat_assistant_files", None):
		try:
			memory.used(getattr(frappe.local, "chat_assistant_recalled", None) or [])
			memory.learn(text, _me(), log)
		except Exception:
			frappe.log_error(title="AI Assistant memory", message=frappe.get_traceback())
	agent.remember()
	if action and log:
		frappe.db.set_value(actions.PROPOSAL, action["id"], "question", log, update_modified=False)
	return {"answer": answer, "suggest": getattr(frappe.local, "chat_assistant_options", None) or (STARTERS if not used else []), "source": source, "log": log, "status": outcome, "table": table, "action": action, "links": getattr(frappe.local, "chat_assistant_links", None), "evidence": sources or None,
		"scenario": getattr(frappe.local, "chat_assistant_scenario", None),
		"asked": bool(getattr(frappe.local, "chat_assistant_options", None) is not None)}


def _language(code):
	"""The language picked in the chat: the AI answers in it, and quick answers use Frappe's translations for it. Empty means auto."""
	code = cstr(code).strip().lower()
	frappe.local.chat_assistant_lang = LANGUAGES.get(code)
	if not frappe.local.chat_assistant_lang:
		return None
	if frappe.db.exists("Language", {"name": code, "enabled": 1}):
		frappe.local.lang = code
	return code


def _also(code):
	"""A second language the answer is also given in, after the first; ignored when it is the same as the first."""
	code = cstr(code).strip().lower()
	name = LANGUAGES.get(code)
	frappe.local.chat_assistant_lang2 = name if name and name != getattr(frappe.local, "chat_assistant_lang", None) else None
	return code if frappe.local.chat_assistant_lang2 else None


def _reset():
	for name in ("chat_assistant_tools", "chat_assistant_queries", "chat_assistant_usage", "chat_assistant_table", "chat_assistant_action", "chat_assistant_options", "chat_assistant_result_query", "chat_assistant_evidence", "chat_assistant_said", "chat_assistant_selectable", "chat_assistant_parents", "chat_assistant_lang", "chat_assistant_links", "chat_assistant_text", "chat_assistant_last_rows", "chat_assistant_custom_tools", "chat_assistant_steps", "chat_assistant_recalled", "chat_assistant_stock_nudged", "chat_assistant_offered", "chat_assistant_files", "chat_assistant_no_stream", "chat_assistant_lang2", "chat_assistant_no_fallback", "chat_assistant_masked", "chat_assistant_sources", "chat_assistant_source_keys", "chat_assistant_profile", "chat_assistant_scenario"):
		setattr(frappe.local, name, None)


def _used_today(user):
	return frappe.db.count("AI Question", {"user": user, "asked_on": (">=", nowdate()), "source": ("in", ["AI", "SQL"])})


def limit_for(user):
	"""AI questions this person may ask a day; 0 means no limit. A role in Limits Per Role overrides the site-wide limit,
	and with several such roles the most generous one counts."""
	settings = provider.settings()
	roles = set(frappe.get_roles(user))
	mine = [cint(row.questions_per_day) for row in settings.get("role_limits") or [] if row.role in roles]
	if mine:
		return 0 if 0 in mine else max(mine)
	return cint(settings.get("daily_question_limit"))


def _over_limit(me):
	limit = limit_for(me["user"])
	return limit if limit and _used_today(me["user"]) >= limit else 0


def _think(text, rows, me, context, started):
	limit = _over_limit(me) if provider.key() else 0
	if limit:
		quick = _fallback(text)
		note = _("You have used today's {0} AI questions. Quick answers still work; the AI answers again tomorrow.").format(limit)
		return _reply(text, quick + "\n\n" + note if quick else note, "rules", started, "answered" if quick else "failed")
	issue = provider.key() and provider.account_issue()
	if issue:
		quick = _fallback(text)
		said = _account(me, issue)
		return _reply(text, quick + "\n\n" + said if quick else said, "rules", started, "answered" if quick else "failed")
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
			issue = provider.account_problem(error)
			frappe.log_error(title="AI Assistant", message=frappe.get_traceback())
			if issue:
				quick = _fallback(text)
				said = _account(me, issue)
				return _reply(text, quick + "\n\n" + said if quick else said, "rules", started, "answered" if quick else "failed")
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


def _account(me, issue):
	"""The provider refused because of the account, so trying again will not help: say why to admins, and who to ask to everyone else."""
	if me["admin"]:
		return _("The AI provider refused the request: {0}").format(issue) + "\n" + _("Fix it in the provider's account or change the key or provider in AI Settings.")
	return _("The AI is not available right now. Ask your administrator to check AI Settings. Quick answers still work.")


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
def ask(text=None, history=None, context=None, lang=None, files=None, lang2=None):
	guard.start()
	text = guard.text(text, _("Your question"), guard.MAX_TEXT, required=True)
	rows = guard.history(history)
	place = _context(context)
	me = _me()
	_reset()
	lang = _language(lang)
	lang2 = _also(lang2)
	started = time.time()
	attached = attachments.names(files)
	quick = None if attached else _quick(text, me)
	if quick:
		return _reply(text, quick, "rules", started)
	if attached and not provider.key():
		return _reply(text, _("Reading attached files needs the AI. Add an API key in AI Settings."), "rules", started, "failed")
	if provider.key() and _worker_free():
		ticket = frappe.generate_hash(length=16)
		frappe.cache.set_value(JOB + ticket, {"user": frappe.session.user, "done": False}, expires_in_sec=JOB_LIFE)
		frappe.enqueue("chat_assistant.api.chat.run_job", queue="short", timeout=240, ticket=ticket, text=text, rows=rows, place=place, lang=lang, files=attached, lang2=lang2)
		return {"queued": True, "ticket": ticket}
	frappe.local.chat_assistant_files = attachments.read(attached)
	return _think(text, rows, me, place, started)


def run_job(ticket, text, rows, place, lang=None, files=None, lang2=None):
	guard.start(guard.JOB_DEADLINE)
	_reset()
	_language(lang)
	_also(lang2)
	frappe.local.chat_assistant_files = attachments.read(files or [])
	frappe.local.chat_assistant_ticket = ticket
	started = time.time()
	try:
		reply = _think(text, rows, _me(), place, started)
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title="AI Assistant job", message=frappe.get_traceback())
		reply = {"answer": _("Sorry, I could not answer that just now. Please try again."), "suggest": [], "status": "failed"}
	frappe.cache.set_value(JOB + ticket, {"user": frappe.session.user, "done": True, "reply": reply}, expires_in_sec=JOB_LIFE)
	provider.clear_part(ticket)


@frappe.whitelist()
def result(ticket):
	ticket = guard.text(ticket, _("Answer"), 40, required=True)
	job = frappe.cache.get_value(JOB + ticket)
	if not job:
		return {"done": True, "lost": True}
	if job["user"] != frappe.session.user:
		frappe.throw(_("This answer belongs to another user."), frappe.PermissionError)
	if not job["done"]:
		return {"done": False, "step": frappe.cache.get_value("chat_assistant:step:" + ticket), "part": frappe.cache.get_value(provider.PART_KEY + ticket) or ""}
	return {"done": True, "reply": job["reply"]}


def _message(row):
	return actions.message_of(row)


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
		# The rollback undid the change and the claim on the proposal; record that it was tried and refused, so it is not run again.
		actions.finish(store, "Failed", reason)
		frappe.db.set_value(actions.PROPOSAL, store["id"], "decided_on", now_datetime(), update_modified=False)
		return {"answer": _("Not saved: {0}").format(reason) + "\n" + _("Tell me what to change and I will prepare it again."), "failed": True}
	log = frappe.db.get_value(actions.PROPOSAL, store["id"], "question")
	if log:
		frappe.db.set_value("AI Question", log, "action", f"{verb} {store['doctype']} {name}"[:140], update_modified=False)
	link = f"[[{store['doctype']}/{name}|{name}]]" if store["action"] not in ("add_field", "add_validation") else ""
	if store["action"] == "add_validation":
		return {"answer": _("Added the rule [[AI Validation/{0}|{0}]]. Every {1} save is now checked: {2}").format(name, _(store["doctype"]), store["rule"])}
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
	actions.take(guard.text(ticket, _("Request"), 40, required=True), "Rejected")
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
		frappe.response["filename"] = f"chat-assistant-{log}.xlsx"
		frappe.response["filecontent"] = make_xlsx(data, provider.name()[:31]).getvalue()
		return
	buffer = io.StringIO()
	writer = csv.writer(buffer)
	writer.writerow(columns)
	for item in rows:
		writer.writerow([_csv_cell(item.get(column)) for column in columns])
	frappe.response["type"] = "download"
	frappe.response["filename"] = f"chat-assistant-{log}.csv"
	frappe.response["filecontent"] = buffer.getvalue().encode("utf-8-sig")


@frappe.whitelist(methods=["POST"])
def try_tool(name, values=None):
	from chat_assistant.assistant import custom
	frappe.only_for("System Manager")
	guard.start()
	_reset()
	values = frappe.parse_json(values) if isinstance(values, str) else (values or {})
	result = custom.run(guard.text(name, _("Tool"), 140, required=True), values if isinstance(values, dict) else {}, ignore_enabled=True)
	table = getattr(frappe.local, "chat_assistant_table", None)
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
	languages = [{"code": code, "name": name, "label": frappe.db.get_value("Language", code, "language_name") or name} for code, name in LANGUAGES.items()]
	from chat_assistant.assistant import profile
	return {**profile.summary(), "suggest": profile.starters() or _own_starters() or STARTERS, "smart": bool(provider.key()), "log": bool(frappe.has_permission("AI Question", "read")), "hidden": hidden, "languages": languages, "name": provider.name(), "avatar": provider.avatar()}


@frappe.whitelist()
def set_profile(name=None):
	"""Switch the person's profile; "-" or empty means no profile. Only profiles that fit their roles can be chosen."""
	from chat_assistant.assistant import profile
	profile.choose(cstr(name).strip() or profile.GENERAL)
	return starters()


RECENT = 30


@frappe.whitelist()
def recent():
	"""The user's own latest distinct questions, for the side panel of the assistant's page."""
	rows = frappe.get_all("AI Question", filters={"user": frappe.session.user}, fields=["name", "question", "asked_on", "outcome"], order_by="asked_on desc", limit_page_length=RECENT * 3)
	out, seen = [], set()
	for row in rows:
		text = re.sub(r"\s+", " ", row.question or "").strip()
		if not text or text.lower() in seen:
			continue
		seen.add(text.lower())
		out.append({"name": row.name, "question": text[:200], "outcome": row.outcome, "when": format_datetime(row.asked_on, "d MMM, h:mm a") if row.asked_on else "",
			"at": str(row.asked_on) if row.asked_on else None})
		if len(out) >= RECENT:
			break
	return out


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
