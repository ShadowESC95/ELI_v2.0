Chat models go here.

Put any chat model in GGUF format (one .gguf file, or all parts of a split one) into this
folder, or into ELI's data folder if you installed the app:

  Windows  %LOCALAPPDATA%\ELI_v2\models
  macOS    ~/Library/Application Support/ELI_v2/models
  Linux    ~/.local/share/ELI_v2/models

ELI finds it by itself: pick it in the start-up window or under Settings > Model. A vision
model needs its mmproj file beside it. ELI_MODELS_DIR points ELI at another folder.

ELI can fetch a model that fits your graphics memory: the start-up window offers it, or run
  python -m eli.core.model_download --auto

Each model has its own licence: MODEL_LICENSES.md, in this folder.
