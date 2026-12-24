import asyncio
import functools
import http.server
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace
import subprocess
from yt_dlp import YoutubeDL
import main
import media


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class Tests(unittest.TestCase):
    def test_links(self):
        for url in ['https://youtu.be/Abc12345678?si=z','https://youtube.com/shorts/Abc12345678','https://www.youtube.com/watch?v=Abc12345678&list=X']:
            self.assertEqual(media.link(url), 'https://www.youtube.com/watch?v=Abc12345678')
        for url in ['https://vt.tiktok.com/ABC/','https://www.tiktok.com/@a/video/1234']:
            self.assertEqual(media.link('Смотри ' + url + '?foo=1'), url)

    def test_invalid(self):
        for s in ['https://youtube.com.evil/watch?v=Abc12345678','https://youtube.com@localhost/watch?v=Abc12345678','http://127.0.0.1','https://youtube.com/playlist?list=a']:
            self.assertIsNone(media.link(s))

    def test_access(self):
        with patch.object(main, 'owner', 123):
            for uid, kind, expected in [(123,'private',True),(12,'private',False),(123,'group',False)]:
                self.assertEqual(main.allowed(SimpleNamespace(chat=SimpleNamespace(type=kind,id=uid))),expected)

    def test_filter(self):
        with YoutubeDL() as y:
            select = y.build_format_selector(media.TIKTOK)
            items = [dict(format_id=str(i),vcodec='h264',acodec='aac',format_note=x) for i,x in enumerate([None,'Download video, watermarked'])]
            self.assertEqual([x['format_id'] for x in select({'formats':items,'incomplete_formats':False})], ['0'])

    def test_local_media(self):
        with tempfile.TemporaryDirectory() as root:
            subprocess.run(['ffmpeg','-loglevel','error','-f','lavfi','-i','color=size=480x800:duration=1','-f','lavfi','-i','anullsrc=d=1','-threads','1','-c:v','libx264','-c:a','aac',root+'/clip.mp4'],check=True)
            with http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Quiet,directory=root)) as srv:
                threading.Thread(target=srv.serve_forever,daemon=True).start()
                try:
                    for q, expected in [('360','360,600'),('mp3','mp3'),('original','480,800')]:
                        with tempfile.TemporaryDirectory() as work:
                            f = asyncio.run(media.make(f'http://127.0.0.1:{srv.server_port}/clip.mp4',q,Path(work),AsyncMock()))
                            audio = q == 'mp3'
                            info = subprocess.check_output(['ffprobe','-v','error','-select_streams','a' if audio else 'v','-show_entries','stream=codec_name' if audio else 'stream=width,height','-of','csv=p=0',f],text=True)
                            self.assertEqual(info.strip(),expected)
                            if q=="original": self.assertEqual(f.read_bytes(),(Path(root)/"clip.mp4").read_bytes())
                finally:
                    srv.shutdown()

class Menu(unittest.TestCase):
    def test_ui(self):
        for page in ('home','help','settings'):
            text,markup = main.panel(page)
            self.assertTrue(text)
            self.assertTrue(markup.inline_keyboard)
        self.assertIn('54%', main.progress('Загрузка потока · 54.2%'))
        self.assertEqual(main.picker('x','https://vt.tiktok.com/xyz/').inline_keyboard[0][0].style,'primary')
    def test_extra_links(self):
        for url in ('https://www.instagram.com/reel/Ab_c1/', 'https://www.tiktok.com/@a/photo/123'):
            self.assertEqual(media.link(url+'?a=123'),url)
