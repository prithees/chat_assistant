def boot_session(bootinfo):
	"""The assistant's name, so the chat shows it before its first request."""
	from chat_assistant.assistant import provider
	bootinfo.ai_assistant_name = provider.name()
	bootinfo.ai_assistant_avatar = provider.avatar()
