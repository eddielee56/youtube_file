"""Offline regression checks for retry handling and existing preview registration."""
import contextlib
import datetime as dt
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import os
import shlex
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.error

import autorender_v43 as scheduler
import autorender_review as review

spec = importlib.util.spec_from_file_location('renderer_test', scheduler.V42)
renderer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(renderer)


class ExternalCommands(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='provider test ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.v21 = renderer.module('v21_provider_test', renderer.RENDER_MOD)
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def helper(self, variable, code):
        script = self.root / 'fake helper.py'
        script.write_text(code, encoding='utf-8')
        os.environ[variable] = shlex.join([sys.executable, str(script)])

    def test_gemini_hook_preserves_prompt_and_skips_key(self):
        facts = dict(event_key='synthetic|fixture', slug='fixture', type='credit_card',
                     title='測試', program='測試', headline='核准標題',
                     benefit='核准回饋', eligibility='核准資格', deadline='核准期限',
                     caveat='核准限制', conclusion='核准結論', publication_approved=False)
        payload = {'candidates': [{'finishReason': 'STOP', 'content': {
            'parts': [{'text': json.dumps(renderer.FALLBACK)}]}}]}
        expected = self.root / 'prompt.txt'
        expected.write_text(renderer.prompt(facts, {}), encoding='utf-8')
        self.helper('AUTORENDER_GEMINI_CMD', f"""
from pathlib import Path
import sys
assert sys.argv[1] == {renderer.MODEL!r}
assert Path(sys.argv[2]).read_bytes() == Path({str(expected)!r}).read_bytes()
print({json.dumps(payload)!r})
""")
        self.assertIsNone(scheduler.secret('gemini'))
        with patch.object(renderer, 'approved', return_value=facts), patch.object(
                renderer, 'OUTPUT', self.root), patch.object(
                renderer, 'http_gemini', side_effect=AssertionError('HTTP called')):
            folder = renderer.draft('fixture.json')
        self.assertEqual(renderer.read(folder / 'bridge_fragments.json'), renderer.FALLBACK)

    def test_gemini_command_failure_reports_exit_without_stderr(self):
        self.helper('AUTORENDER_GEMINI_CMD',
                    "import sys; print('fixture stderr', file=sys.stderr); sys.exit(7)")
        with self.assertRaisesRegex(renderer.ProviderCommandError, '^AUTORENDER_GEMINI_CMD exited with code 7$'):
            renderer.command_gemini(os.environ['AUTORENDER_GEMINI_CMD'], renderer.MODEL, '測試')

    def test_tts_hook_writes_wav_and_captions_without_sdk(self):
        self.helper('AUTORENDER_TTS_CMD', """
from pathlib import Path
import sys, wave
from xml.etree import ElementTree
voice = ElementTree.parse(sys.argv[1]).getroot()[0]
assert voice.attrib['name'] == 'zh-TW-HsiaoChenNeural'
assert voice.text == '開始 & 測試。'
with wave.open(sys.argv[2], 'wb') as out:
    out.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
    out.writeframes(bytes(96000))
""")
        self.assertIsNone(scheduler.secret('azure'))
        with patch.object(self.v21, 'azure_voice', side_effect=AssertionError('SDK called')):
            timings = self.v21.voice(
                {'source_url': 'https://example.org'},
                self.root, [{'heading': '測試', 'narration': '開始 & 測試。', 'text_start': 0}],
                '開始 & 測試。', demo_voice=True,
            )
        self.assertEqual(timings[0]['end'], 2)
        self.assertTrue((self.root / 'captions.ass').is_file())

    def test_tts_rejects_missing_output_even_with_an_existing_wav(self):
        (self.root / 'narration.wav').write_bytes(b'old preview')
        self.helper('AUTORENDER_TTS_CMD', 'pass')
        with self.assertRaisesRegex(self.v21.TTSCommandError, 'no WAV'):
            self.v21.command_voice(os.environ['AUTORENDER_TTS_CMD'], '測試', self.root)
        self.assertEqual((self.root / 'narration.wav').read_bytes(), b'old preview')

    def test_unset_commands_preserve_key_lookup_and_tts_backend(self):
        os.environ.update(AZURE_SPEECH_KEY='fixture-azure', GEMINI_API_KEY='fixture-gemini')
        self.assertEqual(scheduler.secret('azure'), 'fixture-azure')
        self.assertEqual(scheduler.secret('gemini'), 'fixture-gemini')
        with patch.object(self.v21, 'azure_voice', side_effect=RuntimeError('SDK path')) as sdk:
            with self.assertRaisesRegex(RuntimeError, 'SDK path'):
                self.v21.voice({}, self.root, [], '測試', demo_voice=True)
        sdk.assert_called_once_with('測試')


class ManualBridges(unittest.TestCase):
    def test_cli_override_takes_priority_and_loads_as_checked_draft(self):
        facts = dict(event_key='test|preview', slug='test', type='credit_card',
                     title='測試', program='測試', headline='核准標題',
                     benefit='核准回饋', eligibility='核准資格', deadline='核准期限',
                     caveat='核准限制', conclusion='核准結論', publication_approved=False)
        bridges = dict(renderer.FALLBACK, hook='這就來了解哦！')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            override = root / 'override.json'
            renderer.save(override, bridges)
            with patch.object(renderer, 'OUTPUT', root), patch.object(
                    renderer, 'approved', return_value=facts), patch.object(
                    renderer, 'gemini', side_effect=AssertionError('Manual override called Gemini')), patch.object(
                    renderer, 'fallback_bridges', side_effect=AssertionError('Manual override used fallback')):
                with patch('sys.argv', ['autorender_v42.py', 'draft', '--input', 'approved.json',
                                        '--mode', 'gemini', '--bridges', str(override)]):
                    self.assertEqual(renderer.cli(), 0)
                saved_facts, scenes, folder = renderer.load_checked_draft('approved.json')
                storyboard = renderer.read(folder / 'six_scene_storyboard.json')
                self.assertEqual(saved_facts, facts)
                self.assertEqual(storyboard['scenes'], renderer.compose(facts, bridges))
                self.assertEqual(scenes, storyboard['scenes'])
                self.assertEqual(storyboard['generator'], 'MANUAL_REVIEWED_BRIDGES')
                self.assertIsNone(storyboard['model'])
                self.assertEqual(storyboard['substitutions'], [])
                self.assertEqual(renderer.read(folder / 'bridge_fragments.json'), bridges)
                self.assertEqual((folder / 'narration_draft.txt').read_text(encoding='utf-8-sig'),
                                 '\n'.join(scene['narration'] for scene in scenes))
                legacy = {field: line.replace('哦', '喔') for field, line in bridges.items()}
                del storyboard['bridge_style_version']
                storyboard['scenes'] = renderer.compose(facts, legacy)
                renderer.save(folder / 'six_scene_storyboard.json', storyboard)
                renderer.save(folder / 'bridge_fragments.json', legacy)
                self.assertEqual(renderer.load_checked_draft('approved.json')[1], storyboard['scenes'])


class CleanPreview(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / 'preview_v70'
        self.source.mkdir()
        self.preview = self.source / 'AutoRender_V21_DEMO_VOICE_NOT_FOR_PUBLISHING.mp4'
        self.preview.write_bytes(b'approved preview movie')
        self.audio = self.source / 'narration.wav'
        self.audio.write_bytes(b'approved voice')
        self.facts = {
            'event_key': 'test|clean', 'slug': 'test', 'type': 'credit_card',
            'title': '測試題材', 'hook': '測試開場', 'program': '試播',
            'headline': '核准標題', 'benefit': '核准回饋', 'eligibility': '核准資格',
            'deadline': '核准期限', 'caveat': '核准限制', 'conclusion': '核准結論',
            'source_url': 'https://example.test', 'checked_at': '2026-12-19',
            'valid_until': '2026-12-31',
        }
        self.scenes = renderer.compose(self.facts, renderer.FALLBACK)
        narration = '\n'.join(scene['narration'] for scene in self.scenes)
        (self.source / 'narration.txt').write_text(narration, encoding='utf-8-sig')
        (self.source / 'captions.ass').write_bytes(b'approved captions')
        (self.source / 'captions.srt').write_bytes(b'approved SRT')
        self.timings = [{'start': index, 'end': index + 1} for index in range(6)]
        renderer.save(self.source / 'timeline.json', {'scenes': self.timings})
        self.receipt_path = self.root / 'render_receipt.json'
        self.receipt = dict(event_key=self.facts['event_key'], snapshot_sha256=renderer.canonical_sha(self.facts),
                            preview_only=True, publication_approved=False, auto_upload=False,
                            narration_sha256=hashlib.sha256(narration.encode()).hexdigest(),
                            audio_sha256=renderer.file_sha256(self.audio), mp4_path=str(self.preview),
                            render_revision='v70', background_music=None)
        renderer.save(self.receipt_path, self.receipt)
        self.v21 = Mock()
        self.v21.outdir.return_value = self.root / 'preview'
        self.v21.voice.side_effect = AssertionError('Clean preview must never synthesize speech')
        self.v21.restyle_captions.side_effect = AssertionError('Clean preview must copy original captions')
        self.v21.make_video.side_effect = self.make_video

    def make_video(self, options, work, timings, *, demo, demo_voice, quality_check):
        self.assertTrue(callable(quality_check))
        self.assertFalse(demo)
        self.assertFalse(demo_voice)
        self.assertFalse(options['approved_for_publication'])
        self.assertEqual(timings, self.timings)
        self.assertEqual((work / 'narration.wav').read_bytes(), self.audio.read_bytes())
        self.assertEqual((work / 'captions.ass').read_bytes(), b'approved captions')
        mapped = self.v21.scenes(options)
        for index, (scene, original) in enumerate(zip(mapped, self.scenes, strict=True)):
            self.assertEqual(scene['narration'], original['narration'])
            self.assertEqual(scene['heading'], original['heading'])
            expected = '資訊以官方最新公告為準' if index == 5 else original['detail']
            self.assertEqual(scene['detail'], expected)
        movie = work / 'AutoRender_V2_READY_FOR_REVIEW.mp4'
        movie.write_bytes(b'clean review movie')
        return movie

    def render(self, revision=None):
        with patch.object(renderer, 'load_checked_draft', return_value=(self.facts, self.scenes, self.root)), patch.object(
                renderer, 'module', return_value=self.v21), patch.object(renderer, 'HERE', self.root):
            return renderer.render('offer.json', revision=revision, clean=True)

    def test_clean_preview_uses_approved_voice_and_records_output(self):
        for revision in (None, 'v71'):
            with self.subTest(revision=revision):
                renderer.save(self.receipt_path, self.receipt)
                with patch.object(renderer, 'require_preview_approval') as approval:
                    output = self.render(revision)
                approval.assert_called_once_with(self.facts['event_key'], renderer.file_sha256(self.preview))
                expected_dir = self.root / 'preview_v71' if revision else self.source
                self.assertEqual(output, expected_dir / 'AutoRender_V2_READY_FOR_REVIEW.mp4')
                updated = renderer.read(self.receipt_path)
                self.assertEqual(updated['mp4_path'], str(output))
                self.assertEqual(updated['mp4_sha256'], renderer.file_sha256(output))
                self.assertEqual(updated['render_revision'], revision or 'v70')
                self.assertTrue(updated['clean'])
                self.assertTrue(updated['preview_only'])
                self.assertTrue(updated['reused_voice'])
                self.assertEqual(updated['voice_source'], str(self.source))
                self.assertFalse(updated['publication_approved'])
                self.assertFalse(updated['auto_upload'])
                self.assertEqual(self.preview.read_bytes(), b'approved preview movie')

    def test_missing_or_changed_audio_hash_stops_before_rendering(self):
        for digest in (None, '0' * 64):
            with self.subTest(digest=digest):
                renderer.save(self.receipt_path, dict(self.receipt, audio_sha256=digest))
                before = self.receipt_path.read_bytes()
                with self.assertRaisesRegex(renderer.StopV42, 'SHA-256 mismatch'):
                    self.render()
                self.assertEqual(self.receipt_path.read_bytes(), before)
        self.v21.make_video.assert_not_called()

    def test_approval_must_match_preview_digest(self):
        digest = renderer.file_sha256(self.preview)
        record = {'status': 'approved', 'video': {'version': 'sha256:' + digest}}
        with patch.object(review, 'read_review', return_value=record):
            renderer.require_preview_approval(self.facts['event_key'], digest)
            with self.assertRaisesRegex(renderer.StopV42, 'exact internal preview'):
                renderer.require_preview_approval(self.facts['event_key'], '0' * 64)
            record['status'] = 'pending'
            with self.assertRaisesRegex(renderer.StopV42, 'exact internal preview'):
                renderer.require_preview_approval(self.facts['event_key'], digest)


class GeminiRetries(unittest.TestCase):
    def response(self):
        payload = {'candidates': [{'content': {'parts': [
            {'text': json.dumps(renderer.FALLBACK, ensure_ascii=False)}
        ]}, 'finishReason': 'STOP'}]}
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = json.dumps(payload).encode()
        return response

    def request(self):
        return renderer.gemini({'type': 'hotel_to_airline', 'title': 'Test'},
                               renderer.MODEL, 'fake-test-key')

    @patch.object(renderer.time, 'sleep')
    @patch.object(renderer.urllib.request, 'urlopen')
    def test_503_then_success(self, urlopen, sleep):
        urlopen.side_effect = [urllib.error.HTTPError('https://example.test', 503, '', {}, None),
                               self.response()]
        self.assertEqual(self.request(), renderer.FALLBACK)
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once()

    @patch.object(renderer.time, 'sleep')
    @patch.object(renderer.urllib.request, 'urlopen')
    def test_retries_are_bounded(self, urlopen, sleep):
        urlopen.side_effect = [urllib.error.HTTPError('https://example.test', 503, '', {}, None)
                               for _ in range(4)]
        with self.assertRaisesRegex(renderer.StopV42, 'after 4 attempts'):
            self.request()
        self.assertEqual(urlopen.call_count, 4)
        self.assertEqual(sleep.call_count, 3)
        delays = [call.args[0] for call in sleep.call_args_list]
        self.assertTrue(2 <= delays[0] <= 3 < 4 <= delays[1] <= 5 < 8 <= delays[2] <= 9)

    @patch.object(renderer.time, 'sleep')
    @patch.object(renderer.urllib.request, 'urlopen')
    def test_permission_error_is_not_retried(self, urlopen, sleep):
        urlopen.side_effect = urllib.error.HTTPError('https://example.test', 403, '', {}, None)
        with self.assertRaisesRegex(renderer.StopV42, 'HTTP 403'):
            self.request()
        sleep.assert_not_called()
        self.assertEqual(urlopen.call_count, 1)

    @patch.object(renderer.time, 'sleep')
    @patch.object(renderer.urllib.request, 'urlopen')
    def test_network_timeout_then_success(self, urlopen, sleep):
        urlopen.side_effect = [TimeoutError(), self.response()]
        self.assertEqual(self.request(), renderer.FALLBACK)
        sleep.assert_called_once()


    def test_only_rejected_bridge_is_retried_and_substituted_in_draft(self):
        valid = dict(renderer.FALLBACK, eligibility_lead='現在確認參加條件。')
        first = dict(valid, benefit_lead='加碼40%')
        later = dict(first, eligibility_lead='絕對好康')
        facts = dict(event_key='test|preview', slug='test', type='transfer_bonus',
                     title='唯一標題 40%', program='測試', headline='測試',
                     benefit='測試', eligibility='測試', deadline='測試',
                     caveat='測試', conclusion='測試')
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(renderer, 'OUTPUT', Path(directory)), patch.object(
                    renderer, 'approved', return_value=facts), patch.object(
                    renderer, 'gemini', side_effect=[first, later, later, later]) as gemini:
                draft = renderer.draft('approved.json', key='test-only')
                self.assertEqual(gemini.call_count, 4)
                rejected = gemini.call_args_list[1].args[3]
                retry_prompt = renderer.prompt(facts, rejected)
                self.assertNotIn(facts['title'], retry_prompt)
                self.assertNotIn('40%', renderer.prompt(facts))
                self.assertIn('加碼40%', retry_prompt)
                self.assertIn('Potential factual claim in bridge: benefit_lead', retry_prompt)
                saved = renderer.read(draft / 'bridge_fragments.json')
                self.assertEqual(saved['eligibility_lead'], valid['eligibility_lead'])
                self.assertEqual(saved['benefit_lead'], renderer.FALLBACK['benefit_lead'])
                storyboard = renderer.read(draft / 'six_scene_storyboard.json')
                self.assertEqual(storyboard['substitutions'], ['benefit_lead'])
                self.assertEqual(storyboard['generator'], 'GEMINI_WITH_LOCAL_FALLBACK')
                self.assertFalse(storyboard['publication_approved'])

    def test_valid_retry_fills_missing_field_without_fallback(self):
        first = dict(renderer.FALLBACK)
        del first['hook']
        fixed = dict(renderer.FALLBACK, hook='先聊聊這個題材。')
        with patch.object(renderer, 'gemini', side_effect=[first, fixed]):
            self.assertEqual(renderer.generate_bridges({'type': 'transfer_bonus'}, renderer.MODEL, 'test'),
                             (fixed, []))


class ApprovalRecheck(unittest.TestCase):
    def setUp(self):
        self.validator = renderer.module('validator_recheck_test', renderer.REVIEW_MOD)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.path = self.directory / 'approved.json'
        today = dt.date(2026, 12, 4)
        fixed = patch.object(self.validator, 'TODAY', return_value=today)
        fixed.start()
        self.addCleanup(fixed.stop)
        self.item = dict(
            event_key='card|amex|graphite', type='credit_card', slug='amex_test',
            source_url='https://example.test/terms', checked_at='2026-11-29', valid_until='2026-12-04',
            source_verified=True, approved_for_preview=True, publication_approved=False,
            reviewer_confirmation='I_CHECKED_OFFICIAL_TERMS',
            evidence=[dict(field=field, official_url='https://example.test/terms', excerpt='TEST ONLY')
                      for field in ('bonus_or_value', 'dates', 'eligibility')],
            **{field: '測試內容' for field in self.validator.FIELD_TEXT},
        )
        self.validator.write(self.path, self.item)

    def test_scheduler_gate_reopens_only_after_recheck(self):
        with patch.object(scheduler, 'APPROVALS', self.directory), patch.object(
                scheduler, 'load_mod', return_value=self.validator):
            self.assertEqual(scheduler.approved_for_key(self.item['event_key']),
                             (None, 'NO_CURRENT_HUMAN_APPROVAL'))
            updated = self.validator.recheck(self.path, self.validator.CONFIRMATION)
            self.assertEqual(updated, dict(self.item, checked_at='2026-12-04'))
            self.assertEqual(self.validator.read(self.path), updated)
            self.assertEqual(scheduler.approved_for_key(self.item['event_key']), (self.path, None))

    def test_invalid_records_and_missing_confirmation_are_untouched(self):
        for update, confirmation in [
            ({'valid_until': '2026-12-03'}, self.validator.CONFIRMATION),
            ({'checked_at': '2026-12-05'}, self.validator.CONFIRMATION),
            ({'approved_for_preview': False}, self.validator.CONFIRMATION),
            ({'source_verified': False}, self.validator.CONFIRMATION),
            ({'publication_approved': True}, self.validator.CONFIRMATION),
            ({'reviewer_confirmation': None}, self.validator.CONFIRMATION),
            ({'evidence': []}, self.validator.CONFIRMATION),
            ({}, None),
        ]:
            with self.subTest(update=update, confirmation=confirmation):
                self.validator.write(self.path, dict(self.item, **update))
                before = self.path.read_bytes()
                with self.assertRaises(self.validator.Invalid):
                    self.validator.recheck(self.path, confirmation)
                self.assertEqual(self.path.read_bytes(), before)


class DigitalApproval(unittest.TestCase):
    def setUp(self):
        ApprovalRecheck.setUp(self)
        self.drafts = self.directory / 'drafts'
        self.drafts.mkdir()
        self.path = self.drafts / 'approved.json'
        self.item.update(type='loyalty_program', approved_for_preview=False, reviewer_confirmation=None,
                         checked_at='2026-11-29', valid_until='2099-01-01')
        self.validator.write(self.path, self.item)
        self.weekly = self.directory / 'weekly.json'
        self.previous = dict(status='EDITORIAL_REVIEW_ONLY', selected_event_key='previous',
                             generated_at='2026-11-20T00:00:00+08:00')
        scheduler.write_json(self.weekly, self.previous)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        real_loader = scheduler.load_mod
        self.stack.enter_context(patch.object(
            scheduler, 'load_mod', side_effect=lambda path, name:
            self.validator if path == scheduler.V39 else real_loader(path, name)))
        self.stack.enter_context(patch.object(self.validator, 'RECORDS', self.directory / 'approvals'))
        self.stack.enter_context(patch.object(scheduler, 'APPROVALS', self.drafts))
        self.stack.enter_context(patch.object(scheduler, 'WEEKLY', self.weekly))
        self.stack.enter_context(patch.object(scheduler, 'STATE', self.directory / 'state.sqlite3'))
        self.stack.enter_context(patch.object(scheduler, 'OUTPUT', self.directory / 'out'))
        self.stack.enter_context(patch.object(scheduler, 'utcnow',
            return_value=dt.datetime(2026, 12, 4, 10, tzinfo=dt.timezone.utc)))
        # Timestamp assertions are pinned to the simulated weekly run.
        self.stack.enter_context(patch.object(self.validator.dt, 'datetime', wraps=dt.datetime))
        self.validator.dt.datetime.now.return_value = scheduler.utcnow()

    def install_record(self):
        path = self.validator.approval_path(self.item['event_key'])
        scheduler.write_json(path, dict(event_key=self.item['event_key'],
            draft_sha256=self.validator.draft_sha256(self.item), approved_by='LEE',
            approved_at='2026-12-04T09:00:00+00:00', decision='approved', note='fixture'))

    def test_digital_approval_rechecks_and_switches_weekly(self):
        self.install_record()
        before = self.path.read_bytes()
        self.assertEqual(self.validator.validate_path(self.path)['checked_at'], '2026-12-04')
        self.assertEqual(scheduler.run_weekly(True)['stage'], 'READY_TO_RENDER')
        self.assertEqual(scheduler.read(self.weekly), self.previous)
        movie = self.directory / 'fixture.mp4'
        movie.write_bytes(b'preview fixture')
        mock_renderer = Mock(OUTPUT=self.directory, render=Mock(return_value=movie))
        loader = scheduler.load_mod.side_effect
        with patch.object(scheduler, 'load_mod', side_effect=lambda path, name:
                          mock_renderer if path == scheduler.V42 else loader(path, name)), patch.object(
                scheduler, 'secret', return_value='fixture'), patch.object(
                scheduler, 'validate_movie', return_value=(movie, scheduler.file_sha(movie))), patch.object(
                scheduler, 'preview_fields', return_value={}):
            self.assertEqual(scheduler.run_weekly()['stage'], 'PREVIEW_READY')
        mock_renderer.render.assert_called_once_with(self.path)
        self.assertEqual(scheduler.selected_event(), (self.item['event_key'], None))
        self.assertEqual(scheduler.read(self.weekly.with_name('weekly.json.bak')), self.previous)
        self.assertEqual(self.path.read_bytes(), before)

    def test_command_failure_is_reported_without_key_lookup(self):
        self.install_record()
        mock_renderer = Mock()
        mock_renderer.PreviewQAError = renderer.PreviewQAError
        mock_renderer.ProviderCommandError = renderer.ProviderCommandError
        mock_renderer.render.side_effect = renderer.ProviderCommandError(
            'AUTORENDER_TTS_CMD exited with code 7')
        loader = scheduler.load_mod.side_effect
        with patch.object(scheduler, 'load_mod', side_effect=lambda path, name:
                          mock_renderer if path == scheduler.V42 else loader(path, name)), patch.dict(
                os.environ, {'AUTORENDER_GEMINI_CMD': 'fake-gemini',
                             'AUTORENDER_TTS_CMD': 'fake-tts'}, clear=True):
            report = scheduler.run_weekly()
        mock_renderer.draft.assert_called_once_with(
            self.path, model=scheduler.MODEL, mode='gemini', key=None)
        self.assertEqual(report['stage'], 'RENDER_FAILED')
        self.assertEqual(report['reason'], 'AUTORENDER_TTS_CMD exited with code 7')
        self.assertEqual(scheduler.read(scheduler.OUTPUT / 'last_weekly_render.json'), report)

    def test_failed_qa_is_reported_and_does_not_register_video(self):
        self.install_record()
        path = self.directory / 'qa_report.json'
        mock_renderer = Mock(PreviewQAError=renderer.PreviewQAError)
        mock_renderer.render.side_effect = renderer.PreviewQAError(path, 'duration: too long')
        loader = scheduler.load_mod.side_effect
        with patch.object(scheduler, 'load_mod', side_effect=lambda path, name:
                          mock_renderer if path == scheduler.V42 else loader(path, name)), patch.object(
                scheduler, 'secret', return_value='fixture'), patch.object(scheduler, 'save_preview') as register:
            result = scheduler.run_weekly()
        self.assertEqual(result['stage'], 'QA_FAILED')
        self.assertEqual(result['reason'], 'duration: too long')
        self.assertEqual(result['qa_report'], str(path))
        register.assert_not_called()

    def test_missing_or_changed_draft_approval_waits(self):
        scheduler.write_json(self.weekly, dict(self.previous, selected_event_key=self.item['event_key'],
                                                generated_at=scheduler.iso_now()))
        with patch.object(scheduler, 'secret') as secret:
            self.assertEqual(scheduler.run_weekly()['reason'], 'NO_CURRENT_HUMAN_APPROVAL')
            self.install_record()
            self.validator.write(self.path, dict(self.item, headline='改一字'))
            self.assertEqual(scheduler.run_weekly()['reason'], 'APPROVAL_HASH_MISMATCH')
            secret.assert_not_called()


class PreviewRegistration(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.stack.enter_context(patch.object(scheduler, 'STATE', self.root / 'state.sqlite3'))
        self.stack.enter_context(patch.object(scheduler, 'OUTPUT', self.root / 'out'))
        self.stack.enter_context(patch.object(scheduler, 'require_movie_qa'))
        self.review_record = self.stack.enter_context(patch.object(review, 'read_review', return_value=None))
        self.key = 'test|hotel'
        self.approval = self.root / 'approved.json'
        facts = {'event_key': self.key, 'slug': 'test'}
        self.approval.write_text(json.dumps(facts))
        (self.root / 'source_fact_snapshot.json').write_text(json.dumps(facts))
        self.receipt = self.root / 'render_receipt.json'
        self.movie = self.root / 'preview.mp4'
        self.movie.write_bytes(b'test-movie' * 300)
        self.digest = scheduler.file_sha(self.movie)
        self.receipt.write_text(json.dumps({
            'event_key': self.key, 'preview_only': True,
            'publication_approved': False, 'auto_upload': False,
            'snapshot_sha256': renderer.canonical_sha(facts),
            'narration_sha256': hashlib.sha256(b'Test narration').hexdigest(),
            'mp4_path': str(self.movie), 'created_at': scheduler.iso_now(),
        }))
        self.stack.enter_context(patch.object(scheduler, 'load_mod', return_value=renderer))
        self.stack.enter_context(patch.object(renderer, 'load_checked_draft',
            return_value=(facts, [{'narration': 'Test narration'}], self.root)))
        self.stack.enter_context(patch.object(scheduler, 'approved_for_key',
            return_value=(self.approval, None)))
        self.stack.enter_context(patch.object(scheduler, 'selected_event', return_value=(self.key, None)))
        self.stack.enter_context(patch.object(scheduler, 'latest_digital_event', return_value=(None, None)))
        self.stack.enter_context(patch.object(scheduler, 'validate_movie',
            side_effect=lambda movie: (Path(movie), scheduler.file_sha(movie))))
        self.secret = self.stack.enter_context(patch.object(scheduler, 'secret',
            side_effect=AssertionError('Completed previews must not request API keys')))

    def test_old_database_and_failed_attempt_are_preserved(self):
        # Create the exact old schema before the upgraded scheduler opens it.
        with contextlib.closing(sqlite3.connect(scheduler.STATE, isolation_level=None)) as conn:
            conn.execute('CREATE TABLE runs (event_key TEXT PRIMARY KEY, status TEXT NOT NULL, '
                         'attempts INTEGER NOT NULL, last_error TEXT, rendered_at TEXT, updated_at TEXT NOT NULL)')
            conn.execute('INSERT INTO runs VALUES(?,?,?,?,?,?)',
                         (self.key, 'FAILED', 1, 'StopV42', None, scheduler.iso_now()))
        result = scheduler.adopt_preview(self.receipt)
        self.assertEqual(result['stage'], 'PREVIEW_READY')
        with contextlib.closing(scheduler.db_open()) as conn:
            self.assertEqual(scheduler.status_for(conn, self.key), ('SUCCEEDED', 1))
        result = scheduler.run_weekly()
        self.assertEqual(result['stage'], 'ALREADY_RENDERED')
        self.assertEqual(result['review_status'], 'pending')
        self.assertFalse(result['publication_approved'])
        self.assertFalse(result['youtube_upload'])
        self.secret.assert_not_called()

    def test_repeated_import_remains_pending_and_blocks_reset(self):
        scheduler.adopt_preview(self.receipt)
        scheduler.adopt_preview(self.receipt)
        scheduler.reset(self.key)
        result = scheduler.run_weekly(True)
        self.assertEqual(result['review_status'], 'pending')
        self.assertEqual(result['stage'], 'ALREADY_RENDERED')

    def test_changed_movie_is_detected(self):
        scheduler.adopt_preview(self.receipt)
        self.movie.write_bytes(b'changed')
        self.assertEqual(scheduler.run_weekly()['stage'], 'OUTPUT_INVALID')
        with contextlib.closing(scheduler.db_open()) as conn:
            self.assertEqual(scheduler.status_for(conn, self.key)[0], 'SUCCEEDED')

    def test_wrong_receipt_does_not_complete_event(self):
        receipt = scheduler.read(self.receipt)
        receipt['narration_sha256'] = 'incorrect'
        self.receipt.write_text(json.dumps(receipt))
        with self.assertRaisesRegex(scheduler.V43Error, 'narration mismatch'):
            scheduler.adopt_preview(self.receipt)
        with contextlib.closing(scheduler.db_open()) as conn:
            self.assertIsNone(scheduler.status_for(conn, self.key))

    def test_running_event_cannot_be_imported(self):
        with contextlib.closing(scheduler.db_open()) as conn:
            self.assertTrue(scheduler.claim(conn, self.key)[0])
        with self.assertRaisesRegex(scheduler.V43Error, 'currently running'):
            scheduler.adopt_preview(self.receipt)
        with contextlib.closing(scheduler.db_open()) as conn:
            self.assertEqual(scheduler.status_for(conn, self.key), ('RUNNING', 1))

    def test_exhausted_attempts_report_accurate_dry_run(self):
        with contextlib.closing(scheduler.db_open()) as conn:
            for _ in range(3):
                self.assertTrue(scheduler.claim(conn, self.key)[0])
                scheduler.complete(conn, self.key, False, 'TestFailure')
        result = scheduler.run_weekly(True)
        self.assertEqual(result['stage'], 'SKIPPED')
        self.assertEqual(result['reason'], 'RETRIES_EXHAUSTED')

    def test_failure_returns_nonzero_cli_status(self):
        with patch.object(scheduler, 'run_weekly', return_value={'stage': 'RENDER_FAILED'}), \
             patch('sys.argv', ['autorender_v43.py', 'weekly']):
            self.assertEqual(scheduler.main(), 2)

    def test_normal_render_is_recorded_once(self):
        with patch.object(scheduler, 'secret', return_value='fake-test-key'), \
             patch.object(renderer, 'draft') as draft, \
             patch.object(renderer, 'render', return_value=self.movie) as render:
            result = scheduler.run_weekly()
            self.assertEqual(result['stage'], 'PREVIEW_READY')
            self.assertEqual(result['review_status'], 'pending')
            self.assertEqual(scheduler.run_weekly()['stage'], 'ALREADY_RENDERED')
            draft.assert_called_once()
            render.assert_called_once()

    def test_report_failure_preserves_successful_render(self):
        with patch.object(scheduler, 'secret', return_value='fake-test-key'), \
             patch.object(renderer, 'draft'), \
             patch.object(renderer, 'render', return_value=self.movie) as render:
            with patch.object(scheduler, 'report', side_effect=OSError('Test disk failure')):
                with self.assertRaises(OSError):
                    scheduler.run_weekly()
            self.assertEqual(scheduler.run_weekly()['stage'], 'ALREADY_RENDERED')
            render.assert_called_once()

    def test_revised_rejected_preview_requires_a_new_review(self):
        scheduler.adopt_preview(self.receipt)
        self.review_record.return_value = {
            'status': 'returned', 'decision': {'at': None}, 'publication_approved': False,
            'video': {'version': 'sha256:' + self.digest}}
        self.movie.write_bytes(b'new-version' * 300)
        with self.assertRaises(scheduler.V43Error):
            scheduler.adopt_preview(self.receipt)
        result = scheduler.adopt_preview(self.receipt, replace=True)
        self.assertEqual(result['review_status'], 'pending')
        self.assertIsNone(result['reviewed_at'])


if __name__ == '__main__':
    unittest.main()
