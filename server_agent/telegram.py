import httpx

MAX_LENGTH = 4096


def split_message(text: str, limit: int = MAX_LENGTH) -> list[str]:
    """Splits text into chunks under Telegram's limit, preferring line breaks."""
    chunks = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut <= 0:
            cut = limit
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        chunks.append(text)
    return chunks


def send_message(bot_token: str, chat_id: str, text: str) -> None:
    # Plain text (no parse_mode) so log output and model text never break Markdown/HTML parsing
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    for chunk in split_message(text):
        response = httpx.post(url, json={"chat_id": chat_id, "text": chunk}, timeout=30)
        if response.is_error:
            # raise_for_status() would put the URL, and so the token, in the traceback
            raise RuntimeError(f"Telegram returned {response.status_code}: {response.text[:500]}")
