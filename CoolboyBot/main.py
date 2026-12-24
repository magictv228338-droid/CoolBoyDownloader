import asyncio
import logging
import os
import secrets
import tempfile
import time
from pathlib import Path
from contextlib import suppress

from aiogram import Bot, Dispatcher, F, types
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.utils.keyboard import InlineKeyboardBuilder
from media import make, link, OPTIONS, Problem

dp = Dispatcher()
owner = int(os.getenv('OWNER_ID') or '0')
menus = {}
lock = asyncio.Lock()


def allowed(msg):
    return msg.chat.type == 'private' and owner > 0 and msg.chat.id == owner


@dp.message(F.chat.type == 'private')
async def message(m: types.Message):
    text = (m.text or m.caption or '').strip()
    if text == '/id':
        return await m.answer(f'Твой Telegram ID — {m.from_user.id}')
    if not allowed(m):
        if not owner and text == '/start':
            await m.answer('Настройка доступа. Отправь /id.')
        return
    url = link(text)
    if not url:
        return await m.answer('Пришли ссылку на один разрешённый ролик YouTube, Shorts или TikTok. Для своего ID отправь /id.')
    now = time.monotonic()
    for k in list(menus):
        if menus[k][1] <= now or len(menus) >= 20:
            del menus[k]
    key = secrets.token_hex(6)
    menus[key] = (url, now + 900)
    kb = InlineKeyboardBuilder()
    for q in OPTIONS:
        label = {'best': 'До 2160p', 'mp3': 'MP3 · 192 кбит/с'}.get(q, 'До ' + q + 'p')
        kb.button(text=label, callback_data=key + ':' + q)
    await m.answer('Выбери формат. До 49 МБ на файл. Для TikTok исключаю потоки с пометкой водяного знака.',
                   reply_markup=kb.adjust(2).as_markup())


@dp.callback_query()
async def choose(c: types.CallbackQuery):
    m = c.message
    if not isinstance(m, types.Message) or not allowed(m) or c.from_user.id != owner:
        return await c.answer('Нет доступа')
    key, _, quality = (c.data or '').partition(':')
    url, expiry = menus.get(key, (None, 0))
    if quality not in OPTIONS or expiry <= time.monotonic():
        return await c.answer('Отправь ссылку заново', show_alert=True)
    if lock.locked():
        return await c.answer('Дождись завершения текущей загрузки', show_alert=True)
    async with lock:
        with suppress(TelegramAPIError):
            await c.answer()
        last = 0

        async def report(status):
            nonlocal last
            if '·' in status and time.monotonic() - last < 3:
                return
            last = time.monotonic()
            with suppress(TelegramAPIError):
                await m.edit_text(status, reply_markup=m.reply_markup)

        try:
            await report('Проверяю ссылку…')
            with tempfile.TemporaryDirectory() as tmp:
                async with asyncio.timeout(900):
                    path = await make(url, quality, Path(tmp), report)
                await report('Отправляю в Telegram…')
                file = types.FSInputFile(path)
                try:
                    if quality == 'mp3':
                        await m.answer_audio(file, request_timeout=180)
                    else:
                        await m.answer_video(file, supports_streaming=True, request_timeout=180)
                except TelegramBadRequest:
                    await m.answer_document(types.FSInputFile(path), request_timeout=180)
            await report('Готово. Можно выбрать другой формат.')
        except Problem as e:
            await report(str(e))
        except TimeoutError:
            await report('Истекло время ожидания. Попробуй качество ниже.')
        except Exception as e:
            print('Ошибка обработки', type(e).__name__)
            await report('Ошибка обработки или отправки. Попробуй ещё раз.')


async def main():
    token = os.environ.get('BOT_TOKEN', '').strip()
    if not token:
        raise SystemExit('Заполни BOT_TOKEN в .env')
    logging.disable(logging.CRITICAL)
    async with Bot(token) as bot:
        me = await bot.get_me()
        if (me.username or '').lower() != 'coolboy22228822bot':
            raise SystemExit('Токен принадлежит другому боту.')
        await bot.delete_webhook(drop_pending_updates=False)
        print('Бот запущен' if owner > 0 else 'Доступен только /id')
        await dp.start_polling(bot, close_bot_session=False)


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except Exception as e:
        raise SystemExit(f'Ошибка запуска {type(e).__name__}. Проверь токен и сеть.') from None
