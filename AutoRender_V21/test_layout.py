"""Subtitle revision regressions, without speech or network calls."""
from pathlib import Path
import shutil
import tempfile
import unittest
import wave
from PIL import Image, ImageDraw

import autorender_v21_preview as renderer


class SubtitleLayout(unittest.TestCase):
    def test_two_line_captions_use_the_reserved_band(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            renderer.ass_subs([{'start':1.2,'end':3.4,'text':'測試字幕長度超過十六個中文字就必須自動分成兩行'}],root)
            text=(root/'captions.ass').read_text(encoding='utf-8-sig')
            self.assertIn(renderer.caption_style(),text)
            self.assertIn('0,2,38,38,218,1',text)
            self.assertIn('\\N',text)
            self.assertIn('0:00:01.20,0:00:03.40',text)

    def test_restyle_preserves_all_dialogue_text_and_timestamps(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            renderer.ass_subs([{'start':0.25,'end':2.5,'text':'原有字幕內容保持一致'}],root)
            original=(root/'captions.ass').read_text(encoding='utf-8-sig')
            original=original.replace(',38,38,218,1',',38,38,140,1')
            (root/'old.ass').write_text(original,encoding='utf-8')
            renderer.restyle_captions(root/'old.ass',root/'new.ass')
            revised=(root/'new.ass').read_text(encoding='utf-8-sig')
            old_lines=[line for line in original.splitlines() if line.startswith('Dialogue:')]
            new_lines=[line for line in revised.splitlines() if line.startswith('Dialogue:')]
            self.assertEqual(old_lines,new_lines)
            self.assertIn(renderer.caption_style(),revised)

    def test_duplicate_or_missing_style_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'missing.ass').write_text('[Events]',encoding='utf-8')
            with self.assertRaises(ValueError):
                renderer.restyle_captions(root/'missing.ass',root/'new.ass')
            (root/'duplicate.ass').write_text(renderer.caption_style()+'\n'+renderer.caption_style(),encoding='utf-8')
            with self.assertRaises(ValueError):
                renderer.restyle_captions(root/'duplicate.ass',root/'new.ass')

    def test_reward_points_stays_on_one_line(self):
        text='合格住宿額外獲得50% Reward Points。'
        wrapped=renderer.wrap_caption(text)
        self.assertIn('Reward Points',wrapped)
        self.assertNotIn('Rewa\\Nrd',wrapped)
        self.assertNotIn('\\N。',wrapped)
        self.assertLessEqual(len(wrapped.split('\\N')),2)
        draw=ImageDraw.Draw(Image.new('RGB',(1,1)))
        for line in wrapped.split('\\N'):
            self.assertLessEqual(draw.textlength(line,font=renderer.font(26,True)),448)

    def test_new_voice_cues_preserve_words_and_original_offsets(self):
        text='這段中文用來檢查字幕分段仍會完整保留英文Reward Points並依時間顯示。'
        fragments=list(renderer.caption_fragments(text))
        self.assertEqual(''.join(fragment for _,fragment in fragments),text)
        self.assertTrue(any('Reward Points' in fragment for _,fragment in fragments))
        for offset,fragment in fragments:
            self.assertEqual(text[offset:offset+len(fragment)],fragment)

    def test_chase_tokens_survive_card_lines_and_timed_fragments(self):
        draw = ImageDraw.Draw(Image.new('RGB', (1, 1)))
        text = '最低轉1,000點，1,400 Virgin Points。12月30日23:59前轉點可加碼40%。'
        tokens = ('1,000', '1,400', 'Virgin', 'Points。', '12月30日', '23:59', '40%。')
        lines = renderer.lines_fit(draw, text, renderer.font(26), 160, 16)
        self.assertEqual(''.join(lines).replace(' ', ''), text.replace(' ', ''))
        fragments = [
            (sentence_offset + offset, fragment)
            for sentence_offset, sentence in renderer.caption_sentences(text)
            for offset, fragment in renderer.caption_fragments(sentence, limit=8)
        ]
        self.assertEqual(''.join(fragment for _, fragment in fragments), text)
        for offset, fragment in fragments:
            self.assertEqual(text[offset:offset + len(fragment)], fragment)
        for token in tokens:
            self.assertTrue(any(token in line for line in lines), token)
            self.assertTrue(any(token in fragment for _, fragment in fragments), token)

    def test_footer_fits_without_truncating_the_title(self):
        draw = ImageDraw.Draw(Image.new('RGB', (540, 960)))
        title = 'Chase → Virgin Atlantic｜轉點加碼40%'
        font, lines, step = renderer.footer_layout(draw, title)
        self.assertEqual(' '.join(lines), title)
        for row, line in enumerate(lines):
            renderer.draw_checked(draw, (34, 885 + row * step), line, font, renderer.WHITE,
                                  (30, 880, 510, 925), '頁尾')

    def test_existing_broken_word_is_repaired_without_retiming(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            renderer.ass_subs([{'start':1.2,'end':3.4,'text':'合格住宿額外獲得50% Reward Points。'}],root)
            text=(root/'captions.ass').read_text(encoding='utf-8-sig')
            prefix=next(line for line in text.splitlines() if line.startswith('Dialogue:')).split(',',9)[:9]
            old=','.join(prefix)+',合格住宿額外獲得50% Rewa\\Nrd Points。'
            lines=[old if line.startswith('Dialogue:') else line for line in text.splitlines()]
            (root/'old.ass').write_text('\n'.join(lines),encoding='utf-8')
            renderer.restyle_captions(root/'old.ass',root/'new.ass')
            revised=(root/'new.ass').read_text(encoding='utf-8-sig')
            dialogue=next(line for line in revised.splitlines() if line.startswith('Dialogue:'))
            self.assertEqual(dialogue.split(',',9)[:9],prefix)
            self.assertIn('Reward Points',dialogue)

    def test_scene_three_and_five_details_fit_above_preview_notice(self):
        draw=ImageDraw.Draw(Image.new('RGB',(540,960)))
        for heading,detail in (
            ('參加條件','入住前設定 Asia Miles 自動轉換；需合格訂房，至少住一晚。'),
            ('注意事項','每位會員最多三次；第三方訂房平台不適用。'),
        ):
            with self.subTest(heading=heading):
                layout=renderer.card_text_layout(draw,heading,detail)
                self.assertEqual(''.join(layout[3]),detail)
                self.assertLessEqual(layout[6]+len(layout[3])*layout[5],614)
                self.assertLessEqual(len(layout[2]), 2)
                self.assertGreaterEqual(layout[0].size, 56)

    def test_all_lines_are_opaque_and_legacy_fades_are_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            renderer.ass_subs([{'start':1,'end':4,'text':'合格住宿額外獲得50% Reward Points。'}],root)
            text=(root/'captions.ass').read_text(encoding='utf-8-sig')
            text=text.replace(renderer.CAPTION_OVERRIDE,r'{\alpha&H80&\fad(0,1000)}')
            (root/'faded.ass').write_text(text,encoding='utf-8')
            renderer.restyle_captions(root/'faded.ass',root/'fixed.ass')
            fixed=(root/'fixed.ass').read_text(encoding='utf-8-sig')
            dialogue=next(line for line in fixed.splitlines() if line.startswith('Dialogue:'))
            self.assertIn(renderer.CAPTION_OVERRIDE,dialogue)
            self.assertNotIn(r'\fad',dialogue)
            self.assertNotIn('&H80&',dialogue)
            self.assertIn('\\NReward Points',dialogue)
            self.assertGreaterEqual(renderer.H-renderer.CAPTION_BOTTOM,200)


class SceneMotion(unittest.TestCase):
    offer = dict(type='credit_card', title='Chase → Virgin Atlantic', checked_at='2026-12-21',
                 hook='Scene opening', program='General information', headline='Second scene',
                 benefit='Details', eligibility='Eligibility', deadline='Deadline',
                 caveat='Conditions', conclusion='Conclusion')

    def test_loyalty_program_card_renders_with_airline_status_label(self):
        self.assertEqual(renderer.VALID_TYPES['loyalty_program'], '航空會籍')
        offer = dict(self.offer, type='loyalty_program')
        scene = renderer.scenes(offer)[0]
        with tempfile.TemporaryDirectory() as directory:
            path = renderer.card(offer, scene, 0, Path(directory), demo=True)
            with Image.open(path) as card:
                self.assertEqual(card.size, (renderer.W, renderer.H))

    def test_bold_palette_and_white_detail_are_deterministic(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scene = renderer.scenes(self.offer)[0]
            colors = []
            for index, (background, accent) in enumerate(renderer.SCENE_PALETTES):
                path = renderer.card(self.offer, scene, index, root, demo=True)
                original = path.read_bytes()
                with Image.open(path) as card:
                    self.assertEqual(card.getpixel((15, 450)), background)
                    self.assertEqual(card.getpixel((50, 809)), accent)
                    self.assertEqual(card.getpixel((450, 30)), accent)
                    detail_y = renderer.card_text_layout(ImageDraw.Draw(card), scene['heading'], scene['detail'])[6]
                    self.assertEqual(card.getpixel((495, detail_y + 20)), renderer.WHITE)
                    self.assertEqual(card.getpixel((250, 675)), (14,28,47))
                    colors.append(background)
                self.assertEqual(renderer.card(self.offer, scene, index, root, demo=True).read_bytes(), original)
            self.assertEqual(len(set(colors)), 6)

    def test_heading_fits_two_large_lines_or_fails(self):
        draw = ImageDraw.Draw(Image.new('RGB',(540,960)))
        heading = '2027年1月4日前預訂；1月10日前入住。'
        title_font, _, lines, *_ = renderer.card_text_layout(draw, heading, '依活動官網條款')
        self.assertEqual(''.join(lines), heading)
        self.assertEqual(len(lines), 2)
        self.assertGreaterEqual(title_font.size, 56)
        with self.assertRaisesRegex(ValueError, '標題最多兩行'):
            renderer.card_text_layout(draw, '過長的標題' * 20, '短內文')

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_motion_preserves_dimensions_timing_and_detects_missing_ink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            timings = [dict(start=index, end=index+1) for index in range(6)]
            with wave.open(str(root / 'narration.wav'), 'wb') as voice:
                voice.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
                voice.writeframes(bytes(6 * 24000 * 2))
            renderer.ass_subs([dict(start=0.1, end=0.9, text='Stationary subtitle')], root)
            for demo in (True, False):
                with self.subTest(demo=demo):
                    movie = renderer.make_video(self.offer, root, timings, demo, demo_voice=demo)
                    segment = root / 'clip_01.mp4'
                    self.assertAlmostEqual(renderer.duration(movie), 6.0, places=2)
                    images = sorted(root.glob('scene_*.png'))
                    first = renderer.read_frame(['-i', str(segment)])
                    last = renderer.read_frame(['-ss', '0.95', '-i', str(segment)])
                    self.assertEqual(len(first), renderer.W * renderer.H)
                    self.assertEqual(len(last), len(first))
                    self.assertNotEqual(first, last)
                    # Compare the actual burned-in glyphs late and early in the same scene.
                    def subtitle_positions(second):
                        pixels = renderer.read_frame(['-ss', second, '-i', str(movie)])
                        start = renderer.CAPTION_TOP * renderer.W
                        stop = renderer.CAPTION_BOTTOM * renderer.W
                        return {i for i, pixel in enumerate(pixels[start:stop]) if pixel >= 180}

                    early, late = subtitle_positions('0.2'), subtitle_positions('0.8')
                    self.assertGreater(len(early & late), 20)
                    self.assertGreater(len(early & late) / len(early | late), 0.97)
                    damaged = root / 'missing-ink.mp4'
                    scene = renderer.scenes(self.offer)[0]
                    with Image.open(images[0]) as original:
                        detail_y = renderer.card_text_layout(ImageDraw.Draw(original), scene['heading'], scene['detail'])[6]
                    for box in ('x=42:y=220:w=455:h=100:color=0x121216',
                                f'x=54:y={detail_y-5}:w=360:h=38:color=white'):
                        renderer.cmd(['ffmpeg', '-v', 'error', '-y', '-i', str(segment),
                                      '-vf', f'drawbox={box}:t=fill',
                                      '-c:v', 'libx264', str(damaged)])
                        with self.assertRaisesRegex(ValueError, '場景 01.*缺字'):
                            renderer.verify_rendered_cards(damaged, images[:1], [renderer.FPS])


if __name__=='__main__':
    unittest.main()
