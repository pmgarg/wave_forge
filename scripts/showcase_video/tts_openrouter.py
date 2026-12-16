"""Text to speech through OpenRouter (OpenAI audio models). The key is injected by the network proxy."""
import base64, json, sys, urllib.request, wave

def speak(text, out_wav, model="openai/gpt-audio-mini", voice="marin",
          style="Read this narration for a technical product demo video. Speak naturally and warmly, "
                "like an engineer presenting to colleagues, at a calm, clear pace. Read the text exactly as written, "
                "nothing else."):
    body = {"model": model, "modalities": ["text", "audio"], "audio": {"voice": voice, "format": "pcm16"},
            "stream": True,
            "messages": [{"role": "system", "content": style},
                         {"role": "user", "content": text}]}
    req = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer proxy-injected"})
    pcm = bytearray(); transcript = []; usage = None
    with urllib.request.urlopen(req, timeout=300) as r:
        for raw in r:
            line = raw.decode().strip()
            if not line.startswith("data:") or line.endswith("[DONE]"):
                continue
            ev = json.loads(line[5:])
            usage = ev.get("usage") or usage
            for ch in ev.get("choices", []):
                a = ch.get("delta", {}).get("audio") or {}
                if a.get("data"): pcm += base64.b64decode(a["data"])
                if a.get("transcript"): transcript.append(a["transcript"])
    with wave.open(out_wav, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(bytes(pcm))
    return len(pcm) / 48000, "".join(transcript), usage

if __name__ == "__main__":
    secs, tr, usage = speak(sys.argv[1], sys.argv[2], *(sys.argv[3:5]))
    print(f"{secs:.1f}s", json.dumps(usage)[:300]); print("transcript:", tr[:300])
