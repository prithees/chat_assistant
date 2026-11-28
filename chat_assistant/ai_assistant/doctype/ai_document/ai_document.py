import frappe
from frappe import _
from frappe.model.document import Document


class AIDocument(Document):
	def validate(self):
		if self.attachment and (self.is_new() or self.has_value_changed("attachment")):
			from chat_assistant.assistant.knowledge import MAX_CONTENT, document_text
			text = document_text(self.attachment)
			if not text or not text.strip():
				frappe.throw(_("The assistant cannot read the text in this file. Use a PDF with real text, Word, Excel or a text file, or paste the text into Content."))
			self.content = text[:MAX_CONTENT]
		if not (self.content or "").strip():
			frappe.throw(_("Attach a file or fill in Content."))
