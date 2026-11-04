from frappe.model.document import Document


class AISchedule(Document):
	def validate(self):
		from nova.assistant import schedules
		schedules.validate_schedule(self)
