import contextlib
import io
import os

import frappe

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
GEMINI_MODELS = "gemini-2.5-flash, gemini-flash-lite-latest, gemini-flash-latest"


def after_install():
	configure()
	frappe.db.commit()
	# Checks must not run inside install-app: frappe.flags.in_install skips permission checks,
	# and run_all rolls back the transaction. A worker runs them once the install is committed.
	frappe.enqueue("chat_assistant.install.run_checks", queue="long", timeout=1500, enqueue_after_commit=True)


def configure():
	"""Fill AI Settings from site config. Keys (all optional):
	chat_assistant_api_key (or env CHAT_ASSISTANT_API_KEY / GEMINI_API_KEY), chat_assistant_provider, chat_assistant_base_url, chat_assistant_models.
	Without them, an empty base URL defaults to Gemini; an existing key is never cleared."""
	from frappe.utils.password import get_decrypted_password
	from chat_assistant.assistant import provider

	conf = frappe.conf
	settings = frappe.get_single("AI Settings")
	key = conf.get("chat_assistant_api_key") or os.environ.get("CHAT_ASSISTANT_API_KEY") or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("GEMINI_API_KEY")
	saved = get_decrypted_password("AI Settings", "AI Settings", "claude_api_key", raise_exception=False) or ""
	# An Anthropic key means Claude; otherwise the OpenAI-compatible (Gemini by default) endpoint.
	anthropic = str(key or saved).startswith("sk-ant-")
	settings.assistant_provider = conf.get("chat_assistant_provider") or ("Anthropic" if anthropic else "OpenAI compatible")
	if conf.get("chat_assistant_base_url") or not settings.assistant_base_url:
		settings.assistant_base_url = conf.get("chat_assistant_base_url") or GEMINI_BASE
	if conf.get("chat_assistant_models"):
		settings.claude_model = conf.get("chat_assistant_models")
	elif settings.assistant_provider == "Anthropic" and "claude" not in (settings.claude_model or ""):
		settings.claude_model = provider.CLAUDE_MODELS
	elif settings.assistant_provider != "Anthropic" and settings.assistant_base_url == GEMINI_BASE and "gemini" not in (settings.claude_model or ""):
		settings.claude_model = GEMINI_MODELS
	if key:
		settings.claude_api_key = key
	settings.flags.ignore_permissions = True
	settings.save()
	frappe.clear_cache(doctype="AI Settings")
	print(f"AI Assistant: AI Settings -> {settings.assistant_provider}, {settings.assistant_base_url}, {settings.claude_model}, key {'set' if key else 'unchanged'}")


def run_checks():
	from chat_assistant.assistant import check

	out = io.StringIO()
	with contextlib.redirect_stdout(out):
		result = check.run_all()
	report = out.getvalue()
	frappe.logger("chat_assistant").info("AI Assistant checks %s/%s passed\n%s", result["passed"], result["total"], report)
	if result["passed"] != result["total"]:
		frappe.log_error(title=f"AI Assistant checks: {result['passed']}/{result['total']} passed", message=report)
		frappe.db.commit()
	print(report, end="")
	return result
