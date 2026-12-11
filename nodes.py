"""ComfyUI node: Screen Compositor: Replace Screen (V1 node API)."""
import os

try:
    from .client import ScreenCompositorError, run_composite
except ImportError:  # loaded outside a package, for example in tests
    from client import ScreenCompositorError, run_composite


def _output_dir():
    try:
        import folder_paths  # provided by ComfyUI
        base = folder_paths.get_output_directory()
    except Exception:
        base = os.path.join(os.getcwd(), "output")
    return os.path.join(base, "screen_compositor")


def _interrupted():
    """True when the user pressed Cancel in ComfyUI. False outside ComfyUI."""
    try:
        import comfy.model_management as mm
        return bool(mm.processing_interrupted())
    except Exception:
        return False


class ScreenCompositorReplaceScreen:
    CATEGORY = "Screen Compositor"
    FUNCTION = "run"
    OUTPUT_NODE = True
    RETURN_TYPES = ("STRING", "STRING")
    RETURN_NAMES = ("composite_path", "notes")
    DESCRIPTION = ("Puts a screen recording on the green phone, laptop or TV screen in a video, using the "
                   "Screen Compositor API. Each run is billed to your Screen Compositor account.")

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "shot_path": ("STRING", {"default": "", "tooltip": "Path to the shot: a video with a green screen in it, up to 60 s."}),
                "recording_path": ("STRING", {"default": "", "tooltip": "Path to what goes on the screen: a video or an image."}),
                "api_key": ("STRING", {"default": "", "tooltip": "Leave empty to use the SC_API_KEY environment variable. "
                                       "A key typed here is saved inside the workflow file."}),
                "focus_match": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 1.0, "step": 0.05,
                                          "tooltip": "How much of the filmed screen's softness is put on the app. 1 all, 0 none."}),
                "loop_insert": ("BOOLEAN", {"default": False, "tooltip": "Loop the recording if it is shorter than the shot."}),
                "insert_start_s": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 3600.0, "step": 0.1,
                                             "tooltip": "Start the recording at this second."}),
            }
        }

    @classmethod
    def IS_CHANGED(cls, shot_path, recording_path, api_key, focus_match, loop_insert, insert_start_s):
        # Rerun when a file changes on disk, not only when the path text changes. The key is not part of it.
        parts = []
        for p in (shot_path, recording_path):
            try:
                st = os.stat(p)
                parts.append(f"{p}:{st.st_size}:{st.st_mtime_ns}")
            except OSError:
                parts.append(f"{p}:missing")
        return "|".join(parts + [str(focus_match), str(loop_insert), str(insert_start_s)])

    def run(self, shot_path, recording_path, api_key, focus_match, loop_insert, insert_start_s):
        key = (api_key or "").strip() or os.environ.get("SC_API_KEY", "").strip()
        try:
            path, job, messages = run_composite(
                key, shot_path.strip(), recording_path.strip(), _output_dir(),
                insert_start_s=insert_start_s, loop_insert=loop_insert, focus_match=focus_match,
                should_stop=_interrupted)
        except ScreenCompositorError as e:
            raise RuntimeError(f"Screen Compositor: {e}") from None
        print(f"[Screen Compositor] job {job.get('id')} done: {job.get('seconds')} s, "
              f"{job.get('cost_cents')} cents. Saved {path}")
        return (path, "\n".join(messages))


NODE_CLASS_MAPPINGS = {"ScreenCompositorReplaceScreen": ScreenCompositorReplaceScreen}
NODE_DISPLAY_NAME_MAPPINGS = {"ScreenCompositorReplaceScreen": "Screen Compositor: Replace Screen"}
