"""Exercise the upload command with real Git pins and a local fake helper."""
import contextlib
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import autorender_review as review
import autorender_upload as upload
import autorender_v43 as scheduler


class UploadFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='upload test ')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(review, 'repository', return_value=self.root))
        self.stack.enter_context(patch.object(scheduler, 'STATE', self.root / 'state' / 'v43.sqlite3'))
        self.stack.enter_context(patch.object(scheduler, 'OUTPUT', self.root / 'output'))
        self.stack.enter_context(patch.dict(os.environ, {}, clear=False))
        os.environ.pop('AUTORENDER_UPLOAD_CMD', None)
        os.environ.pop('AUTORENDER_YOUTUBE_API_AUDITED', None)
        self.git('init', '-q')
        self.movie = self.root / 'previews' / 'approved.mp4'
        self.movie.parent.mkdir()
        self.movie.write_bytes(b'exact approved movie')
        self.git('add', 'previews/approved.mp4')
        self.git('commit', '-qm', 'fixture')
        self.key = 'fixture|credit-card'
        self.digest = scheduler.file_sha(self.movie)
        self.offer = dict.fromkeys(review.FACTS, '')
        self.offer.update(event_key=self.key, title='測試方案', program='測試方案',
                          headline='測試回饋', benefit='享 5% 回饋', eligibility='合資格消費',
                          source_url='https://example.org/official', checked_at='2026-12-30',
                          valid_until='2027-01-30', evidence=[])
        self.stub = self.root / 'fake uploader.py'
        self.calls = self.root / 'calls'
        self.record = self.prepare(clean=True)

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), '-c', 'user.name=Fixture',
                                        '-c', 'user.email=fixture@example.org', *args], text=True).strip()

    def prepare(self, *, clean):
        pin = self.git('rev-parse', 'HEAD')
        ffprobe = subprocess.CompletedProcess([], 0, stdout=json.dumps({
            'format': {'duration': 63}, 'streams': [{'width': 1080, 'height': 1920}]}).encode())
        with patch.object(scheduler, 'validate_movie', return_value=(self.movie, self.digest)), \
                patch.object(scheduler, 'require_movie_qa',
                             return_value={'clean': clean, 'event_key': self.key}), \
                patch.object(review.subprocess, 'run', return_value=ffprobe):
            # check_output also uses subprocess.run, so return the pinned bytes only to Git show.
            with patch.object(review.subprocess, 'check_output', return_value=self.movie.read_bytes()):
                return review.build_record(self.offer, self.movie, 'previews/approved.mp4', pin)

    def approve(self, *, who='LEE', **metadata):
        record = self.record
        if metadata:
            record['upload_pack'].update(metadata)
        record['publication_approved'] = True
        record['status'] = 'approved'
        record['decision'] = dict(result='approved', by=who, at='2026-12-30T17:00:00+08:00', note='')
        record['checks'] = {key: dict(status='pass', note='') for key in review.CHECKS}
        return review.import_muse_review(record, record['video']['version'])

    def install_helper(self, response="print('{\"video_id\":\"FAKE1234567\"}')"):
        self.stub.write_text(f"""
import hashlib, json, sys
from pathlib import Path
pack = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
assert pack['mp4_sha256'] == hashlib.sha256(Path(pack['video_path']).read_bytes()).hexdigest()
with Path({str(self.calls)!r}).open('a', encoding='utf-8') as stream:
    stream.write(json.dumps(pack) + '\\n')
{response}
""", encoding='utf-8')
        os.environ['AUTORENDER_UPLOAD_CMD'] = shlex.join([sys.executable, str(self.stub)])

    def test_pending_and_preview_and_non_lee_never_upload(self):
        self.install_helper()
        preview = self.prepare(clean=False)
        self.assertNotIn('upload_pack', preview)
        review.prepare_review(preview)
        with self.assertRaisesRegex(scheduler.V43Error, 'prepared clean review'):
            self.approve()
        self.record = self.prepare(clean=True)
        review.prepare_review(self.record)
        self.assertEqual(upload.upload_approved(self.key)['stage'], 'UPLOAD_NOT_APPROVED')
        self.approve(who='Muse')
        self.assertEqual(upload.upload_approved(self.key)['stage'], 'UPLOAD_NOT_APPROVED')
        self.assertFalse(self.calls.exists())

    def test_approval_import_uses_edited_pack_and_concurrent_retry_is_deduplicated(self):
        review.prepare_review(self.record)
        self.install_helper()
        self.record['upload_pack']['pinned_comment'] = 'LEE 確認：https://example.org/official'
        self.record['publication_approved'] = True
        self.record['status'] = 'approved'
        self.record['decision'] = dict(result='approved', by='LEE', at='2026-12-30', note='')
        self.record['checks'] = {key: dict(status='pass', note='') for key in review.CHECKS}
        incoming = self.root / 'decision.json'
        scheduler.write_json(incoming, self.record)
        with patch('sys.argv', ['autorender_v43.py', 'import-muse-review', '--file', str(incoming),
                                '--expected-version', self.record['video']['version']]), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(scheduler.main(), 0)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(upload.upload_approved, [self.key, self.key]))
        self.assertEqual({item['stage'] for item in results}, {'ALREADY_UPLOADED'})
        calls = self.calls.read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(calls), 1)
        pack = json.loads(calls[0])
        self.assertEqual(pack['title'], '測試回饋｜5%')
        self.assertIn('https://example.org/official', pack['description'])
        self.assertIn(upload.CHANNEL_FOOTER, pack['description'])
        self.assertEqual(pack['pinned_comment'], 'LEE 確認：https://example.org/official')
        self.assertEqual(pack['privacy_status'], 'unlisted')
        self.assertEqual(pack['language'], 'zh-TW')
        self.assertEqual(pack['category_id'], '22')
        self.assertFalse(pack['made_for_kids'])
        self.assertTrue(pack['contains_synthetic_media'])
        receipt = scheduler.read(upload.upload_directory(self.key) / 'upload_receipt.json')
        self.assertEqual(receipt['mp4_sha256'], self.digest)
        self.assertEqual(receipt['event_key'], self.key)
        url = 'https://www.youtube.com/watch?v=FAKE1234567'
        self.assertEqual(review.read_review(self.key)['youtube_upload']['youtube_url'], url)
        self.assertEqual(scheduler.read(scheduler.OUTPUT / 'last_weekly_render.json')['youtube_url'], url)
        # A second approved digest for the same event must also never invoke the helper.
        path = review.review_path(self.key)
        revised = scheduler.read(path)
        revised['video']['version'] = 'sha256:' + 'a' * 64
        scheduler.write_json(path, revised)
        self.assertEqual(upload.upload_approved(self.key)['stage'], 'ALREADY_UPLOADED')
        self.assertEqual(len(self.calls.read_text(encoding='utf-8').splitlines()), 1)

    def test_unset_and_unaudited_public_are_safe(self):
        review.prepare_review(self.record)
        self.approve()
        self.assertEqual(upload.upload_approved(self.key)['stage'], 'UPLOAD_MANUAL')
        self.install_helper()
        self.approve(privacy_status='public', public_approved=True)
        self.assertEqual(upload.upload_approved(self.key)['stage'], 'UPLOAD_FAILED')
        self.assertFalse(self.calls.exists())
        os.environ['AUTORENDER_YOUTUBE_API_AUDITED'] = '1'
        self.assertEqual(upload.upload_approved(self.key)['privacy_status'], 'public')

    def test_confirmed_failure_can_retry_but_ambiguous_failure_cannot(self):
        review.prepare_review(self.record)
        self.approve()
        self.install_helper("print('{\"uploaded\":false}')\nsys.exit(7)")
        self.assertEqual(upload.upload_approved(self.key)['stage'], 'UPLOAD_FAILED')
        self.assertTrue(review.read_review(self.key)['publication_approved'])
        self.install_helper('sys.exit(7)')
        self.assertIn('reconcile', upload.upload_approved(self.key)['reason'])
        self.install_helper()
        self.assertIn('uncertain', upload.upload_approved(self.key)['reason'])
        self.assertEqual(len(self.calls.read_text(encoding='utf-8').splitlines()), 2)

    def test_comment_failure_with_existing_video_never_reuploads(self):
        review.prepare_review(self.record)
        self.approve()
        self.install_helper("print('{\"video_id\":\"FAKE1234567\"}')\nsys.exit(7)")
        result = upload.upload_approved(self.key)
        self.assertEqual(result['stage'], 'UPLOAD_FAILED')
        self.assertIn('did not finish', result['reason'])
        self.assertEqual(result['youtube_url'], 'https://www.youtube.com/watch?v=FAKE1234567')
        self.assertEqual(upload.upload_approved(self.key)['stage'], 'ALREADY_UPLOADED')
        self.assertEqual(len(self.calls.read_text(encoding='utf-8').splitlines()), 1)

    def test_approved_hash_must_match_git_blob(self):
        self.record['video']['version'] = 'sha256:' + 'a' * 64
        review.prepare_review(self.record)
        self.approve()
        self.install_helper()
        self.assertIn('SHA-256', upload.upload_approved(self.key)['reason'])
        self.assertFalse(self.calls.exists())
