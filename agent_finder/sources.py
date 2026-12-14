"""Bounded public Telegram readers. No join, login, retry, or messaging operations."""

from __future__ import annotations

import asyncio
import os
import re
import sqlite3
import sys
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from getpass import GetPassWarning, getpass
from pathlib import Path
from warnings import catch_warnings, simplefilter

from agents_parser.channel import _iter_all, _parse_html, _visible_text, parse_channel_page
from agents_parser.fetch import _urllib_transport
from agents_parser.norm import parse_tme_link


_MENTION = re.compile(r"(?<![\w@./-])(?:@[a-z0-9_]+|(?:https?://)?(?:t\.me|telegram\.me)/(?:s/)?[a-z0-9_]+(?:/[0-9]+)?)(?![\w@/-]|\.[a-z0-9])", re.I | re.ASCII)
_BARE_USERNAME = re.compile(r"[a-z][a-z0-9_]{3,31}", re.I | re.ASCII)


class CollectionStopped(RuntimeError):
    pass


def username(value: str) -> str | None:
    value = value.strip()
    parsed = parse_tme_link(f"@{value}" if _BARE_USERNAME.fullmatch(value) else value)
    return parsed.username if parsed is not None and parsed.syntax in ("username_link", "post_link") else None


def mentions(text: str):
    for match in _MENTION.finditer(text):
        candidate = username(match.group())
        if candidate is not None:
            yield candidate, match.start(), match.end()


@dataclass(frozen=True)
class Observation:
    source: str
    post_id: int
    text: str
    published_at: str | None = None
    from_forward: bool = False


@dataclass(frozen=True)
class Batch:
    status: str = "unknown"
    observations: tuple[Observation, ...] = ()
    discoveries: tuple[str, ...] = ()


def _is_challenge(html: str) -> bool:
    for node in _iter_all(_parse_html(html)):
        if node.tag == "title":
            title = _visible_text(node).casefold().rstrip(".…!? ")
            if title in {
                "just a moment", "captcha", "are you a robot", "ddos-guard",
                "attention required! | cloudflare", "just a moment... | cloudflare",
            }:
                return True
        if node.tag == "form" and node.attrs.get("id") == "challenge-form":
            return True
        if node.tag == "script" and (node.attrs.get("src") or "").startswith("/cdn-cgi/challenge-platform/"):
            return True
    return False


class PublicReader:
    def __init__(self, *, transport=_urllib_transport, clock=time.monotonic, sleep=time.sleep):
        self._transport, self._clock, self._sleep = transport, clock, sleep
        self._next = 0.0
        self._stop = False

    def read(self, source: str, limit: int) -> Batch:
        if self._stop:
            raise CollectionStopped("Публичный просмотр остановлен после ограничения Telegram.")
        if username(source) != source:
            raise ValueError("Ожидался нормализованный публичный username.")
        delay = self._next - self._clock()
        if delay > 0:
            self._sleep(delay)
        self._next = self._clock() + 3
        try:
            status, _, raw = self._transport(
                f"https://t.me/s/{source}", connect_timeout=8, read_timeout=10,
                max_bytes=2_000_000, user_agent="AgentFinder/2.0",
            )
        except OSError as exc:
            self._stop = True
            raise CollectionStopped("Ошибка подключения к Telegram; сбор остановлен.") from exc
        html = raw.decode("utf-8", errors="replace")
        page = parse_channel_page(html) if status == 200 and len(raw) < 2_000_000 else None
        if status == 429 or (
            status in (200, 403, 503) and (page is None or page.not_found) and _is_challenge(html[:65536])
        ):
            self._stop = True
            raise CollectionStopped("Telegram ограничил доступ; сбор остановлен без повтора.")
        if page is None or page.not_found:
            return Batch()
        observations = [Observation(source, 0, page.description or "")]
        observations.extend(Observation(source, p["post_id"], p["text"], p["date"])
                            for p in sorted(page.posts, key=lambda p: p["post_id"], reverse=True)[:limit])
        return Batch("public", tuple(observations))


class TelegramReader:
    def __init__(self, client, functions, types, errors, *, clock=time.monotonic, sleep=asyncio.sleep):
        self.client, self.functions, self.types, self.errors = client, functions, types, errors
        self._clock, self._sleep = clock, sleep
        self._next = 0.0
        self._stop = False

    async def _call(self, request):
        if self._stop:
            raise CollectionStopped("Сбор Telegram API уже остановлен.")
        delay = self._next - self._clock()
        if delay > 0:
            await self._sleep(delay)
        self._next = self._clock() + 3
        try:
            return await asyncio.wait_for(self.client(request), timeout=20)
        except (self.errors.UsernameInvalidError, self.errors.UsernameNotOccupiedError,
                self.errors.ChannelPrivateError):
            return None
        except self.errors.FloodWaitError as exc:
            self._stop = True
            raise CollectionStopped(f"Telegram требует паузу {exc.seconds} с; сбор остановлен.") from exc
        except (self.errors.RPCError, TimeoutError, asyncio.TimeoutError, OSError, ValueError) as exc:
            self._stop = True
            raise CollectionStopped("Запрос Telegram API не выполнен; сбор остановлен без повтора.") from exc

    def _public_channels(self, result):
        return {chat.id: chat for chat in getattr(result, "chats", ())
                if isinstance(chat, self.types.Channel) and chat.username and username(chat.username)}

    def _batch(self, result, channels, source=None):
        discoveries = dict.fromkeys(chat.username.lower() for chat in channels.values()) if source is None else {}
        observations = []
        for message in getattr(result, "messages", ()):
            if not isinstance(message, self.types.Message):
                continue
            owner = channels.get(getattr(message.peer_id, "channel_id", None))
            if owner is None or (source is not None and owner.username.lower() != source):
                continue
            post_id, date = message.id, message.date
            if message.fwd_from is not None:
                forwarded = message.fwd_from
                origin = channels.get(getattr(forwarded.from_id, "channel_id", None))
                if origin is None:
                    continue
                discoveries[origin.username.lower()] = None
                if not forwarded.channel_post:
                    continue
                owner, post_id, date = origin, forwarded.channel_post, forwarded.date
            text = message.message or ""
            for entity in message.entities or ():
                if isinstance(entity, self.types.MessageEntityTextUrl) and username(entity.url) is not None:
                    text += "\n" + entity.url
            published = date.isoformat() if isinstance(date, datetime) else None
            observations.append(Observation(owner.username.lower(), post_id, text, published, message.fwd_from is not None))
        return Batch("public", tuple(observations), tuple(discoveries))

    async def search(self, query: str, limit: int) -> Batch:
        directory = await self._call(self.functions.contacts.SearchRequest(query, limit))
        matches = await self._call(self.functions.messages.SearchGlobalRequest(
            q=query, filter=self.types.InputMessagesFilterEmpty(), min_date=None, max_date=None,
            offset_rate=0, offset_peer=self.types.InputPeerEmpty(), offset_id=0, limit=limit,
            broadcasts_only=True,
        ))
        found = self._batch(matches, self._public_channels(matches))
        names = dict.fromkeys(chat.username.lower() for chat in self._public_channels(directory).values())
        names.update(dict.fromkeys(found.discoveries))
        return Batch("public", found.observations, tuple(names))

    async def read(self, source: str, limit: int) -> Batch:
        if username(source) != source:
            raise ValueError("Ожидался нормализованный публичный username.")
        resolved = await self._call(self.functions.contacts.ResolveUsernameRequest(source))
        chat = self._public_channels(resolved).get(getattr(getattr(resolved, "peer", None), "channel_id", None))
        if chat is None or chat.username.lower() != source or chat.min or chat.access_hash is None:
            return Batch()
        peer = self.types.InputPeerChannel(chat.id, chat.access_hash)
        result = await self._call(self.functions.messages.GetHistoryRequest(
            peer, offset_id=0, offset_date=None, add_offset=0, limit=limit, max_id=0, min_id=0, hash=0,
        ))
        if result is None:
            return Batch()
        channels = self._public_channels(result)
        channels.setdefault(chat.id, chat)
        batch = self._batch(result, channels, source)
        full = await self._call(self.functions.channels.GetFullChannelRequest(
            self.types.InputChannel(chat.id, chat.access_hash),
        ))
        if full is None:
            return batch
        bio = Observation(source, 0, full.full_chat.about or "")
        return Batch(batch.status, (bio, *batch.observations), batch.discoveries)


def _session_row(path: Path):
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT dc_id, server_address, port, auth_key FROM sessions").fetchall()
    finally:
        conn.close()
    if len(rows) != 1 or not rows[0][1] or not rows[0][3]:
        raise ValueError("Нужна существующая авторизованная сессия Telethon.")
    return rows[0]


@asynccontextmanager
async def telegram_reader():
    try:
        from telethon import TelegramClient, errors, functions, types
        from telethon.crypto import AuthKey
        from telethon.sessions import MemorySession
    except ImportError as exc:
        raise ValueError("Для Telegram API установите Telethon==1.42.0.") from exc
    try:
        api_id = int(os.environ["TG_API_ID"])
        path = Path(os.environ["TG_SESSION_PATH"]).expanduser()
        if api_id <= 0 or not path.is_file():
            raise ValueError
        dc, address, port, key = _session_row(path)
    except (KeyError, ValueError, OSError, sqlite3.Error) as exc:
        raise ValueError("Укажите TG_API_ID и путь TG_SESSION_PATH к существующему .session.") from exc
    if not sys.stdin.isatty():
        raise ValueError("Запустите команду в терминале для скрытого ввода Telegram API hash.")
    try:
        with catch_warnings():
            simplefilter("error", GetPassWarning)
            api_hash = getpass("Telegram API hash: ").strip()
    except (EOFError, GetPassWarning) as exc:
        raise ValueError("Не удалось выполнить скрытый ввод Telegram API hash.") from exc
    if not api_hash:
        raise ValueError("Telegram API hash не введён.")
    session = MemorySession()
    session.set_dc(dc, address, port)
    session.auth_key = AuthKey(key)
    client = TelegramClient(session, api_id, api_hash, receive_updates=False, auto_reconnect=False,
                            request_retries=0, connection_retries=0, flood_sleep_threshold=0,
                            raise_last_call_error=True)
    try:
        await asyncio.wait_for(client.connect(), timeout=20)
        if not await asyncio.wait_for(client.is_user_authorized(), timeout=20):
            raise ValueError("Сессия не авторизована. Вход выполняется владельцем отдельно.")
        yield TelegramReader(client, functions, types, errors)
    except (errors.RPCError, OSError, TimeoutError, asyncio.TimeoutError) as exc:
        raise CollectionStopped("Telegram API недоступен; сбор остановлен без повтора.") from exc
    finally:
        await client.disconnect()
