"""Интерактивный вход в Telegram и создание файла сессии."""

import asyncio
import re
from getpass import getpass
from pathlib import Path


def checked_api_hash(raw: str) -> str:
    value = raw.strip()
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("api_hash должен быть строкой из 32 шестнадцатеричных символов; проверьте копирование.")
    return value


def session_file(raw: str, checkout: Path) -> Path:
    path = Path(raw.strip()).expanduser()
    if not path.is_absolute():
        raise ValueError("Нужен абсолютный путь к файлу сессии.")
    if not str(path).endswith(".session"):
        path = Path(f"{path}.session")
    try:
        path.resolve().relative_to(checkout.resolve())
    except ValueError:
        return path
    raise ValueError("Файл сессии должен лежать вне checkout проекта.")


async def main():
    try:
        from telethon import TelegramClient, errors
    except ImportError as exc:
        raise SystemExit("Сначала установите Telethon==1.42.0.") from exc

    checkout = Path(__file__).resolve().parents[1]
    api_id = int(input("Telegram API ID: ").strip())
    api_hash = checked_api_hash(getpass("Telegram API hash: "))
    target = session_file(input("Файл сессии (абсолютный путь вне проекта): "), checkout)
    if not target.parent.is_dir():
        raise ValueError("Папка для файла сессии должна уже существовать.")

    client = TelegramClient(
        str(target), api_id, api_hash,
        receive_updates=False, auto_reconnect=False,
        request_retries=1, connection_retries=0, flood_sleep_threshold=0,
        raise_last_call_error=True,
    )
    await client.connect()
    try:
        if not await client.is_user_authorized():
            phone = input("Номер телефона в международном формате: ").strip()
            sent = await client.send_code_request(phone)
            code = getpass("Код из Telegram: ").strip()
            try:
                await client.sign_in(phone, code, phone_code_hash=sent.phone_code_hash)
            except errors.SessionPasswordNeededError:
                await client.sign_in(password=getpass("Пароль 2FA: "))
        if not await client.is_user_authorized():
            raise RuntimeError("Telegram не подтвердил авторизацию.")
        print(f"Сессия сохранена: {target}")
    finally:
        await client.disconnect()
        close = getattr(client.session, "close", None)
        if close:
            close()


if __name__ == "__main__":
    asyncio.run(main())
