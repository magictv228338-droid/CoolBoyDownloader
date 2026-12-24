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

from media import make, link, OPTIONS, Problem

dp = Dispatcher()
owner = int(os.getenv('OWNER_ID') or '0')
menus = {}
lock = asyncio.Lock()


def allowed(msg):
    return msg.chat.type == 'private' and owner > 0 and msg.chat.id == owner


import re
from media import LIMIT
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer

ROOT = Path(__file__).resolve().parent
PREF = Path(os.getenv('PREF_FILE',str(Path.home() / '.coolboy-mode')))
labels = {'ask':'Спрашивать каждый раз','original':'Оригинал файлом','best':'До 2160p',
          '1080':'До 1080p','720':'До 720p','480':'До 480p','360':'До 360p',
          'mp3':'MP3 · 192 кбит/с','photos':'Фото TikTok'}
mode = os.getenv('DEFAULT_MODE','ask')
with suppress(OSError):
    mode = PREF.read_text().strip()
if mode not in labels or mode == 'photos':
    mode = 'ask'


def button(txt, data, style=None):
    return types.InlineKeyboardButton(text=txt,callback_data=data,style=style)


def keys(rows):
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def panel(page):
    back = [button('‹  Главное меню','ui:home','success')]
    if page == 'settings':
        rows = [[button(('✓  ' if q==mode else '')+name,'set:'+q,'primary' if q==mode else None)]
                for q,name in labels.items() if q!='photos']
        return '⚙️  Формат по умолчанию\n\nВыбери формат для автоматической загрузки или оставь ручной выбор.', keys(rows+[back])
    if page == 'help':
        return ('📎  Как скачать\n\nОткрой публикацию → Поделиться → Копировать ссылку. Отправь её в этот чат.\n\n'
                'Для слайдов TikTok выбери «Фото TikTok». Оригинал отправлю документом без перекодирования. '
                'Если сервис требует вход, загрузка может быть недоступна.\n\n'
                f'Лимит файла — {LIMIT//1000000} МБ. Используй материалы, которые разрешено сохранять.'), keys([back])
    return ('📥  CoolBoy Downloader\n\nПришли ссылку на TikTok, YouTube, Shorts или Reels.\n\n'
            'Режим · '+labels[mode]), keys([
        [button('⚡  '+('Включить автозагрузку' if mode=='ask' else 'Вернуть ручной выбор'),
                'set:original' if mode=='ask' else 'set:ask','primary')],
        [button('⚙️  Выбрать формат','ui:settings','primary')],
        [button('📎  Как скачать','ui:help')]])


async def show(m, page):
    caption, kb = panel(page)
    if (ROOT/'banner.png').exists():
        return await m.answer_photo(types.FSInputFile(ROOT/'banner.png'),caption=caption,reply_markup=kb)
    return await m.answer(caption,reply_markup=kb)


def picker(key,url):
    def pick(q,style=None):
        return button(labels[q],key+':'+q,style)
    rows = [[pick('original','primary')],[pick('1080'),pick('720')],[pick('480'),pick('360')],
            [pick('best'),pick('mp3','primary')]]
    if 'tiktok.com/' in url:
        rows.append([pick('photos')])
    return keys(rows+[[button('☰  Главное меню','open','success')]])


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
        return await show(m,{'/settings':'settings','/help':'help'}.get(text,'home'))
    now = time.monotonic()
    for k in list(menus):
        if menus[k][1]<=now or len(menus)>=20:
            del menus[k]
    key = secrets.token_hex(6)
    menus[key] = (url,now+900)
    q = 'photos' if '/photo/' in url else mode
    auto = q!='ask' and not lock.locked()
    sent = await m.answer('⏳  '+labels[q] if auto else '📥  Выбери формат загрузки',reply_markup=picker(key,url))
    if auto and not lock.locked():
        await deliver(sent,url,q)


@dp.callback_query()
async def choose(c: types.CallbackQuery):
    global mode
    m = c.message
    if not isinstance(m, types.Message) or not allowed(m) or c.from_user.id != owner:
        return await c.answer('Нет доступа')
    key, _, quality = (c.data or '').partition(':')
    if key=='open':
        await c.answer()
        return await show(m,'home')
    if key in ('set','ui'):
        note = None
        if key=='set':
            if quality not in labels or quality=='photos':
                return await c.answer('Неизвестный режим')
            mode = quality
            try:
                PREF.write_text(mode)
            except OSError:
                note = 'Настройка действует до перезапуска'
            quality = 'home'
        await c.answer(note)
        caption,kb = panel(quality)
        with suppress(TelegramBadRequest):
            if m.photo:
                await m.edit_caption(caption=caption,reply_markup=kb)
            else:
                await m.edit_text(caption,reply_markup=kb)
        return
    url, expiry = menus.get(key,(None,0))
    if quality not in OPTIONS or expiry<=time.monotonic():
        return await c.answer('Пришли ссылку заново',show_alert=True)
    if lock.locked():
        return await c.answer('Загрузка уже идёт',show_alert=True)
    await c.answer()
    if not lock.locked():
        await deliver(m,url,quality)


def progress(status):
    match = re.search(r'(\d+(?:\.\d+)?)%',status)
    if not match:
        return status
    value = min(100,int(float(match[1])))
    return '📥  Загрузка потока\n'+'▰'*(value//10)+'▱'*(10-value//10)+f'   {value}%'


async def deliver(m,url,quality):
    async with lock:
        last = 0

        async def report(status):
            nonlocal last
            if '%' in status and time.monotonic()-last < 3:
                return
            last = time.monotonic()
            with suppress(TelegramAPIError):
                await m.edit_text(progress(status),reply_markup=m.reply_markup)

        try:
            await report('🔎  Проверяю ссылку…')
            with tempfile.TemporaryDirectory() as tmp:
                async with asyncio.timeout(900):
                    path = await make(url,quality,Path(tmp),report)
                await report('📤  Отправляю в Telegram…')
                if quality=='photos':
                    for i in range(0,len(path),10):
                        group=path[i:i+10]
                        try:
                            if len(group)==1:
                                await m.answer_photo(types.FSInputFile(group[0]))
                            else:
                                await m.answer_media_group([types.InputMediaPhoto(media=types.FSInputFile(f)) for f in group])
                        except TelegramBadRequest:
                            for f in group:
                                await m.answer_document(types.FSInputFile(f))
                elif quality=='original':
                    await m.answer_document(types.FSInputFile(path),request_timeout=900)
                else:
                    file = types.FSInputFile(path)
                    try:
                        if quality=='mp3':
                            await m.answer_audio(file,request_timeout=900)
                        else:
                            await m.answer_video(file,supports_streaming=True,request_timeout=900)
                    except TelegramBadRequest:
                        await m.answer_document(types.FSInputFile(path),request_timeout=900)
            await report('✅  Готово · '+labels[quality])
        except Problem as e:
            await report(str(e))
        except TimeoutError:
            await report('Время ожидания истекло. Попробуй качество ниже.')
        except Exception as e:
            print('Ошибка обработки',type(e).__name__)
            await report('Не удалось завершить загрузку. Код ошибки — '+type(e).__name__)


async def main():
    token = os.environ.get('BOT_TOKEN', '').strip()
    if not token:
        raise SystemExit('Заполни BOT_TOKEN в .env')
    logging.disable(logging.CRITICAL)
    endpoint = os.getenv("LOCAL_API")
    session = AiohttpSession(api=TelegramAPIServer.from_base(endpoint.rstrip("/"))) if endpoint else None
    async with Bot(token, session=session) as bot:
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
