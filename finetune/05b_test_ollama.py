"""Seven prompts to kaia-lora, printed for reading. 05c is the one that counts.

    python finetune/05b_test_ollama.py kaia-lora:candidate ~/Pictures/a.jpg ~/Pictures/b.png

Pictures named after the model are shown to it too. Name some with things only a model
that sees them can say: one with a broken picture input answers just as fluently.

No options are sent, so the Modelfile's SYSTEM prompt and num_ctx apply. A
num_ctx of 2048 here truncated the prompt and reloaded the model.
"""
import base64
import sys
from pathlib import Path

import requests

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

TURNS = [(p, None) for p in PROMPTS] + [("what's in this picture?", Path(p)) for p in sys.argv[2:]]

for p, picture in TURNS:
    print(f"\nUser: {p}" + (f" [{picture.name}]" if picture else ""))
    data = {
        "model": MODEL,
        "messages": [
            {
                "role": "user",
                "content": p,
                **({"images": [base64.b64encode(picture.read_bytes()).decode()]} if picture else {})
            }
        ],
        # Gemma 4 thinks before every line unless told not to, which hers was never trained to do.
        "think": False,
        "stream": False
    }
    try:
        response = requests.post(URL, json=data, timeout=300)
        response.raise_for_status()
        res_json = response.json()
        print(f"Kaia: {res_json['message']['content'].strip()}")
    except Exception as e:
        print(f"Error querying Ollama: {e}")

