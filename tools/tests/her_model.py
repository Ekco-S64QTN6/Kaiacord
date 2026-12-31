"""What the generation stage needs of a `MessageProcessor` built without its constructor
to ask Ollama which open model her replies come from."""
from types import SimpleNamespace


class Client:
    async def show(self, model):
        return {"details": {"family": "gemma4", "parameter_size": "11.9B"}}


def her_model():
    """(client, config)"""
    return Client(), SimpleNamespace(replies_model="kaia-lora", chat_model="gemma3:12b")
