# V43 Linux render

Install Python 3.12, Pillow, azure-cognitiveservices-speech, FFmpeg with libass
and libx264, Fontconfig and Noto Sans CJK TC. Use the same Git checkout as the
runtime and Muse review repository. The launcher also honors the existing
`runtime_project` setting. Set `AUTORENDER_PYTHON` if Python is in a virtual
environment or under another executable name.

Inject `GEMINI_API_KEY` and `AZURE_SPEECH_KEY` through the scheduler's secret
store. Set `AZURE_SPEECH_REGION` if the Azure resource is outside East Asia.
Windows uses the same variables first and falls back to the existing DPAPI
files. Linux requires the environment variables for an actual weekly render.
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
