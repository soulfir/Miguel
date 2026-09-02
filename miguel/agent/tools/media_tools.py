"""Media generation tools for Miguel — image generation and TTS.

Provides image generation (via DALL-E/Fal APIs) and text-to-speech
(via ElevenLabs API). Uses direct HTTP calls to avoid heavy SDK deps.
"""

import base64
import json
import os
from pathlib import Path
from typing import Optional

import requests

from miguel.agent.tools.error_utils import safe_tool
from miguel.agent.config import USER_FILES_DIR


@safe_tool
def generate_image(
    prompt: str,
    provider: str = "openai",
    size: str = "1024x1024",
    filename: str = "",
) -> str:
    """Generate an image from a text prompt.

    Args:
        prompt: Description of the image to generate.
        provider: Image generation provider — 'openai' (DALL-E 3) or 'fal'.
            Requires OPENAI_API_KEY or FAL_KEY environment variable.
        size: Image size — '1024x1024', '1024x1792', '1792x1024'.
        filename: Output filename (saved to user_files/). Auto-generated if empty.

    Returns:
        Path to the generated image, or error if API key missing.
    """
    if provider == "openai":
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            return "Error: OPENAI_API_KEY not set. Add it to .env to use image generation."

        response = requests.post(
            "https://api.openai.com/v1/images/generations",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": "dall-e-3", "prompt": prompt, "size": size, "n": 1, "response_format": "b64_json"},
            timeout=120,
        )

        if response.status_code != 200:
            return f"Error: OpenAI API returned {response.status_code}: {response.text[:300]}"

        data = response.json()
        img_b64 = data["data"][0]["b64_json"]
        revised_prompt = data["data"][0].get("revised_prompt", prompt)

    elif provider == "fal":
        api_key = os.environ.get("FAL_KEY")
        if not api_key:
            return "Error: FAL_KEY not set. Add it to .env to use Fal image generation."

        response = requests.post(
            "https://fal.run/fal-ai/flux/schnell",
            headers={"Authorization": f"Key {api_key}", "Content-Type": "application/json"},
            json={"prompt": prompt, "image_size": size},
            timeout=120,
        )

        if response.status_code != 200:
            return f"Error: Fal API returned {response.status_code}: {response.text[:300]}"

        data = response.json()
        img_url = data.get("images", [{}])[0].get("url")
        if img_url:
            img_data = requests.get(img_url, timeout=30).content
            img_b64 = base64.b64encode(img_data).decode()
        else:
            return "Error: No image URL in Fal response."
        revised_prompt = prompt
    else:
        return f"Unknown provider '{provider}'. Use 'openai' or 'fal'."

    # Save image
    if not filename:
        import time
        filename = f"generated_{int(time.time())}.png"

    out_path = Path(USER_FILES_DIR) / filename
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(base64.b64decode(img_b64))

    return (
        f"Image generated and saved to: {out_path}\n"
        f"Size: {size}\n"
        f"Prompt used: {revised_prompt[:200]}"
    )


@safe_tool
def text_to_speech(
    text: str,
    voice: str = "alloy",
    provider: str = "openai",
    filename: str = "",
) -> str:
    """Convert text to speech audio.

    Args:
        text: Text to convert to speech.
        voice: Voice to use. OpenAI voices: alloy, echo, fable, onyx, nova, shimmer.
            ElevenLabs: provide a voice ID.
        provider: TTS provider — 'openai' or 'elevenlabs'.
            Requires OPENAI_API_KEY or ELEVENLABS_API_KEY.
        filename: Output filename (saved to user_files/). Auto-generated if empty.

    Returns:
        Path to the generated audio file.
    """
    if provider == "openai":
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            return "Error: OPENAI_API_KEY not set."

        response = requests.post(
            "https://api.openai.com/v1/audio/speech",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": "tts-1", "input": text[:4096], "voice": voice},
            timeout=60,
        )

        if response.status_code != 200:
            return f"Error: OpenAI TTS returned {response.status_code}: {response.text[:300]}"

        audio_data = response.content
        ext = "mp3"

    elif provider == "elevenlabs":
        api_key = os.environ.get("ELEVENLABS_API_KEY")
        if not api_key:
            return "Error: ELEVENLABS_API_KEY not set."

        voice_id = voice if len(voice) > 10 else "21m00Tcm4TlvDq8ikWAM"  # Default: Rachel
        response = requests.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
            headers={"xi-api-key": api_key, "Content-Type": "application/json"},
            json={"text": text[:5000], "model_id": "eleven_monolingual_v1"},
            timeout=60,
        )

        if response.status_code != 200:
            return f"Error: ElevenLabs returned {response.status_code}: {response.text[:300]}"

        audio_data = response.content
        ext = "mp3"
    else:
        return f"Unknown provider '{provider}'. Use 'openai' or 'elevenlabs'."

    # Save audio
    if not filename:
        import time
        filename = f"speech_{int(time.time())}.{ext}"

    out_path = Path(USER_FILES_DIR) / filename
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(audio_data)

    return f"Audio generated and saved to: {out_path}\nText length: {len(text)} chars, Voice: {voice}"
