<p align="center"><img src="docs/icon.png" width="128" alt="The locai icon"></p>
<h1 align="center">locai</h1>
<p align="center">Chat and image generation with local models, for Macs with Apple silicon. No cloud.</p>
<p align="center">
  <img src="docs/chat.webp" width="49%" alt="Chat: the list of chats, an answer with code, and the settings on the right">
  <img src="docs/images.webp" width="49%" alt="Images: a mountain lake drawn by MOSS-Image, and the form with its settings">
</p>

What is inside: a model catalog with labels for your hardware, downloads, Chat with pinned chats, Images with LoRA, and an installer. The specification is in [SPEC.md](SPEC.md) (in Russian).

## Install

Download the `.dmg` from [Releases](https://github.com/deloss-s/locai/releases/latest) and drag locai to Applications. It needs macOS 26.2 or newer and takes about 700 MB. Python and the engines are inside, nothing else has to be installed. Models are downloaded in the app.

The app is not signed with an Apple certificate, so macOS stops a downloaded copy the first time. Try to open it once, then choose **System Settings → Privacy & Security → Open Anyway**.

## Development

You need `brew install rustup uv node` and the Command Line Tools. Xcode is not needed.

```sh
npm run setup      # once, and after engine versions change: window packages, Python, llama.cpp
npm run app        # run for development
npm test           # server tests
ci-cd-exec/build.sh   # build the installer into installers/
ci-cd-exec/push.sh    # push main and publish release v<version>
```

### Installer

- `ci-cd-exec/build.sh` puts `locai_<version>_aarch64.dmg` (about 230 MB) into `installers/`. The folder is not in git. It installs the tools that are missing, **deletes the old build first**, builds a new one from `main` and cleans up after itself. Downloaded packages and compiled libraries stay for the next build.
- `server/tools/pack.py` makes `server/bundle`: Python, the packages from `uv.lock`, `llama-server` with its libraries, and the server. Tauri puts that folder into the app (`src-tauri/tauri.app.conf.json`).
- **torch is left out**: mflux needs it only for original weights, and the app takes ready mflux copies.
- `npm run app` uses `server/.venv` from the repository. Both versions share their data, and only one server at a time can use it (the `lock` file).

### Release

Raise `version` in `src-tauri/tauri.conf.json`, commit, then:

```sh
ci-cd-exec/push.sh             # or: ci-cd-exec/push.sh "Notes"
```

It pushes `main` and publishes the `.dmg` as release `v<version>` on both git servers, `origin` (Forgejo) and `origin-gh` (GitHub). If `installers/` has no build of this commit, it builds first. Without new notes, the message of the commit that set the version is used. If the version is out already and the app has not changed, only the code is pushed. It needs `jq` and a signed-in `gh`.

Forgejo and this Mac keep only the latest release, GitHub keeps all of them.

## How it is built

- `src/`: the window (React). It gets the address and the key of the server from Tauri with the `connect` command.
- `src-tauri/`: starts the server, brings it back after a crash, stops it on quit.
- `server/`: FastAPI on `127.0.0.1` with a random port. Without the key it answers 401. The key is new each time the server starts.
- If the window crashes, the server notices the closed stdin and ends by itself.
- The size and place of the window are kept in `.window-state.json` in the data folder when the app quits.
- The icon is `src-tauri/icons/icon.svg`. After changing it, render it to a 1024×1024 PNG, run `npx tauri icon <file> -o <folder>`, and take the four files that are in `src-tauri/icons`, plus a smaller copy for `docs/icon.png`.
- The name is `productName` in `src-tauri/tauri.conf.json`. Do not change `identifier` there: the data folder is named after it.
- Data and models: `~/Library/Application Support/app.locai.desktop`. The log of the server and the engines is `server.log` there, and the one of the previous run is `server.old.log`.
- Intermediate Rust files are in `~/.cargo/build` (`.cargo/config.toml`).

## Models

- **Labels** (`server/locai_server/budget.py`): text = weights + the cache of an 8192-token context; images = the larger of the text encoder and the other weights, plus 5 GB for generation. A measured peak wins over the estimate.
- **The catalog**, `server/locai_server/data/catalog.json`, is made by `tools/update_catalog.py` (the list of models and the measured peaks are inside).
- **Supported architectures** are in `data/engine_support.json`. After changing engine versions run `uv run --extra engines python tools/update_engine_support.py` in `server`. A test reminds you if you forget.
- **Image models** are taken only as ready mflux copies (`mflux-community/*-mflux-qN`). Original weights are marked Unsupported.
- **Downloads** (`downloads.py`): unfinished files are in `models/.downloads`. Each file is checked against its SHA-256 (small ones against the git hash) and only then moved to `models/<author>/<model>`.
- Only `.safetensors` and `.gguf` weights and their descriptions (`.json`, `.jinja`, `.txt`, `.model`) are downloaded. Models that need their own code are not supported.
- The LM Studio folder is only read: deleting accepts only models from the app's own folder and does not follow links.
- Settings and the queue are in `locai.db` (SQLite). The Hugging Face token is in the Keychain, item `app.locai.desktop`.

## Chat

- **Engines** (`server/locai_server/engines`) share the same commands: `check`, `load`, `run`, `unload`. To stop, close `run`. A new engine is added to `ENGINES`, the window does not change.
- **GGUF**: `llama-server` from `server/vendor/llama.cpp`, over a socket file in a private folder, so there is no network port. `guard.py` ends it if the server crashes.
- **MLX**: its own process, `mlx_worker.py`, around mlx-lm, with JSON lines over stdin and stdout. The part of the chat that was already read is reused.
- **Memory** (`runner.py`): one model at a time, other answers wait in line. After 15 idle minutes (see Settings → General) the model is unloaded. A model over the budget loads only after a confirmation.
- **Failures**: after an ordinary crash the engine starts again by itself and the text is kept. If the process was killed with signal 9, or its log says it ran out of memory, the model is unloaded and a smaller one is offered.
- **An answer** (`chats.py`) is made on the server and goes on when you open another screen. The window reads it from `/api/chats/{id}/live`. The history is in `locai.db`.
- **While an answer is being written**, only its last block is drawn again (`src/blocks.ts`), and any scroll up stops following the text (`src/useFollow.ts`).
- The model's reasoning is kept in the chat but not sent back to it.
- HTML in answers is shown as text, and images from links are not loaded.

## Images

- **mflux** (`engines/mflux.py`, `mflux_worker.py`): one process per picture, in `--low-ram` mode. The memory is free afterwards, and Cancel simply ends the process. That is why image models have no Load button.
- **Model settings** (steps, guidance, negative prompt, LoRA) are read by `tools/update_engine_support.py` from the commands of mflux itself. What a model does not have is not in the window.
- **The queue** is shared with Chat. The history is in `locai.db`, the files are in `~/Pictures/locai`. The prompt and the settings are also written into the PNG (the `parameters` field).
- **Memory**: a size over 1024×1024 adds 5 GB per megapixel to the estimate, and a LoRA adds the size of its file.
- **LoRAs** are kept with the models (`models/<author>/<model>`, those added from a file in `models/my-loras`). The kind of a file is recognized by the names of the weights in its header. A LoRA whose model is known is offered only for models of the same family.
- A LoRA is not baked into a compressed model (`--no-bake-lora`), because part of it would be lost.

## Engines

Checked against the documentation on 28 December 2026.

| Engine | Version | Note |
| --- | --- | --- |
| llama.cpp | b13368 (v1.2.0) | only `b…` tags have `macos-arm64` builds; installed by `server/tools/fetch_llama.py`, which also has the SHA-256 of the archive |
| mlx-lm | 0.32.2 | |
| mflux | 0.25.0 | needs mlx < 0.33 |
| mlx | 0.32.2 | |

### MOSS-Image SFT, 4-bit, 1024×1024

Measured on an M5 Pro with 24 GB on 28 December 2026. The process peak is `peak memory footprint` from `/usr/bin/time -l`.

| Mode | Steps | Process peak | MLX peak | Time |
| --- | --- | --- | --- | --- |
| normal (Python API) | 4 | 18.6 GB, swap grew by 6.9 GB | 13.1 GB | 22 s |
| `--low-ram` | 50 | 6.5 GB | 7.6 GB | 3 min 30 s |

The app always uses `--low-ram`: it limits the MLX cache and unloads the text encoder once the prompt is read.

Through the app, on 29 December 2026: 50 steps took 3 min 59 s, and 8 steps with the LoRA `lodestones/MOSS-Image-SFT-8-steps-dmd` took 28 s. With this LoRA the peak was 5.3 GB at 512×512, 7.4 GB at 1536×1024 and 10 GB at 1536×1536.
