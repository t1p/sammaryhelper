"""Пагинация TDLib: короткая страница не означает конец, граница может повторяться."""
from __future__ import annotations

async def read_history(client, chat_id=None, username=None, *, limit=100,
                       max_pages=200, since=None, from_message_id=None, on_page=None, stop_id=None):
    if limit < 1 or max_pages < 1:
        raise ValueError("Некорректный limit/max_pages")
    messages = {}
    cursor = from_message_id
    complete = False
    reason = "max_pages"
    pages = 0
    for _ in range(max_pages):
        response = await client.history(chat_id=chat_id, username=username if chat_id is None else None,
                                        limit=min(100, limit - len(messages) + (1 if cursor is not None else 0)), from_message_id=cursor)
        returned_id = response.get("chatId", chat_id)
        if chat_id is not None and returned_id != chat_id:
            raise ValueError("LazGram вернул другой chatId")
        chat_id = returned_id
        page = response.get("messages", [])
        pages += 1
        if not page:
            complete, reason = True, None
            break
        page_cursor = min(m["id"] for m in page)
        selected = [m for m in page if m["id"] not in messages
                    and (cursor is None or m["id"] < cursor)
                    and (since is None or m.get("date", 0) >= since)
                    and (stop_id is None or m["id"] >= stop_id)]
        selected = selected[:limit - len(messages)]
        next_cursor = min(m["id"] for m in selected) if selected else cursor
        if on_page is not None:
            await on_page(chat_id, selected, next_cursor)
        messages.update((m["id"], m) for m in selected)
        if stop_id is not None and any(m["id"] <= stop_id for m in page):
            reason = "incremental_boundary"
            break
        if since is not None and any(m.get("date", 0) < since for m in page):
            reason = "since_boundary"
            break
        if len(messages) >= limit:
            reason = "requested_limit"
            break
        if cursor is not None and page_cursor >= cursor:
            reason = "no_progress"
            break
        cursor = next_cursor
    return {"chatId": chat_id, "messages": list(messages.values()),
            "pages": pages, "complete": complete, "limit_reason": reason,
            "cursor": next_cursor if pages and 'next_cursor' in locals() else cursor}
