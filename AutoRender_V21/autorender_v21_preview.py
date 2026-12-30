# -*- coding: utf-8 -*-
"""AutoRender V2: credit-card / transfer-bonus / award-flight vertical video generator.
Commands:
  py -3.12 autorender_v2.py prepare --input offer_demo.json
  py -3.12 autorender_v2.py demo --input offer_demo.json
  py -3.12 autorender_v2.py voice --input offer_verified.json
  py -3.12 autorender_v2.py render --input offer_verified.json
  py -3.12 autorender_v2.py all --input offer_verified.json
No unattended publishing and no implicit claim that offers are current.
"""
from __future__ import annotations
import argparse, datetime as dt, getpass, json, math, os, re, shutil, subprocess, sys, textwrap, wave
from pathlib import Path
from functools import lru_cache
import shlex, tempfile
from xml.sax.saxutils import escape
from PIL import Image, ImageChops, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
W,H,FPS = 540,960,30
WHITE = (255, 255, 255)
INK = (18, 18, 22)
SCENE_PALETTES = (
    ((18, 18, 22), (194, 255, 67)),
    ((230, 40, 40), (255, 229, 96)),
    ((20, 140, 160), (194, 255, 247)),
    ((120, 60, 200), (230, 204, 255)),
    ((20, 160, 90), (218, 255, 112)),
    ((240, 150, 30), (255, 241, 174)),
)
VALID_TYPES={'credit_card':'信用卡優惠','transfer_bonus':'點數轉點加成','award_flight':'機票哩程兌換','hotel_to_airline':'飯店點數與航空哩程','loyalty_program':'航空會籍'}
CAPTION_TOP,CAPTION_BOTTOM,CAPTION_MARGIN_V=658,752,218
CAPTION_OVERRIDE=r'{\alpha&H00&\1a&H00&\2a&H00&\3a&H00&\4a&H00&}'
CAPTION_TOKEN = re.compile(
    r'Reward[ \t]+Points|Asia[ \t]+Miles|(?:\d{2,4}年)?\d{1,2}月\d{1,2}日'
    r'|\d{1,2}[:：]\d{2}(?:[:：]\d{2})?'
    r'|[A-Za-z][A-Za-z0-9]*(?:[\x27’.-][A-Za-z0-9]+)*'
    r'|\d+(?:[,，]\d{3})*(?:[.．]\d+)?[%％]?'
    r'|[^\S\n]+|.', re.I)
LINE_END_PUNCTUATION = frozenset('，。！？；：、,.!?;:）)］]」』】〉》%％…')
LINE_START_PUNCTUATION = frozenset('（(［[「『【〈《')
SENTENCE_END = frozenset('，。！？!?、')


def text_units(text):
    """Keep indivisible text and attached punctuation at their original offsets."""
    start = 0
    end = 0
    for match in CAPTION_TOKEN.finditer(text):
        token = match.group()
        if end > start and not (
            token.isspace() or token in LINE_END_PUNCTUATION
            or text[start:end].rstrip()[-1:] in LINE_START_PUNCTUATION
            or re.fullmatch(r'[A-Za-z]', text[start:end].strip())
            or re.fullmatch(r'[A-Za-z]', token)
        ):
            yield start, text[start:end]
            start = match.start()
        end = match.end()
    if end > start:
        yield start, text[start:end]


def caption_sentences(text):
    start = 0
    for offset, unit in text_units(text):
        if unit.rstrip()[-1:] in SENTENCE_END:
            end = offset + len(unit)
            yield start, text[start:end]
            start = end
    if start < len(text):
        yield start, text[start:]


def load_input(p:Path):
    x=json.loads(p.read_text(encoding='utf-8-sig'))
    required=['type','title','hook','program','headline','benefit','eligibility','deadline','caveat','conclusion','source_url','checked_at','valid_until','source_verified','approved_for_publication']
    miss=[k for k in required if k not in x]
    if miss: raise ValueError('JSON 缺少欄位：'+', '.join(miss))
    if x['type'] not in VALID_TYPES: raise ValueError('type 僅能使用 ' + ' / '.join(VALID_TYPES))
    for k in required:
        if isinstance(x[k],str) and not x[k].strip(): raise ValueError('欄位不得空白：'+k)
    return x

def parse_date(s): return dt.date.fromisoformat(s)

def check_publishable(x):
    if not x['source_verified'] or not x['approved_for_publication']:
        raise ValueError('正式製作需 source_verified=true 且 approved_for_publication=true；示範資料請使用 demo 指令。')
    if not str(x['source_url']).startswith('https://'):
        raise ValueError('正式製作必須填入 https:// 官方活動或條款原始網址。')
    today=dt.date.today()
    if parse_date(x['valid_until'])<today:
        raise ValueError(f'優惠已到期（{x["valid_until"]}），禁止輸出正式影片。')
    check=parse_date(x['checked_at'])
    if check>today or (today-check).days>2:
        raise ValueError('來源核對日期超過 48 小時或在未來，請重新核對官方條款。')
    # Flags do not prove a claim. Review source yourself; this tool performs no live retrieval.

def scenes(x):
    return [
        {'tag':'01 / 吸引注意','heading':x['hook'],'detail':x['program'],'narration':x['hook']},
        {'tag':'02 / 核心優惠','heading':x['headline'],'detail':x['benefit'],'narration':f'這次的重點是：{x["headline"]}。{x["benefit"]}'},
        {'tag':'03 / 適用對象','heading':'誰可以參加？','detail':x['eligibility'],'narration':f'適用條件要注意：{x["eligibility"]}'},
        {'tag':'04 / 活動期限','heading':x['deadline'],'detail':'活動期限請以官方條款為準','narration':f'活動期限：{x["deadline"]}。'},
        {'tag':'05 / 特別留意','heading':'重要限制','detail':x['caveat'],'narration':f'還要注意：{x["caveat"]}'},
        {'tag':'06 / 最後整理','heading':x['conclusion'],'detail':'資訊以官方最新公告為準','narration':x['conclusion']},
    ]

def outdir(x, demo=False):
    slug=re.sub(r'[^a-zA-Z0-9_-]', '_',x.get('slug','credit_offer'))[:45]
    d=ROOT/'output'/('DEMO_'+slug if demo else slug)
    d.mkdir(parents=True, exist_ok=True)
    return d

def prepare(x,d):
    s=scenes(x); offset=0; script_parts=[]
    for item in s:
        item['text_start']=offset
        script_parts.append(item['narration'])
        offset += len(item['narration'])+1
    narration='\n'.join(script_parts)
    (d/'narration.txt').write_text(narration,encoding='utf-8-sig')
    (d/'storyboard.json').write_text(json.dumps({'schema_version':1,'type':x['type'],'source_url':x['source_url'],'checked_at':x['checked_at'],'scenes':s},ensure_ascii=False,indent=2),encoding='utf-8')
    return s,narration

@lru_cache(maxsize=2)
def font_source(bold):
    candidates = []
    if os.name == 'nt':
        windows = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
        candidates.append((windows / ('msjhbd.ttc' if bold else 'msjh.ttc'), 0))
    if shutil.which('fc-match'):
        style = 'Bold' if bold else 'Regular'
        for family in ('Microsoft JhengHei', 'Noto Sans TC', 'Noto Sans CJK TC'):
            result = subprocess.run(
                ['fc-match', '-f', '%{file}\n%{index}\n%{family}', f'{family}:style={style}'],
                capture_output=True, text=True, encoding='utf-8', check=False,
            )
            fields = result.stdout.splitlines()
            if len(fields) == 3 and family in fields[2].split(','):
                candidates.append((Path(fields[0]), int(fields[1])))
    filename = 'NotoSansCJK-Bold.ttc' if bold else 'NotoSansCJK-Regular.ttc'
    if os.name == 'nt':
        candidates.append((windows / filename, 3))
        candidates.append((windows / ('NotoSansTC-Bold.otf' if bold else 'NotoSansTC-Regular.otf'), 0))
    else:
        candidates.append((Path('/usr/share/fonts/opentype/noto') / filename, 3))
    for path, index in candidates:
        if path.is_file():
            try:
                return path, index, ImageFont.truetype(str(path), 26, index=index).getname()[0]
            except OSError:
                continue
    raise RuntimeError('找不到繁體中文字型，請安裝微軟正黑體或 Noto Sans TC/CJK。')


def font(size, bold=False):
    path, index, _ = font_source(bold)
    return ImageFont.truetype(str(path), size, index=index)


def caption_style():
    family = os.environ.get('AUTORENDER_ASS_FONT', '').strip() or font_source(True)[2]
    if any(char in family for char in ',\r\n'):
        raise ValueError('Invalid AUTORENDER_ASS_FONT')
    return f'Style: Main,{family},26,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,3,0,2,38,38,{CAPTION_MARGIN_V},1'


def lines_fit(draw, text, ft, maxw, maxlines=6, preserve_spaces=False):
    lines = []
    for paragraph in str(text).splitlines():
        current = ''
        for _, unit in text_units(paragraph):
            if draw.textlength((current + unit).rstrip(), font=ft) > maxw:
                if current.strip():
                    lines.append(current if preserve_spaces else current.rstrip())
                current = unit.lstrip()
                if draw.textlength(current.rstrip(), font=ft) > maxw:
                    raise ValueError('不可分割的文字超出可用寬度：' + unit)
            else:
                current += unit
        if current.strip():
            lines.append(current.rstrip())
    if len(lines) > maxlines:
        raise ValueError('文字超出可用行數：' + str(text)[:70])
    return lines


def draw_checked(draw, position, text, ft, fill, bounds, label, *, stroke=0):
    left, top, right, bottom = draw.textbbox(position, text, font=ft, stroke_width=stroke)
    if not (bounds[0] <= left <= right <= bounds[2] and bounds[1] <= top <= bottom <= bounds[3]):
        raise ValueError(f'{label}超出文字框：{text}')
    draw.text(position, text, font=ft, fill=fill, stroke_width=stroke, stroke_fill=INK)


def footer_layout(draw, title):
    for size in range(21, 9, -1):
        ft = font(size)
        if draw.textbbox((34, 885), title, font=ft)[2] <= 506:
            return ft, [title], 22
    for size in range(16, 9, -1):
        ft = font(size)
        try:
            return ft, lines_fit(draw, title, ft, 468, 2), size + 2
        except ValueError:
            pass
    raise ValueError('頁尾標題超出可讀範圍：' + title)


def card_text_layout(draw, heading, detail):
    heading_sizes = [(size, 442) for size in range(96, 55, -2)]
    heading_sizes.append((56, 635))  # Condense long headings without reducing glyph height.
    for heading_size, heading_width in heading_sizes:
        heading_font = font(heading_size, True)
        try:
            heading_lines = lines_fit(draw, heading, heading_font, heading_width, 2)
        except ValueError:
            continue
        heading_step = round(heading_size * 1.1)
        detail_y = 218 + len(heading_lines) * heading_step + 24
        for detail_size in (34, 32, 30):
            detail_font = font(detail_size)
            detail_step = round(detail_size * 1.25)
            max_lines = (626 - detail_y) // detail_step
            if max_lines < 1:
                continue
            paragraphs = re.sub(r'(?<=[，；。])(?=.)', '\n', detail)
            for candidate in (paragraphs, detail):
                try:
                    detail_lines = lines_fit(draw, candidate, detail_font, 412, max_lines)
                except ValueError:
                    continue
                return heading_font, detail_font, heading_lines, detail_lines, heading_step, detail_step, detail_y
    raise ValueError('大字版資訊卡文字超出可讀範圍：標題最多兩行、最小 56px；請調整分鏡文案')


def card(x,scene,index,d,demo=False):
    background, accent = SCENE_PALETTES[index % len(SCENE_PALETTES)]
    im = Image.new('RGB', (W, H), background)
    dr = ImageDraw.Draw(im)
    dr.ellipse((391,-111,618,116), fill=accent)
    type_font = font(24, True)
    type_label = VALID_TYPES[x['type']]
    pill_right = 69 + round(dr.textlength(type_label, font=type_font))
    dr.rounded_rectangle((34,40,pill_right,94), radius=27, fill=accent)
    dr.text((51,49), type_label, font=type_font, fill=INK)
    dr.text((34,137), scene['tag'], font=font(24), fill=WHITE, stroke_width=2, stroke_fill=INK)
    logos=x.get('brand_logos',[])
    if logos and len(logos)!=2:raise ValueError('合作品牌需要兩個官方標誌檔案')
    for logo_path,left,fill in zip(logos,(288,404),((10,18,34),(255,255,255))):
        dr.rounded_rectangle((left,110,left+100,202),radius=10,fill=fill)
        with Image.open(logo_path) as source:
            logo=source.convert('RGBA')
        logo.thumbnail((84,76),Image.Resampling.LANCZOS)
        im.paste(logo,(left+(100-logo.width)//2,110+(92-logo.height)//2),logo)
    ft,ft2,hl,dl,heading_step,detail_step,detail_y=card_text_layout(dr,scene['heading'],scene['detail'])
    heading_boxes = [dr.textbbox((0, 0), line, font=ft, stroke_width=3) for line in hl]
    heading_width = max(right - left for left, _, right, _ in heading_boxes)
    heading = Image.new('RGBA', (heading_width + 12, detail_y - 226))
    heading_draw = ImageDraw.Draw(heading)
    for row, line in enumerate(hl):
        left, top, _, _ = heading_boxes[row]
        draw_checked(heading_draw, (6 - left, row * heading_step + 3 - top), line, ft, WHITE if row == 0 else accent,
                     (0, 0, heading.width, heading.height), f'場景 {index+1:02} 標題', stroke=3)
    if heading.width > 460:
        heading = heading.resize((460, heading.height), Image.Resampling.LANCZOS)
    im.paste(heading, (41,218), heading)
    dr.rounded_rectangle((32,detail_y-12,508,detail_y+len(dl)*detail_step+14), radius=25, fill=WHITE)
    for row, line in enumerate(dl):
        draw_checked(dr, (58, detail_y + row * detail_step), line, ft2, INK,
                     (48, detail_y-3, 492, 645), f'場景 {index+1:02} 內文')
    dr.text((34,770),'官方資訊需核對活動條款',font=font(20),fill=WHITE,stroke_width=2,stroke_fill=INK)
    dr.rounded_rectangle((32,805,508,814),radius=5,fill=WHITE)
    dr.rounded_rectangle((32,805,32+int(476*(index+1)/6),814),radius=5,fill=accent)
    # Two-line captions occupy their own band, clear of the source note and metadata.
    dr.rounded_rectangle((30,CAPTION_TOP,510,CAPTION_BOTTOM),radius=14,fill=(14,28,47))
    footer_font, footer_lines, footer_step = footer_layout(dr, x['title'])
    for row, line in enumerate(footer_lines):
        draw_checked(dr, (34, 885 + row * footer_step), line, footer_font, WHITE,
                     (28, 878, 512, 927), f'場景 {index+1:02} 頁尾', stroke=2)
    dr.text((34,925),'資料查核：'+x['checked_at'],font=font(18),fill=WHITE,stroke_width=2,stroke_fill=INK)
    if demo:
        dr.rounded_rectangle((42,830,498,870),radius=12,fill=(144,49,51))
        dr.text((75,835),'內部試播｜未核准發布',font=font(24,True),fill=(255,255,255))
    p=d/f'scene_{index+1:02}.png';im.save(p);return p

def cmd(args,cwd=None):
    ret=subprocess.run(args,cwd=str(cwd) if cwd else None,capture_output=True,text=True,encoding='utf-8',errors='replace')
    if ret.returncode:raise RuntimeError('外部程式執行失敗：\n'+ret.stderr[-3000:])
    return ret.stdout

def duration(p):
    a=json.loads(cmd(['ffprobe','-v','error','-show_entries','format=duration','-of','json',str(p)]))
    return float(a['format']['duration'])

def ass_time(sec):
    q=round(100*sec);h,q=divmod(q,360000);m,q=divmod(q,6000);s,cs=divmod(q,100)
    return f'{h}:{m:02}:{s:02}.{cs:02}'

def wrap_caption(text):
    measure = ImageDraw.Draw(Image.new('RGB', (1, 1)))
    return '\\N'.join(lines_fit(measure, text, font(26, True), 448, 2, preserve_spaces=True))


def caption_fragments(text, limit=26):
    start = 0
    for offset, unit in text_units(text):
        if offset > start and offset + len(unit) - start > limit:
            yield start, text[start:offset]
            start = offset
    if start < len(text):
        yield start, text[start:]


def ass_subs(cues, d):
    head=f'''[Script Info]\nScriptType: v4.00+\nPlayResX: 540\nPlayResY: 960\nWrapStyle: 2\nScaledBorderAndShadow: yes\n[V4+ Styles]\nFormat: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n{caption_style()}\n[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n'''
    events=[]
    for c in cues:
        t=c['text'].replace('{','（').replace('}','）').replace('\\','／')
        # Keep captions on two short lines; fail long captions rather than clipping.
        t=wrap_caption(t)
        events.append(f'Dialogue: 0,{ass_time(c["start"])},{ass_time(c["end"])},Main,,0,0,0,,{CAPTION_OVERRIDE}{t}')
    (d/'captions.ass').write_text(head+'\n'.join(events)+'\n',encoding='utf-8-sig')


def restyle_captions(source,destination):
    text=Path(source).read_text(encoding='utf-8-sig')
    text,count=re.subn(r'^Style: Main,[^\r\n]*',lambda _: caption_style(),text,flags=re.MULTILINE)
    if count!=1:raise ValueError('字幕缺少唯一 Main 樣式，停止重用')
    lines=[]
    for line in text.splitlines():
        if line.startswith('Dialogue:'):
            columns=line.split(',',9)
            plain=re.sub(r'\{[^}]*\}','',columns[9]).replace('\\N','')
            columns[9]=CAPTION_OVERRIDE+wrap_caption(plain)
            line=','.join(columns)
        lines.append(line)
    text='\n'.join(lines)+'\n'
    Path(destination).write_text(text,encoding='utf-8-sig')

def music_mix_filters(duration_s,settings):
    gain=float(settings.get('gain_db',-24.0))
    fade_in=min(float(settings.get('fade_in_s',1.5)),duration_s)
    fade_out=min(float(settings.get('fade_out_s',2.5)),duration_s)
    return [
        '[1:a]aresample=48000,pan=stereo|c0=c0|c1=c0,apad,asplit=2[voice][sidechain]',
        f'[2:a]aresample=48000,aformat=channel_layouts=stereo,volume={gain}dB,'
        f'afade=t=in:st=0:d={fade_in},afade=t=out:st={max(0,duration_s-fade_out):.3f}:d={fade_out}[music]',
        '[music][sidechain]sidechaincompress=threshold=0.03:ratio=4:attack=20:release=350:makeup=1[ducked]',
        '[voice][ducked]amix=inputs=2:normalize=0:duration=first:dropout_transition=0,'
        'alimiter=limit=0.95:level=false:latency=true[a]',
    ]


def camera_filter(index, frames, frame='on'):
    progress = f'({frame}/{max(frames - 1, 1)})'
    if index % 2:
        progress = f'(1-{progress})'
    # Work at higher resolution so the camera moves in subpixel increments.
    # Anchor vertically near the footer to keep the date line inside the frame.
    return (f'scale={W*3}:{H*3}:flags=lanczos,format=yuv444p,'
            f"zoompan=z='1+0.04*{progress}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)*0.88':"
            f'd={frames if frame == "on" else 1}:s={W}x{H}:fps={FPS},format=yuv420p')


def read_frame(args):
    return subprocess.run(
        ['ffmpeg', '-v', 'error', *args, '-frames:v', '1', '-f', 'rawvideo',
         '-pix_fmt', 'gray', '-threads', '1', 'pipe:1'],
        capture_output=True, check=True,
    ).stdout


def verify_rendered_cards(movie, images, frame_counts, *, scaled=False):
    # Compare both light and dark strokes against the camera-aligned reference.
    # The caption band is separate because FFmpeg overlays timed captions there.
    frame_start = 0
    for index, (path, frames) in enumerate(zip(images, frame_counts, strict=True)):
        middle = frames // 2
        timestamp = (frame_start + middle) / FPS
        frame_start += frames
        args = ['-ss', f'{timestamp:.6f}', '-i', str(movie), '-map', '0:v:0']
        if scaled:
            args += ['-vf', f'scale={W}:{H}:flags=area']
        decoded = read_frame(args)
        reference = read_frame(['-i', str(path), '-vf', camera_filter(index, frames, middle)])
        if len(decoded) != W * H or len(reference) != W * H:
            raise ValueError(f'場景 {index+1:02} 無法抽取完整影片畫格')
        actual = Image.frombytes('L', (W, H), decoded)
        expected = Image.frombytes('L', (W, H), reference)
        # Exclude the independently overlaid ASS band. Contrast with the
        # reference detects missing dark detail as well as missing light type.
        for label, bounds in [('標題與內文', (20, 180, 520, 652)), ('頁尾與查核日期', (19, 878, 521, 960))]:
            delta = ImageChops.difference(expected.crop(bounds), actual.crop(bounds))
            if sum(delta.histogram()[56:]) > 32:
                raise ValueError(f'場景 {index+1:02} {label}在影片畫格中缺字或遭裁切')


def make_video(x,d,scene_timing,demo, demo_voice=False, *, quality_check=None):
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):raise RuntimeError('請先安裝 FFmpeg，並加入 PATH。')
    imgs=[]
    for i,s in enumerate(scenes(x)):imgs.append(card(x,s,i,d,demo))
    parts=[]
    frame_counts=[]
    if len(imgs) != len(scene_timing):
        raise ValueError('影片場景數量與時間軸不符')
    for i,(img,row) in enumerate(zip(imgs,scene_timing)):
        dur=row['end']-row['start']
        if dur<0.35:raise ValueError('場景時長太短，無法顯示資訊卡。')
        segment=d/f'clip_{i+1:02}.mp4'
        frames=round(dur*FPS)
        frame_counts.append(frames)
        cmd(['ffmpeg','-hide_banner','-loglevel','error','-y','-i',str(img),'-frames:v',str(frames),'-vf',camera_filter(i,frames),'-c:v','libx264','-preset','ultrafast','-crf','24','-r',str(FPS),str(segment)])
        parts.append(segment)
    concat=d/'concat.txt'; concat.write_text(''.join("file '"+p.name+"'\n" for p in parts),encoding='utf-8')
    vid=d/'video_silent.mp4'
    cmd(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','concat','-safe','0','-i',str(concat),'-c','copy',str(vid)],cwd=d)
    output=d/('AutoRender_V21_DEMO_VOICE_NOT_FOR_PUBLISHING.mp4' if demo_voice else ('AutoRender_V2_DEMO.mp4' if demo else 'AutoRender_V2_READY_FOR_REVIEW.mp4'))
    pending = output.with_suffix('.pending.mp4')
    if demo and not demo_voice:
        cmd(['ffmpeg','-hide_banner','-loglevel','error','-y','-i',str(vid),'-f','lavfi','-i','anullsrc=channel_layout=stereo:sample_rate=48000','-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac','-b:a','96k','-shortest','-movflags','+faststart',str(pending)])
    else:
        wav=d/'narration.wav'
        if not wav.exists():raise RuntimeError('缺少 narration.wav，請先執行 voice 或 all。')
        ad=duration(wav);vd=duration(vid)
        if abs(ad-vd)>0.75:raise RuntimeError(f'旁白與影片長度差距過大：{ad:.2f} vs {vd:.2f}')
        music=Path(x.get('background_music',ROOT/'background_music.mp3'))
        args=['ffmpeg','-hide_banner','-loglevel','error','-y','-i',str(vid),'-i',str(wav)]
        if 'background_music' in x and not music.is_file():
            raise ValueError('指定的背景音樂檔案不存在：' + str(music))
        if music.is_file():args += ['-stream_loop','-1','-i',str(music)]
        upscale = ',scale=1080:1920:flags=lanczos' if quality_check else ''
        filters=[f'[0:v]ass=captions.ass{upscale},format=yuv420p[v]']
        if music.exists() and x.get('music_mix'):
            filters+=music_mix_filters(vd,x['music_mix'])
        else:
            filters+=['[1:a]volume=1.0,apad[a1]']
            if music.exists():filters+=['[2:a]volume=0.10[a2]','[a1][a2]amix=inputs=2:duration=first:dropout_transition=0[a]']
            else:filters+=['[a1]anull[a]']
        args += ['-filter_complex',';'.join(filters),'-map','[v]','-map','[a]','-t',f'{vd:.3f}','-c:v','libx264','-preset','veryfast','-crf','23','-r',str(FPS),'-pix_fmt','yuv420p','-c:a','aac','-b:a','128k','-movflags','+faststart',str(pending)]
        cmd(args,cwd=d)
    try:
        if not pending.is_file() or (quality_check is None and duration(pending) < 3):
            raise RuntimeError('MP4 輸出驗證失敗')
        try:
            verify_rendered_cards(pending, imgs, frame_counts, scaled=quality_check is not None)
        except (ValueError, subprocess.CalledProcessError) as exc:
            if quality_check:
                quality_check(pending, exc)
            raise
        if quality_check:
            quality_check(pending, None)
        pending.replace(output)
    finally:
        pending.unlink(missing_ok=True)
    print('已輸出：',output,'長度',round(duration(output),2),'秒')
    print('僅供人工審核，不會自動上架 YouTube。')
    if demo_voice: print('【示範影片，非真實優惠，禁止當成有效優惠公開發布】')
    return output

SPEECH_VOICE = 'zh-TW-HsiaoChenNeural'


class TTSCommandError(RuntimeError):
    pass


def command_voice(command, script, directory):
    with tempfile.TemporaryDirectory(prefix='tts-', dir=directory) as tmp:
        ssml = Path(tmp) / 'narration.ssml'
        audio = Path(tmp) / 'narration.wav'
        ssml.write_text(
            '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="zh-TW">'
            f'<voice name="{SPEECH_VOICE}">{escape(script)}</voice></speak>',
            encoding='utf-8',
        )
        try:
            result = subprocess.run(
                [*shlex.split(command), str(ssml.resolve()), str(audio.resolve())],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=180, check=False,
            )
        except subprocess.TimeoutExpired:
            raise TTSCommandError('AUTORENDER_TTS_CMD timed out') from None
        except (OSError, ValueError):
            raise TTSCommandError('AUTORENDER_TTS_CMD could not start') from None
        if result.returncode:
            raise TTSCommandError(f'AUTORENDER_TTS_CMD exited with code {result.returncode}')
        if not audio.is_file() or not audio.stat().st_size:
            raise TTSCommandError('AUTORENDER_TTS_CMD produced no WAV or an empty WAV')
        try:
            with wave.open(str(audio), 'rb') as wav:
                frames = wav.getnframes()
                if (wav.getframerate(), wav.getsampwidth(), wav.getnchannels()) != (24000, 2, 1):
                    raise ValueError
                if not frames or len(wav.readframes(frames)) != 2 * frames:
                    raise ValueError
        except (wave.Error, EOFError, OSError, ValueError):
            raise TTSCommandError('AUTORENDER_TTS_CMD must produce a valid 24 kHz 16-bit mono PCM WAV') from None
        audio.replace(directory / 'narration.wav')
    # The WAV-only helper has no Azure Word Boundary events. Map text offsets to audio time.
    duration = frames / 24000
    return [{'offset': offset, 'time': duration * offset / len(script)}
            for offset in range(len(script) + 1)]


def azure_voice(script):
    key=os.environ.get('AZURE_SPEECH_KEY', '').strip()
    if not key and sys.stdin.isatty():
        key=getpass.getpass('輸入 Azure Speech API Key（輸入不顯示）：').strip()
    if not key:raise ValueError('未提供 Azure Key')
    import azure.cognitiveservices.speech as speechsdk
    cfg=speechsdk.SpeechConfig(subscription=key,region=os.environ.get('AZURE_SPEECH_REGION') or 'eastasia')
    cfg.speech_synthesis_voice_name=SPEECH_VOICE
    cfg.set_speech_synthesis_output_format(speechsdk.SpeechSynthesisOutputFormat.Riff24Khz16BitMonoPcm)
    syn=speechsdk.SpeechSynthesizer(speech_config=cfg,audio_config=None)
    events=[]
    def boundary(e):
        if e.text and e.text.strip():events.append({'offset':int(e.text_offset),'time':e.audio_offset/1e7})
    syn.synthesis_word_boundary.connect(boundary)
    result=syn.speak_text_async(script).get()
    if result.reason!=speechsdk.ResultReason.SynthesizingAudioCompleted:
        raise RuntimeError('Azure 配音失敗；請檢查區域、憑證與服務狀態。')
    data=bytes(result.audio_data)
    if data[:4]!=b'RIFF':raise RuntimeError('Azure 未回傳有效 WAV')
    return data, events


def voice(x,d,s,script, demo_voice=False):
    if not demo_voice: check_publishable(x)
    command = os.environ.get('AUTORENDER_TTS_CMD', '').strip()
    if command:
        events = command_voice(command, script, d)
    else:
        data, events = azure_voice(script)
        (d/'narration.wav').write_bytes(data)
    with wave.open(str(d/'narration.wav'),'rb') as w: total=w.getnframes()/w.getframerate()
    events.sort(key=lambda e:e['offset'])
    if len(events)<len(s):raise RuntimeError('不足以取得每場景時間戳，停止輸出。')
    start_offsets=[row['text_start'] for row in s]
    starts=[]
    for off in start_offsets:
        matched=next((e['time'] for e in events if e['offset']>=off),None)
        if matched is None:raise RuntimeError('找不到場景對應 Word Boundary 事件')
        starts.append(matched)
    if any(b<=a for a,b in zip(starts,starts[1:])):raise RuntimeError('場景時間戳未依序增加')
    # Intro card starts at t=0; boundary events still align first spoken word.
    bounds=[0.]+starts[1:]+[total]
    timing=[{'start':bounds[i],'end':bounds[i+1],'title':s[i]['heading']} for i in range(len(s))]
    (d/'timeline.json').write_text(json.dumps({'total':total,'scenes':timing,'source_url':x['source_url']},ensure_ascii=False,indent=2),encoding='utf-8')
    # Generate sentence-level captions using Azure event times, splitting long scene narration by punctuation.
    cues=[]
    for i,scene in enumerate(s):
        txt=scene['narration']; base=scene['text_start']
        for sentence_offset, fragment in caption_sentences(txt):
            # Split lengthy captions; use boundary events instead of interpolating timings.
            for j,sub in caption_fragments(fragment):
                offset=base+sentence_offset+j+len(sub)-len(sub.lstrip())
                t=next((e['time'] for e in events if e['offset']>=offset),None)
                if t is None:raise RuntimeError('字幕缺少 Word Boundary 事件')
                cues.append({'start':t,'text':sub})
    for i,c in enumerate(cues):
        c['end']=max(c['start']+0.10, (cues[i+1]['start']-0.05 if i+1<len(cues) else total-0.05))
        c['end']=min(total,c['end'])
        if i and c['start']<cues[i-1]['end']-0.01:raise RuntimeError('字幕出現重疊，停止製作')
    ass_subs(cues,d)
    def srttime(t):
        ms=round(t*1000);h,ms=divmod(ms,3600000);m,ms=divmod(ms,60000);ss,ms=divmod(ms,1000)
        return f'{h:02}:{m:02}:{ss:02},{ms:03}'
    (d/'captions.srt').write_text('\n\n'.join(f'{i}\n{srttime(c["start"])} --> {srttime(c["end"])}\n{c["text"]}' for i,c in enumerate(cues,1)),encoding='utf-8-sig')
    backend = '外部指令' if command else 'Azure'
    print(f'{backend} 曉臻配音成功：{total:.2f} 秒、{len(cues)} 段字幕')
    return timing

def main():
    ap=argparse.ArgumentParser(description='AutoRender V2 — 繁體中文優惠資訊卡 Shorts')
    ap.add_argument('command',choices=['prepare','demo','demo-voice','voice','render','all'])
    ap.add_argument('--input',default='offer_demo.json')
    arg=ap.parse_args()
    p=Path(arg.input);p=p if p.is_absolute() else ROOT/p
    x=load_input(p)
    demo=arg.command in ('demo','demo-voice')
    demo_voice=arg.command=='demo-voice'
    d=outdir(x,demo)
    s,script=prepare(x,d)
    if arg.command=='prepare':print('已產生：',d/'narration.txt',d/'storyboard.json');return
    if demo and not demo_voice:
        # 6 two-second sample scenes (no claims of timing-to-voice accuracy).
        tim=[{'start':2.0*i,'end':2.0*(i+1)} for i in range(6)]
        make_video(x,d,tim,True);return
    if not demo_voice: check_publishable(x)
    if arg.command in ('voice','all','demo-voice'):tim=voice(x,d,s,script,demo_voice=demo_voice)
    else:
        p=d/'timeline.json'
        if not p.exists():raise RuntimeError('缺少 timeline.json，請先執行 voice')
        tim=json.loads(p.read_text(encoding='utf-8'))['scenes']
    if arg.command in ('render','all','demo-voice'):make_video(x,d,tim,demo_voice,demo_voice=demo_voice)

if __name__=='__main__':
    try:main()
    except (ValueError,RuntimeError,FileNotFoundError) as e:
        print('錯誤：',e,file=sys.stderr);sys.exit(1)
