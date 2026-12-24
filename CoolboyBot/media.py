import asyncio
import os
import re
import signal
from urllib.parse import urlsplit, parse_qs

TIKTOK = 'b[format_note!*=?watermarked]/bv[format_note!*=?watermarked]'
LIMIT = 49_000_000
OPTIONS = ("360", "480", "720", "1080", "best", "mp3")


class Problem(Exception):
    pass


def link(text):
    for raw in re.findall(r'https?://[^\s<>]+', text or '', re.I):
        try:
            u = urlsplit(raw.rstrip('.,!?)»]'))
        except ValueError:
            continue
        host = u.netloc.lower()
        path = u.path.rstrip('/')
        if host in ('youtube.com', 'm.youtube.com', 'www.youtube.com', 'youtu.be'):
            if path == '/watch' and host != 'youtu.be':
                key = parse_qs(u.query).get('v', [''])[0]
            elif host == 'youtu.be' or path.startswith(('/shorts/', '/embed/')):
                key = path.split('/')[-1]
            else:
                continue
            if re.fullmatch(r'[\w-]{11}', key, re.ASCII):
                return 'https://www.youtube.com/watch?v=' + key
        if host in ('tiktok.com', 'www.tiktok.com', 'm.tiktok.com', 'vt.tiktok.com', 'vm.tiktok.com'):
            pattern = r'/[\w-]+' if host.startswith(('vt.', 'vm.')) else r'/(?:t/[\w-]+|@[\w.-]+/video/\d+|v/\d+\.html)'
            if re.fullmatch(pattern, path, re.ASCII):
                return 'https://' + host + path + ('/' if host.startswith(('vt.', 'vm.')) or path.startswith('/t/') else '')
    return None


async def run(args, folder, report):
    env = {k: os.environ[k] for k in ('PATH', 'HOME', 'LANG', 'TMPDIR') if k in os.environ}
    p = await asyncio.create_subprocess_exec(*args, cwd=folder, env=env,
        start_new_session=True, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    error = 'Не удалось получить ролик. Проверь ссылку и доступность видео.'
    try:
        async for line in p.stdout:
            s = line.decode(errors='replace').strip()
            if s.startswith('PROG:'):
                await report('Загрузка потока · ' + s[5:].strip())
            if 'Requested format is not available' in s:
                error = 'Нет подходящего потока. Для TikTok исключены варианты с пометкой watermark.'
            elif 'Sign in' in s or '403' in s:
                error = 'Площадка ограничила доступ. Попробуй с домашнего подключения.'
            elif 'larger than' in s or 'max-filesize' in s:
                error = 'Слишком большой исходник. Выбери качество ниже.'
            if sum(f.stat().st_size for f in folder.iterdir() if f.is_file()) > 450_000_000:
                raise Problem('Превышен лимит временных файлов.')
        if await p.wait():
            raise Problem(error if args[0] == 'yt-dlp' else 'FFmpeg не смог обработать файл. Проверь наличие аудио для MP3.')
    finally:
        if p.returncode is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await p.communicate()


async def make(url, quality, folder, report):
    if quality not in OPTIONS:
        raise Problem('Неизвестный формат.')
    audio = quality == 'mp3'
    size = 1080 if audio else 2160 if quality == 'best' else int(quality)
    if 'tiktok.com/' in url:
        fmt = 'ba/b[format_note!*=?watermarked]' if audio else TIKTOK
    else:
        fmt = 'ba/b' if audio else 'bv+ba/b/bv'
    await run(['yt-dlp', '--ignore-config', '--no-playlist', '--no-cache-dir',
               '--no-warnings', '--no-color', '--js-runtimes', 'node',
               '--match-filter', '!is_live & !is_upcoming & duration <=? 3600',
               '--max-filesize', '200M', '--socket-timeout', '15', '--retries', '2',
               '--fragment-retries', '2', '--abort-on-unavailable-fragments',
               '--newline', '--progress', '--progress-delta', '1',
               '--progress-template', 'download:PROG:%(progress._percent_str)s',
               '-S', f'res:{size},codec:h264', '-f', fmt, '--merge-output-format', 'mkv',
               '-o', 'source.%(ext)s', '--', url], folder, report)
    sources = [p for p in folder.glob('source.*') if p.suffix not in ('.part', '.ytdl')]
    if len(sources) != 1:
        raise Problem('Нет файла. Проверь длительность, размер и доступность ролика.')
    await report('Готовлю MP3…' if audio else 'Готовлю MP4…')
    out = folder / ('audio.mp3' if audio else 'video.mp4')
    args = ['ffmpeg', '-nostdin', '-loglevel', 'error', '-threads', '2', '-i', sources[0].name, '-map_metadata', '-1']
    if audio:
        args += ['-map', '0:a:0', '-vn', '-c:a', 'libmp3lame', '-b:a', '192k']
    else:
        scale = f"scale=w='if(gt(iw,ih),-2,min({size},trunc(iw/2)*2))':h='if(gt(iw,ih),min({size},trunc(ih/2)*2),-2)'"
        args += ['-map', '0:v:0', '-map', '0:a:0?', '-vf', scale, '-c:v', 'libx264',
                 '-threads', '2', '-preset', 'veryfast', '-crf', '22', '-pix_fmt', 'yuv420p',
                 '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart']
    await run(args + ['-fs', str(LIMIT + 1000000), out.name], folder, report)
    if out.stat().st_size > LIMIT:
        raise Problem('Результат больше 49 МБ. Выбери качество ниже или более короткий ролик.')
    return out
