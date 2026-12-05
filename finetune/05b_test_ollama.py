"""Seven prompts to kaia-lora, printed for reading. 05c is the one that counts.

No options are sent, so the Modelfile's SYSTEM prompt and num_ctx apply. A
num_ctx of 2048 here truncated the prompt and reloaded the model.
"""
import requests
import json
import sys

PROMPTS = [
    "who are you, kaia?",
    "what's your opinion on snow crash?",
    "tell me about your 'voice'.",
    "can you help me with some psychotherapy?",
    "do you have a status report for me?",
    "how's your day going, really?",
    "what do you think of the internet these days?"
]

URL = "http://localhost:11434/api/chat"
MODEL = sys.argv[1] if len(sys.argv) > 1 else "kaia-lora"

print("="*60)
print(f"Testing {MODEL} via Ollama Chat API")
print("="*60)

for p in PROMPTS:
    print(f"\nUser: {p}")
    data = {
        "model": MODEL,
        "messages": [
            {
                "role": "user",
                "content": p
            }
        ],
        "stream": False
    }
    try:
        response = requests.post(URL, json=data, timeout=300)
        response.raise_for_status()
        res_json = response.json()
        print(f"Kaia: {res_json['message']['content'].strip()}")
    except Exception as e:
        print(f"Error querying Ollama: {e}")

