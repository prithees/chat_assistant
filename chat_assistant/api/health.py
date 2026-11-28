import frappe
from frappe import _
from frappe.utils import add_to_date, cint, format_datetime, now_datetime

from chat_assistant.assistant import provider

FAIL_WINDOW_HOURS = 24
FAIL_MIN_QUESTIONS = 5
FAIL_SHARE = 0.3


def _item(key, level, title, detail="", label=None, route=None, admin_only=False):
	return {"key": key, "level": level, "title": title, "detail": detail, "action": {"label": label, "route": route} if label else None, "admin_only": admin_only}


def _workers():
	try:
		from frappe.utils.background_jobs import get_workers
		return len(get_workers())
	except Exception:
		return 0


@frappe.whitelist()
def status():
	"""What stops the assistant from working well right now. Everyone sees what affects their answers; System Managers also see how to fix it."""
	admin = "System Manager" in frappe.get_roles()
	settings = provider.settings()
	found = []
	if not provider.key():
		found.append(_item("key", "error", _("No AI key is set, so only quick answers work."), _("Add an API key in AI Settings to answer free-form questions."), _("Open AI Settings"), "Form/AI Settings"))
	elif settings.get("assistant_provider") == "OpenAI compatible" and not settings.get("assistant_base_url"):
		found.append(_item("base", "warn", _("OpenAI compatible is picked but no API base URL is set, so Anthropic is used."), "", _("Open AI Settings"), "Form/AI Settings", admin_only=True))
	if provider.key():
		until = provider.quota_until()
		issue = provider.account_issue()
		if issue:
			found.append(_item("account", "error", _("The AI provider refuses requests: {0}").format(issue) if admin else _("AI answers are not available right now."),
				_("Fix it in the provider's account, or change the key or provider in AI Settings.") if admin else _("Quick answers still work. Ask your administrator to check AI Settings."),
				_("Open AI Settings") if admin else None, "Form/AI Settings" if admin else None))
		elif until:
			found.append(_item("quota", "error", _("AI answers are paused until {0}: every model has used up today's limit.").format(format_datetime(until, "d MMM, h:mm a")),
				_("Quick answers still work. A paid plan, or another model in AI Settings, removes the pause.") if admin else _("Quick answers still work."),
				_("Open AI Settings") if admin else None, "Form/AI Settings" if admin else None))
		elif provider.down():
			found.append(_item("down", "warn", _("The AI service is not answering right now. Try again in a minute.")))
		else:
			resting = [name for name in provider.models() if provider._resting_until(name)]
			if resting:
				found.append(_item("resting", "warn", _("{0} has used up today's limit; the other models answer meanwhile, often with more tokens.").format(", ".join(resting)),
					"", _("See usage"), "query-report/AI Usage", admin_only=True))
	if not _workers():
		found.append(_item("worker", "warn", _("No background worker is running, so answers are limited to about a minute and scheduled questions do not run."),
			_("Start the bench (bench start) or the worker service."), admin_only=True))
	try:
		from frappe.utils.scheduler import is_scheduler_disabled
		scheduler_off = is_scheduler_disabled(verbose=False)
	except Exception:
		scheduler_off = False
	if scheduler_off and frappe.db.count("AI Schedule", {"enabled": 1}):
		found.append(_item("scheduler", "warn", _("The scheduler is off, so scheduled questions are not being asked."), _("Run: bench --site {0} enable-scheduler").format(frappe.local.site), admin_only=True))
	since = add_to_date(now_datetime(), hours=-FAIL_WINDOW_HOURS)
	asked = frappe.db.count("AI Question", {"asked_on": (">=", since), "source": ("in", ["AI", "SQL"])})
	failed = frappe.db.count("AI Question", {"asked_on": (">=", since), "source": ("in", ["AI", "SQL"]), "outcome": "failed"})
	if asked >= FAIL_MIN_QUESTIONS and failed / asked > FAIL_SHARE:
		found.append(_item("failures", "warn", _("{0} of {1} AI questions failed in the last day.").format(failed, asked), "", _("See usage"), "query-report/AI Usage", admin_only=True))
	from chat_assistant.api import chat
	limit = chat.limit_for(frappe.session.user)
	if limit and provider.key():
		used = chat._used_today(frappe.session.user)
		if used >= limit:
			found.append(_item("limit", "warn", _("You have used today's {0} AI questions. Quick answers still work; AI answers come back tomorrow.").format(limit)))
	shown = [row for row in found if admin or not row["admin_only"]]
	for row in shown:
		row.pop("admin_only", None)
	return {"items": shown, "admin": admin}
