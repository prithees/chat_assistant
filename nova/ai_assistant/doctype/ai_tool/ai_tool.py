from frappe.model.document import Document


class AITool(Document):
	def validate(self):
		from nova.assistant import custom
		custom.validate_tool(self)
