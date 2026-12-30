"""Quality gate for internal Shorts before the renderer publishes its local artifact."""
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import tempfile
import unicodedata

FACT_FIELDS = ('title', 'program', 'headline', 'benefit', 'eligibility', 'deadline',
               'caveat', 'conclusion')
NUMBER = re.compile(r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:[.:/]\d+)*(?:\s*%)?')
CHINESE_QUANTITY = re.compile(
    r'[零〇一二三四五六七八九十百千萬億兩廿卅]+\s*(?:美元|小樹點|百分比|[年月日天週個張筆次晚元圓點哩里成倍%])'
    r'|百分之\s*[零〇一二三四五六七八九十百千萬億兩]+'
    r'|第[零〇一二三四五六七八九十百千萬億兩]+\s*(?:列|張|項|名|次|個)')
CLOCK = re.compile(r'(\d+):(\d{2}):(\d{2})[.,](\d{2,3})')


class QAFailed(ValueError):
    def __init__(self, path, checks):
        self.path = path
        self.reason = ' | '.join(f"{name}: {check['detail']}" for name, check in checks.items()
                                 if check['status'] == 'fail')
        super().__init__(self.reason)


def process(*args):
    return subprocess.run(args, capture_output=True, timeout=180, check=True).stdout


def probe(path):
    return json.loads(process('ffprobe', '-v', 'error', '-show_streams', '-show_format',
                              '-of', 'json', str(path)))


def inspect_audio(movie, wav, audio_duration):
    wav_duration = float(probe(wav)['format']['duration'])
    if not all(math.isfinite(value) and value > 0 for value in (wav_duration, audio_duration)):
        raise ValueError('invalid audio duration')
    if abs(wav_duration - audio_duration) > 0.25:
        raise ValueError(f'WAV {wav_duration:.3f}s vs MP4 audio {audio_duration:.3f}s')
    result = subprocess.run(
        ['ffmpeg', '-hide_banner', '-nostats', '-i', str(movie), '-vn', '-af',
         'loudnorm=print_format=json', '-f', 'null', '-'],
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180, check=True,
    )
    measured = json.loads(re.findall(r'\{[^{}]+\}', result.stderr)[-1])
    lufs, peak = float(measured['input_i']), float(measured['input_tp'])
    voice = subprocess.run(
        ['ffmpeg', '-hide_banner', '-nostats', '-i', str(wav), '-af',
         'silencedetect=noise=-45dB:d=0.5', '-f', 'null', '-'],
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180, check=True,
    )
    silence = sum(float(value) for value in re.findall(r'silence_duration:\s*([0-9.]+)', voice.stderr))
    ratio = silence / wav_duration
    detail = f'{lufs:.1f} LUFS, {peak:.1f} dBTP, {ratio:.1%} narration silence, duration delta {abs(wav_duration-audio_duration):.3f}s'
    if not -26 <= lufs <= -12 or not -18 <= peak < 0 or ratio > 0.35:
        raise ValueError(detail)
    return detail


def seconds(value):
    match = CLOCK.fullmatch(value)
    if not match:
        raise ValueError('invalid subtitle timestamp')
    hours, minutes, secs, fraction = match.groups()
    if int(minutes) >= 60 or int(secs) >= 60:
        raise ValueError('invalid subtitle timestamp')
    return 3600 * int(hours) + 60 * int(minutes) + int(secs) + int(fraction) / 10 ** len(fraction)


def captions(path, duration):
    source = path.read_text(encoding='utf-8-sig')
    if path.suffix == '.ass':
        rows = [line.split(',', 9) for line in source.splitlines() if line.startswith('Dialogue:')]
        raw = [(row[1], row[2], re.sub(r'\{[^}]*\}', '', row[9]).replace(r'\N', '')
                .replace(r'\n', '').replace(r'\h', ' ')) for row in rows]
    else:
        raw = []
        for block in re.split(r'\n[ \t]*\n', source.strip()):
            index, timing, *lines = block.splitlines()
            start, end = timing.split(' --> ')
            if not index.isdecimal():
                raise ValueError('invalid SRT cue number')
            raw.append((start, end, ''.join(lines)))
    if not raw:
        raise ValueError('no subtitle cues')
    previous_end = 0
    cues = []
    for index, (start, end, text) in enumerate(raw, 1):
        start, end = seconds(start), seconds(end)
        text = text.strip()
        if not text or len(text) > 26:
            raise ValueError(f'cue {index}: expected 1–26 characters, got {len(text)}')
        if not previous_end <= start < end <= duration + 0.1:
            raise ValueError(f'cue {index}: overlap or invalid interval ({start:.3f}–{end:.3f}s)')
        for rule in ('喔', '酷比卡'):
            if rule in text:
                raise ValueError(f'cue {index}: forbidden wording {rule}')
        if match := CHINESE_QUANTITY.search(text):
            raise ValueError(f'cue {index}: use Arabic numerals for {match[0]}')
        cues.append(text)
        previous_end = end
    return cues


def numbers(text):
    return {re.sub(r'[,\s]+', '', item) for item in NUMBER.findall(unicodedata.normalize('NFKC', text))}


def check_numbers(facts, scenes, subtitles):
    approved = set().union(*(numbers(facts[key]) for key in FACT_FIELDS))
    locations = [(f'card {index}', scene[field])
                 for index, scene in enumerate(scenes, 1) for field in ('heading', 'detail')]
    locations += [(f'{kind} cue {i}', text)
                  for kind, cues in subtitles.items() for i, text in enumerate(cues, 1)]
    problems = [f'{label}: {", ".join(sorted(unapproved))}'
                for label, text in locations if (unapproved := numbers(text) - approved)]
    if problems:
        raise ValueError('; '.join(problems))
    return f'{len(locations)} card fields and subtitle cues checked against approved text'


def inspect_frames(movie, duration):
    frames = process('ffmpeg', '-v', 'error', '-i', str(movie), '-map', '0:v:0',
                     '-vf', 'fps=2,scale=32:56,format=gray', '-threads', '1',
                     '-f', 'rawvideo', 'pipe:1')
    size = 32 * 56
    count, remainder = divmod(len(frames), size)
    if remainder or count < max(1, int(duration * 2) - 1):
        raise ValueError('incomplete frame samples')
    for index in range(count):
        pixels = frames[index * size:(index + 1) * size]
        if sum(p <= 16 for p in pixels) >= size * 0.99 or sum(p >= 239 for p in pixels) >= size * 0.99:
            raise ValueError(f'near-black or near-white frame at ~{index / 2:.1f}s')
    return f'{count} sampled frames at 2 fps'


def check_movie(movie, work, report, facts, scenes, card_error=None, *, clean=False):
    checks = {}

    def check(name, task):
        try:
            detail = task()
            checks[name] = dict(status='pass', detail=detail)
        except (ValueError, OSError, subprocess.SubprocessError, IndexError, KeyError, TypeError) as exc:
            detail = str(exc) if type(exc) is ValueError else f'could not verify ({type(exc).__name__})'
            checks[name] = dict(status='fail', detail=detail)

    movie_digest = None

    def media():
        nonlocal movie_digest
        with movie.open('rb') as stream:
            movie_digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        return probe(movie)

    metadata = {}
    check('media', lambda: metadata.update(media()) or 'ffprobe readable')
    try:
        length = float(metadata.get('format', {}).get('duration', 'nan'))
    except (TypeError, ValueError):
        length = math.nan

    def duration():
        if not 60 <= length <= 90:
            raise ValueError(f'{length:.3f}s outside 60–90s')
        return f'{length:.3f}s'

    check('duration', duration)
    if 80 < length <= 90:
        checks['duration']['status'] = 'warn'
        checks['duration']['detail'] += ' exceeds 80s target'
    streams = {item.get('codec_type'): item for item in metadata.get('streams', [])}

    def resolution():
        dimensions = (streams['video']['width'], streams['video']['height'])
        if dimensions != (1080, 1920):
            raise ValueError(f'{dimensions[0]}×{dimensions[1]}, expected 1080×1920')
        return '1080×1920'

    check('resolution', resolution)
    check('audio', lambda: inspect_audio(movie, work / 'narration.wav', float(streams['audio']['duration'])))
    subtitles = {}
    for kind in ('ass', 'srt'):
        def inspect(kind=kind):
            subtitles[kind] = captions(work / f'captions.{kind}', length)
            return f'{len(subtitles[kind])} cues'
        check(f'captions_{kind}', inspect)
    check('numbers', lambda: check_numbers(facts, scenes, subtitles))
    checks['cards'] = dict(status='fail', detail=str(card_error)) if card_error else (
        dict(status='pass', detail='six cards passed verify_rendered_cards') if len(scenes) == 6
        else dict(status='fail', detail=f'expected six cards, found {len(scenes)}'))
    check('frames', lambda: inspect_frames(movie, length))
    failed = any(row['status'] == 'fail' for row in checks.values())
    status = 'fail' if failed else ('warn' if any(row['status'] == 'warn' for row in checks.values()) else 'pass')
    report.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=report.parent, encoding='utf-8', delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(dict(status=status, mp4_sha256=movie_digest, checks=checks, clean=clean,
                       event_key=facts.get('event_key')), stream,
                  ensure_ascii=False, indent=2)
    try:
        temporary.replace(report)
    finally:
        temporary.unlink(missing_ok=True)
    if failed:
        raise QAFailed(report, checks)
    return status
