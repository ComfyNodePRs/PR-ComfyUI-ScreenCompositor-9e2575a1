# ComfyUI-ScreenCompositor

A ComfyUI node that puts your screen recording on the green phone, laptop or TV screen in a video. It calls the Screen Compositor API with your own key. The work runs on Screen Compositor, not on your machine.

## Install

Copy or clone this folder into `ComfyUI/custom_nodes/ComfyUI-ScreenCompositor` and restart ComfyUI. No extra packages are needed.

The node is under **Screen Compositor > Screen Compositor: Replace Screen**.

## API key

Open an account at https://screencompositor.app/login and make a key in the dashboard at https://screencompositor.app/app. A new account starts with $1.50 of credit.

Best: set the key in the `SC_API_KEY` environment variable before you start ComfyUI and leave the node's `api_key` field empty. A key typed into the field is saved inside the workflow, including workflows embedded in saved images, so do not share those.

## Cost

Each run is billed to your Screen Compositor account at $0.10 per started second of finished video. Failed and cancelled jobs cost nothing. Current prices are in the docs. ComfyUI reruns the node only when an input or one of the files changes.

## Inputs

- `shot_path`: path to the shot, a video with a green screen in it. Up to 60 seconds. One screen per frame.
- `recording_path`: path to what goes on the screen, a video or an image.
- `api_key`: your key, or empty to use `SC_API_KEY`.
- `focus_match`: 0 to 1, default 1. How much of the softness measured on the filmed screen is put on your app. 1 puts all of it, 0 adds none, so lower keeps the app sharper. The price is the same.
- `loop_insert`: loop the recording if it is shorter than the shot. If off, it holds its last frame.
- `insert_start_s`: start the recording at this second.

## Outputs

- `composite_path`: path of the finished shot (H.264, with the shot's audio), saved in ComfyUI's output folder under `screen_compositor/`.
- `notes`: the job's warnings and notes, one per line. They say where the track was less certain and how sharp the result can be.

Videos are passed as file paths (STRING). The ComfyUI docs do not yet describe a VIDEO type for custom nodes, so this node does not use one.

## How long it takes

A 5-second 1080p shot took under a minute when last measured; 8 to 14 second shots took 1.5 to 6.5 minutes. The node waits up to 60 minutes. If it is still not done, or you press Cancel in ComfyUI, the job is cancelled and not charged.

## Tips

A small or soft screen in the shot gives a soft result. Shoot 1080p or larger and keep the screen in focus.

## Tests

From this folder: `python -m unittest discover -s tests`. HTTP is mocked; nothing is sent to the API.

## Docs

https://screencompositor.app/docs

## Licence

MIT, for the code in this folder. The Screen Compositor service it calls is a paid service with its own terms: https://screencompositor.app/terms
