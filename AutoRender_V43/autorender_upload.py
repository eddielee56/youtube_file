"""Upload a pinned, LEE-approved clean Short through the configured Muse helper."""
import hashlib
import json
import os
import re
import shlex
import subprocess

import autorender_review as review
import autorender_v43 as scheduler

VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')
PRIVACY = ('private', 'unlisted', 'public')
CHANNEL_FOOTER = '想掌握信用卡、點數與哩程資訊，歡迎訂閱本頻道。資訊以官方最新公告為準。'
METADATA_FIELDS = ('title', 'description', 'tags', 'pinned_comment', 'category_id', 'language',
                   'made_for_kids', 'contains_synthetic_media', 'privacy_status', 'public_approved')


def default_metadata(record):
    facts = record['facts']
    title = facts['headline'].strip()
    if not re.search(r'\d', title):
        key_number = re.search(r'\d[\d,.]*\s*(?:%|％|哩|點|元|美元|天|晚)', facts['benefit'])
        if key_number:
            title += '｜' + key_number[0].strip()
    official_link = facts['source_url']
    description = '\n'.join(facts[key] for key in
                            ('headline', 'benefit', 'eligibility', 'deadline', 'caveat') if facts[key])
    return validate_metadata({
        'title': title[:100],
        'description': f'{description}\n\n官方連結：{official_link}\n\n{CHANNEL_FOOTER}',
        'tags': [record['program'], '信用卡', '點數', '哩程'],
        'pinned_comment': f'官方條款及最新資訊：{official_link}',
        'category_id': '22', 'language': 'zh-TW', 'made_for_kids': False,
        'contains_synthetic_media': True, 'privacy_status': 'unlisted', 'public_approved': False,
    })


def validate_metadata(metadata):
    review.require_fields(metadata, METADATA_FIELDS, 'upload_pack')
    for field, limit in (('title', 100), ('description', 5000), ('pinned_comment', 10000)):
        value = metadata[field]
        if (not isinstance(value, str) or not value.strip() or len(value) > limit
                or '<' in value or '>' in value):
            raise scheduler.V43Error(f'Invalid upload_pack {field}')
    if '\n' in metadata['title'] or '\r' in metadata['title']:
        raise scheduler.V43Error('Upload title must be a single line')
    tags = metadata['tags']
    if (not isinstance(tags, list) or any(not isinstance(tag, str) or not tag.strip() for tag in tags)
            or sum(len(tag) + 2 for tag in tags) > 500):
        raise scheduler.V43Error('Invalid upload_pack tags')
    if not isinstance(metadata['category_id'], str) or not re.fullmatch(r'[0-9]{1,3}', metadata['category_id']):
        raise scheduler.V43Error('Invalid upload_pack category_id')
    if (metadata['language'] != 'zh-TW' or metadata['made_for_kids'] is not False
            or type(metadata['contains_synthetic_media']) is not bool
            or type(metadata['public_approved']) is not bool or metadata['privacy_status'] not in PRIVACY):
        raise scheduler.V43Error('Invalid upload_pack language, audience, disclosure or privacy')
    return metadata


def upload_directory(event_key):
    # Use a stable per-event path even when a later revision has a new SHA-256.
    identity = hashlib.sha256(event_key.encode('utf-8')).hexdigest()
    return scheduler.STATE.parent / 'uploads' / identity


def write_status(record, stage, **details):
    key = record['event_key']
    result = dict(event_key=key, stage=stage, checked_at=scheduler.iso_now(),
                  publication_approved=record['publication_approved'], **details)
    scheduler.write_json(upload_directory(key) / 'upload_status.json', result)
    weekly_path = scheduler.OUTPUT / 'last_weekly_render.json'
    # Serialize with V43 weekly writes so a simultaneous render cannot lose the receipt URL.
    with review.lock_file(weekly_path.with_suffix('.lock')):
        weekly = scheduler.read(weekly_path) if weekly_path.is_file() else {'event_key': key, 'stage': stage}
        weekly['latest_upload'] = result
        if weekly.get('event_key') == key:
            weekly['upload_status'] = result
            weekly['publication_approved'] = record['publication_approved']
            weekly['youtube_upload'] = 'youtube_url' in result
            if 'youtube_url' in result:
                weekly['youtube_url'] = result['youtube_url']
        scheduler.write_json(weekly_path, weekly)
    return result


def valid_video_id(value):
    return isinstance(value, str) and VIDEO_ID.fullmatch(value) is not None


def receipt_details(receipt, key):
    if (receipt.get('event_key') != key
            or not re.fullmatch(r'[0-9a-f]{64}', str(receipt.get('mp4_sha256', '')))
            or not valid_video_id(receipt.get('video_id'))
            or receipt.get('privacy_status') not in PRIVACY
            or not isinstance(receipt.get('uploaded_at'), str) or not receipt['uploaded_at'].strip()):
        raise scheduler.V43Error('Invalid upload_receipt.json; reconcile before retrying')
    return dict(video_id=receipt['video_id'], mp4_sha256=receipt['mp4_sha256'],
                privacy_status=receipt['privacy_status'], uploaded_at=receipt['uploaded_at'],
                youtube_url='https://www.youtube.com/watch?v=' + receipt['video_id'])


def finish_receipt(record, path, receipt, stage):
    details = receipt_details(receipt, record['event_key'])
    record['youtube_upload'] = details
    scheduler.write_json(path, record)
    return write_status(record, stage, **details)


def stage_pinned_movie(record, directory):
    video = record['video']
    movie = directory / 'approved.mp4'
    reference = video['commit_sha'] + ':' + video['repo_path']
    with movie.open('wb') as stream:
        try:
            subprocess.run(['git', '-C', str(review.repository()), 'show', reference],
                           stdout=stream, stderr=subprocess.DEVNULL, timeout=60, check=True)
        except (OSError, subprocess.SubprocessError):
            raise scheduler.V43Error('Could not read approved MP4 from the pinned Git revision') from None
    digest = scheduler.file_sha(movie)
    if video['version'] != 'sha256:' + digest:
        raise scheduler.V43Error('Pinned MP4 does not match the LEE-approved SHA-256')
    return movie, digest


def run_helper(args, pack_path, pending):
    scheduler.write_json(pending, {'started_at': scheduler.iso_now()})
    try:
        result = subprocess.run([*args, str(pack_path.resolve())], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=900, check=False)
    except OSError:
        pending.unlink()
        raise scheduler.V43Error('AUTORENDER_UPLOAD_CMD could not start') from None
    except subprocess.TimeoutExpired:
        raise scheduler.V43Error('Upload helper timed out; reconcile the YouTube result before retrying') from None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        data = None
    if isinstance(data, dict) and valid_video_id(data.get('video_id')):
        return data, result.returncode
    if result.returncode:
        if isinstance(data, dict) and data.get('uploaded') is False and not data.get('video_id'):
            pending.unlink()
            raise scheduler.V43Error(f'Upload helper confirmed no upload (exit {result.returncode})')
        raise scheduler.V43Error(f'Upload helper exited {result.returncode}; reconcile before retrying')
    raise scheduler.V43Error('Upload helper did not return a valid YouTube video_id; reconcile before retrying')


def upload_approved(event_key):
    path = review.review_path(event_key)
    with review.review_lock(path):
        record = review.read_review(event_key)
        if (not record or 'upload_pack' not in record or record['publication_approved'] is not True
                or record['status'] != 'approved' or record['decision']['result'] != 'approved'
                or record['decision']['by'] != 'LEE' or not record['decision']['at']
                or any(check['status'] != 'pass' for check in record['checks'].values())):
            return dict(event_key=event_key, stage='UPLOAD_NOT_APPROVED')
        directory = upload_directory(event_key)
        receipt_path = directory / 'upload_receipt.json'
        pending = directory / 'upload_pending.json'
        command = os.environ.get('AUTORENDER_UPLOAD_CMD', '').strip()
        try:
            if receipt_path.is_file():
                return finish_receipt(record, path, scheduler.read(receipt_path), 'ALREADY_UPLOADED')
            if 'youtube_upload' in record:
                raise scheduler.V43Error('Upload is already recorded; restore the original receipt before retrying')
            if pending.is_file():
                raise scheduler.V43Error('Previous upload result is uncertain; reconcile before retrying')
            if not command:
                return dict(event_key=event_key, stage='UPLOAD_MANUAL')
            metadata = validate_metadata(record['upload_pack'])
            privacy = metadata['privacy_status']
            if privacy == 'public' and (not metadata['public_approved']
                                       or os.environ.get('AUTORENDER_YOUTUBE_API_AUDITED') != '1'):
                raise scheduler.V43Error('Public upload requires explicit LEE approval and YouTube API audit')
            args = shlex.split(command)
            if not args or not args[0]:
                raise scheduler.V43Error('AUTORENDER_UPLOAD_CMD is invalid')
            directory.mkdir(parents=True, exist_ok=True)
            movie, digest = stage_pinned_movie(record, directory)
            pack_path = directory / 'upload_pack.json'
            pack = {name: value for name, value in metadata.items() if name != 'public_approved'}
            pack.update(event_key=event_key, mp4_sha256=digest, video_path=str(movie.resolve()))
            scheduler.write_json(pack_path, pack)
            response, exit_code = run_helper(args, pack_path, pending)
            actual_privacy = response.get('privacy_status', privacy)
            if actual_privacy not in PRIVACY:
                raise scheduler.V43Error('Upload helper returned an invalid privacy_status; reconcile before retrying')
            receipt = dict(event_key=event_key, mp4_sha256=digest, video_id=response['video_id'],
                           uploaded_at=scheduler.iso_now(), privacy_status=actual_privacy)
            scheduler.write_json(receipt_path, receipt)
            pending.unlink()
            if actual_privacy != privacy or exit_code:
                details = receipt_details(receipt, event_key)
                record['youtube_upload'] = details
                scheduler.write_json(path, record)
                reason = ('YouTube privacy differs from the approved upload pack' if actual_privacy != privacy
                          else f'Video created, but upload helper did not finish (exit {exit_code})')
                return write_status(record, 'UPLOAD_FAILED', reason=reason, **details)
            return finish_receipt(record, path, receipt, 'UPLOAD_SUCCEEDED')
        except scheduler.V43Error as exc:
            return write_status(record, 'UPLOAD_FAILED', reason=str(exc))
        except (OSError, ValueError):
            return write_status(record, 'UPLOAD_FAILED', reason='Could not read or write upload state or launch command')
