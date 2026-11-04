app_name = "nova"
app_title = "NOVA"
app_publisher = "Thirvusoft"
app_description = "NOVA, a chat assistant that answers from the site's own data"
app_email = "core@thirvusoft.co.in"
app_license = "mit"

app_include_js = ["nova_dock.bundle.js"]

doc_events = {
	"*": {
		"validate": "nova.assistant.validations.on_validate",
		"before_submit": "nova.assistant.validations.on_submit",
	}
}

scheduler_events = {
	"cron": {
		"*/10 * * * *": ["nova.assistant.schedules.run_due"],
	}
}
