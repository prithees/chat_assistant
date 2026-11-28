from frappe.model.document import Document


class AISchedule(Document):
	def validate(self):
		from chat_assistant.assistant import schedules
		schedules.validate_schedule(self)
