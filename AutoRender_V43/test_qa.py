import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import autorender_v43 as scheduler

spec = importlib.util.spec_from_file_location('qa_fixture', scheduler.V42.with_name('autorender_qa.py'))
qa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qa)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class MovieQA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix='qa-fixtures-')
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        cls.fixtures = {}
        for name, seconds, color, sound in (
            ('good', 62, 'blue', 'sine=frequency=440:sample_rate=24000'),
            ('long', 91, 'blue', 'sine=frequency=440:sample_rate=24000'),
            ('silent', 62, 'blue', 'anullsrc=r=24000:cl=mono'),
            ('black', 62, 'black', 'sine=frequency=440:sample_rate=24000'),
        ):
            folder = cls.root / name
            folder.mkdir()
            wav = folder / 'narration.wav'
            movie = folder / 'preview.mp4'
            cls.fixtures[name] = (folder, movie)
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', sound,
                            '-t', str(seconds), '-c:a', 'pcm_s16le', str(wav)], check=True)
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            f'color=c={color}:s=1080x1920:r=2', '-i', str(wav),
                            '-t', str(seconds), '-c:v', 'libx264', '-preset', 'ultrafast',
                            '-threads', '2', '-c:a', 'aac', str(movie)], check=True)

    def evaluate(self, fixture='good', caption='可得 5% 回饋。', heading='可得 5% 回饋', card_error=None):
        folder, movie = self.fixtures[fixture]
        (folder / 'captions.ass').write_text(
            f'[Events]\nDialogue: 0,0:00:01.00,0:00:03.00,Main,,0,0,0,,{caption}\n', encoding='utf-8')
        (folder / 'captions.srt').write_text(
            f'1\n00:00:01,000 --> 00:00:03,000\n{caption}\n', encoding='utf-8')
        report = folder / 'qa_report.json'
        facts = dict.fromkeys(qa.FACT_FIELDS, '可得 5% 回饋')
        scenes = [dict(heading=heading, detail='請看官方條款')] * 6
        qa.check_movie(movie, folder, report, facts, scenes, card_error)
        scheduler.require_movie_qa(movie, scheduler.file_sha(movie))
        return json.loads(report.read_text(encoding='utf-8'))

    def test_good_movie(self):
        self.assertEqual(self.evaluate()['status'], 'pass')

    def test_bad_movies_are_rejected_and_reported(self):
        for fixture, caption, heading, card_error, name in (
            ('long', None, None, None, 'duration'),
            ('silent', None, None, None, 'audio'),
            ('black', None, None, None, 'frames'),
            ('good', '可得 5% 喔。', None, None, 'captions_ass'),
            ('good', '可得五點。', None, None, 'captions_srt'),
            ('good', '可得 99% 回饋。', None, None, 'numbers'),
            ('good', None, '可得 99% 回饋', None, 'numbers'),
            ('good', None, None, ValueError('場景 02 缺字'), 'cards'),
        ):
            with self.subTest(fixture=fixture, caption=caption, heading=heading, check=name):
                with self.assertRaises(qa.QAFailed) as failed:
                    self.evaluate(fixture, caption or '可得 5%。', heading or '可得 5%', card_error)
                report = json.loads(failed.exception.path.read_text(encoding='utf-8'))
                self.assertEqual(report['checks'][name]['status'], 'fail')
                _, movie = self.fixtures[fixture]
                with self.assertRaises(scheduler.V43Error):
                    scheduler.require_movie_qa(movie, scheduler.file_sha(movie))


class ReviewGate(unittest.TestCase):
    def test_weekly_does_not_handoff_failed_qa(self):
        import autorender_review
        with patch.object(scheduler, 'run_weekly', return_value={'stage': 'QA_FAILED'}), \
                patch.object(autorender_review, 'finish') as finish, \
                patch('sys.argv', ['autorender_v43.py', 'weekly']):
            self.assertEqual(scheduler.main(), 2)
        finish.assert_not_called()
