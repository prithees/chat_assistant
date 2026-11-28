app_name = "chat_assistant"
app_title = "AI Assistant"
app_publisher = "Thirvusoft"
app_description = "AI Assistant, a chat assistant that answers from the site's own data"
app_email = "core@thirvusoft.co.in"
app_license = "mit"

app_include_js = ["chat_assistant_dock.bundle.js"]

after_install = "chat_assistant.install.after_install"

boot_session = "chat_assistant.boot.boot_session"

permission_query_conditions = {"AI Document": "chat_assistant.assistant.knowledge.document_query"}

has_permission = {"AI Document": "chat_assistant.assistant.knowledge.document_permission"}

doc_events = {
	"*": {
		"validate": "chat_assistant.assistant.validations.on_validate",
		"before_submit": "chat_assistant.assistant.validations.on_submit",
		"after_insert": "chat_assistant.assistant.triggers.handle",
		"on_update": "chat_assistant.assistant.triggers.handle",
		"on_submit": "chat_assistant.assistant.triggers.handle",
		"on_cancel": "chat_assistant.assistant.triggers.handle",
	}
}

scheduler_events = {
	"hourly": ["chat_assistant.assistant.actions.expire"],
	"cron": {
		"*/10 * * * *": ["chat_assistant.assistant.schedules.run_due"],
		"*/15 * * * *": ["chat_assistant.assistant.proactive.run_due"],
	}
}
