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
