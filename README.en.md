# TakeLoom

Edit spoken video by editing a transcript. A coding agent selects exact words, and local Python tools turn timed tokens into cuts, captions, overlays, audio and landscape or portrait exports. It works with regular video and stacked OBS screen/camera recordings.

[中文](README.md) · [Workflow](WORKFLOW.md) · [Configuration](config.example.json) · [Sample edit](examples/main.json)

## Start with a coding agent

Open this folder in Codex, Claude Code or another terminal-capable assistant. Give it this prompt.

> Read AGENTS.md, WORKFLOW.md and stages/setup.md. Respond in English. Detect my OS, CPU, usable encoder, fonts and storage. Use an isolated Python environment, keep machine-specific changes in config.local.json and run the synthetic demo. Report the actual encoder, output folder and missing optional dependencies. Leave my other media untouched. Do not upload content, download models or change system settings.

## Run the local demo

Use Python 3.11+, FFmpeg with H.264 and the subtitles filter, ffprobe and an installed font with Chinese glyphs. From the repository root, create and activate a virtual environment, then run the following commands.

```sh
python -m pip install -r requirements.txt
python -X utf8 tools/doctor.py --init
python -X utf8 tools/demo.py --quick
```

The demo uses a test pattern, tone and synthetic Chinese tokens. It checks both orientations, subtitles, covers and full decoding under `.demo/`. Add `--cpu` to test libx264. No model or API key is needed. Local processing does not control what your AI assistant sends to its provider.

## Work on a recording

1. Run `python tools/new_project.py`. Copy speaking clips into `media/<id>/` and cutaways into `media/<id>/b/`. The matching notes live in `projects/<id>/`.
2. For Chinese ASR, install compatible torch and torchaudio builds plus `requirements-asr.txt`. Run `python tools/ingest.py <id> --asr`. The first run may fetch model weights. For other languages, import timed tokens with `python tools/words.py media/<id> --import-tokens take.mp4 tokens.json` or a subtitle file with `--import-srt take.mp4 take.srt`. Run `python tools/ingest.py <id>` after imports. SRT cues are indivisible. The built-in ASR and pronunciation checks target Mandarin.
3. Ask for `Edit <id>`. Review the numbered story and duration. In the edit JSON, `A: first part|next part /` joins exact quotes from clip A and adds a sentence break. After story approval, the assistant follows [finishing](stages/finish.md) and [release](stages/release.md). The second review covers the final media and posting copy. Posting is manual.
4. Keep media, tokens, project notes and machine settings private. The default folders are ignored by Git. Adjust `archive`, `projects`, `encoder`, `short_edge`, `fps`, `workers`, fonts and optional models in `config.local.json`. Run `python tools/doctor.py --json` and rerun the demo after changing machines.

The stage guides are in Chinese. Agents can follow them in the user's preferred language. [MIT license](LICENSE). External media, models and software are supplied separately.
