# V43 Linux render

Install Python 3.12, Pillow, azure-cognitiveservices-speech, FFmpeg with libass
and libx264, Fontconfig and Noto Sans CJK TC. Use the same Git checkout as the
runtime and Muse review repository. The launcher also honors the existing
`runtime_project` setting. Set `AUTORENDER_PYTHON` if Python is in a virtual
environment or under another executable name.

Inject `GEMINI_API_KEY` and `AZURE_SPEECH_KEY` through the scheduler's secret
store. Set `AZURE_SPEECH_REGION` if the Azure resource is outside East Asia.
Windows uses the same variables first and falls back to the existing DPAPI
files. Linux requires the environment variables for providers without a
configured external command.
Keep credential values out of files and job arguments.

Run `bash AutoRender_V43/run_weekly.sh dry-run` to check the selected topic.
Schedule `bash AutoRender_V43/run_weekly.sh weekly` at the same local time as
the Windows job. Both launchers use the same V43 entry point, update
`AutoRender_V43/output/last_weekly_render.json`, and queue the Muse handoff
from weekly runs. Exit 2 signals a render or output failure. Waiting, skipped
and already rendered outcomes are recorded in the JSON with exit 0.

Cards use Microsoft JhengHei when available, followed by Noto Sans TC or Noto
Sans CJK TC. New captions use the same family by default. Set
`AUTORENDER_ASS_FONT` to an installed family to override caption rendering.
Use the same fonts for the preview and its clean revision for consistent layout.

New artifact paths inside the runtime checkout are relative to that checkout.
Legacy absolute paths still work on their original machine. To reuse Windows
artifacts on Linux, copy the original video, WAV, captions, narration and
timeline, and update the receipt's old absolute paths to their corresponding
checkout-relative paths. Keep the original hashes and Muse review record.
Muse handles Git commits and pushes after the job.

## External provider commands

Set either command independently to let a configured helper handle credentials.
V43 skips that provider's key lookup, including DPAPI. Unset a command to
restore the normal credential path.

- `AUTORENDER_TTS_CMD` receives `<ssml_file> <out_wav>` as appended arguments.
  It must write 24 kHz, 16-bit, mono PCM RIFF WAV. The SSML uses 曉臻 at the
  default rate. With WAV-only output, scene and subtitle timing is estimated
  from text positions. The SDK path uses Azure word boundaries.
- `AUTORENDER_GEMINI_CMD` receives `<model> <prompt_file>` as appended arguments.
  It must write the original generateContent response JSON to stdout.

Both input files are UTF-8 and temporary. Commands are split with POSIX
quoting and executed directly. Quote executable or argument paths that contain
spaces. On Windows, use forward slashes or single-quote paths with backslashes.
Keep helper status messages off stdout for Gemini. Failures are reported without
copying helper stderr or command arguments into logs.

## Preview and clean QA

V42 renders both review variants at 1080×1920 and writes `qa_report.json`
beside the intended MP4. Use a separate clean revision if you need both QA
reports. Keep the report beside the local MP4 for `adopt-preview` and
`prepare-review`. The report records the exact MP4 digest. A QA failure keeps
the new render out of the final MP4 path, records `QA_FAILED` in the V43
weekly report, and skips the Muse handoff.

The gate accepts 60–90 seconds with a warning above 80. It measures the mixed
track with FFmpeg loudnorm (−26 to −12 LUFS and −18 to below 0 dBTP), allows up
to 250 ms between the WAV and MP4 audio, and allows at most 35% narration
silence (runs of at least 0.5 seconds at −45 dB or lower). ASS and SRT are
checked independently with a 26-character limit. Numbers in subtitles and
card headings/details must appear in the approved factual text. Scene labels
and the separately rendered verification-date footer are template metadata.
The six-card ink check remains enabled, and black/white frames are sampled
twice per second.

## YouTube upload after LEE approval

Prepare the clean review from a new V42 clean render and its adjacent QA
report. The report must identify the clean render and the approved event. The
review JSON then includes an editable `upload_pack`. In the Muse review page,
display and edit this object before submitting the decision through the
existing `import-muse-review` command. It holds title, description, tags,
pinned comment, category, language, audience, AI disclosure, privacy, and
explicit public approval. The fact fields and pinned video stay fixed.
Existing reviews without an upload pack remain manual.

Set `AUTORENDER_UPLOAD_CMD` to the Muse helper command using POSIX quoting.
If unset, upload remains manual. On import of an approved clean review the
scheduler requires `publication_approved: true`, an approved LEE decision
and checks marked pass. It calls the helper with one appended argument, the
absolute path to `upload_pack.json`. The pack contains the metadata plus
`event_key`, `mp4_sha256`, and the absolute `video_path` of the exact bytes
from the approved Git revision. It omits the internal `public_approved`
flag. The helper owns OAuth, YouTube metadata, posting and pinning the
comment. Do not place credentials in the command, pack or stdout.

The default is `unlisted` and `private` is also available. Set
`AUTORENDER_YOUTUBE_API_AUDITED=1` only after the YouTube API audit. A public
upload also requires `privacy_status: "public"` and `public_approved: true`
in the pack reviewed by LEE. For an existing upload, change visibility on
the existing YouTube video after approval. An upload retry never creates a
new copy solely to change visibility.

The helper returns JSON on stdout. On complete success it exits 0 and
returns `{"video_id":"<11-character ID>","privacy_status":"unlisted"}`, with
the actual privacy status. If the video was created but a later operation
failed, return the ID and actual privacy status with a nonzero exit code.
V43 records the receipt and link and reports the incomplete operation.
Only return `{"uploaded":false}` with a nonzero exit code when no video was
created. Stderr is not copied to the review or weekly report.

Use `python AutoRender_V43/autorender_v43.py upload-approved --event-key <key>`
to retry a confirmed failure or recover writeback from a saved receipt. Keep
the runtime `state/uploads` directory persistent across jobs. Each event has
one directory containing the pack, staged video, status, and success receipt.
The receipt prevents another upload even if the event is re-rendered. A
timeout or ambiguous helper response leaves `upload_pending.json`. Reconcile
against YouTube before retrying. If no video exists, clear the pending file.
If a video exists, restore `upload_receipt.json` with the event key, approved
MP4 SHA-256, video ID, actual privacy and upload time, then rerun writeback.
The status and link are written to the weekly report and the review record
without changing the approval.
