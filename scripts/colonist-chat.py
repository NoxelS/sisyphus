#!/usr/bin/env python3
"""Chat with the Sisyphus pilot colonists over LiteLLM A2A."""

import argparse
import getpass
import json
import os
import sys
import urllib.request
import uuid


def send_message(url, key, prompt, context_id):
    message_id = str(uuid.uuid4())
    message = {"messageId": message_id, "role": "ROLE_USER", "parts": [{"text": prompt}]}
    if context_id:
        message["contextId"] = context_id
    body = {
        "jsonrpc": "2.0",
        "id": message_id,
        "method": "SendMessage",
        "params": {"message": message},
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "Sisyphus-Colonist-Chat/1.0",
            "A2A-Version": "1.0",
        },
    )
    request.add_unredirected_header("Authorization", f"Bearer {key}")
    with urllib.request.urlopen(request, timeout=120) as response:
        payload = json.load(response)
    if error := payload.get("error"):
        raise ValueError(error.get("message", "The agent rejected the request."))
    result = payload["result"]
    reply = result.get("message", result)
    text = "\n".join(part["text"] for part in reply.get("parts", []) if "text" in part)
    if not text:
        raise ValueError("The agent returned no text.")
    return text, reply.get("contextId", context_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("colonist", choices=("alice", "bob", "claire", "david", "kevin"))
    parser.add_argument("message", nargs="?", help="send one message and exit")
    parser.add_argument("--base-url", default="https://ai.noel.fyi", help="LiteLLM gateway URL")
    args = parser.parse_args()
    key = os.environ.get("LITELLM_API_KEY")
    if not key:
        if not sys.stdin.isatty():
            parser.error("set LITELLM_API_KEY before piping input")
        key = getpass.getpass("LiteLLM API key: ").strip()
        if not key:
            parser.error("a LiteLLM API key is required")
    url = f"{args.base_url.rstrip('/')}/a2a/{args.colonist}"
    context_id = None
    interactive = args.message is None and sys.stdin.isatty()
    try:
        while True:
            prompt = args.message
            if prompt is None:
                prompt = input("you> " if interactive else "")
            if prompt.strip() == "/quit":
                return 0
            if prompt.strip():
                try:
                    text, context_id = send_message(url, key, prompt, context_id)
                    print(f"{args.colonist}> {text}" if interactive else text)
                except (KeyError, OSError, ValueError) as error:
                    print(f"Request failed: {error}", file=sys.stderr)
                    if not interactive:
                        return 1
            if args.message is not None:
                return 0
    except (EOFError, KeyboardInterrupt):
        return 0


if __name__ == "__main__":
    sys.exit(main())
