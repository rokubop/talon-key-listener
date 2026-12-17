import queue
import sys
import threading
import time
import traceback
from typing import Any, Union
from talon import Module

tap = None
if sys.platform == "darwin":
    # Talon's hardened runtime won't load pyobjc's native module, so pynput
    # can't run inside Talon on macOS. Listen on Talon's own event tap instead.
    from talon import tap
    keyboard = None
    mouse = None
else:
    try:
        from pynput import keyboard, mouse
    except ImportError:
        keyboard = None
        mouse = None
        print("ERROR: talon-pynput requires pynput. See installation instructions:")
        print("       https://github.com/rokubop/talon-pynput#install-pynput")

mod = Module()

_kb_listener = None
_mouse_listener = None
_key_registry = {}       # normalized_key -> [(on_press, on_release), ...]
_combo_registry = {}     # frozenset -> [{"on_press", "on_release", "fired"}, ...]
_sequence_registry = {}  # key_str -> [{"steps", "current_step", "last_step_time", "on_press"}, ...]
_hold_state = {}

SEQUENCE_TIMEOUT = 0.3

KEY_ALIASES = {
    "super": "cmd",
    "win": "cmd",
    "windows": "cmd",
    "control": "ctrl",
    "escape": "esc",
    "return": "enter",
    "ctrl_l": "ctrl",
    "ctrl_r": "ctrl",
    "cmd_l": "cmd",
    "cmd_r": "cmd",
    "shift_l": "shift",
    "shift_r": "shift",
    "alt_l": "alt",
    "alt_r": "alt",
}

MOUSE_BUTTON_NAMES = {"mouse_left", "mouse_right", "mouse_middle"}


def _normalize(name: str) -> str:
    name = name.strip().lower()
    return KEY_ALIASES.get(name, name)


def _key_from_pynput(key) -> str | None:
    if hasattr(key, "char") and key.char is not None:
        return key.char.lower()
    elif hasattr(key, "name"):
        return _normalize(key.name)
    return None


def _button_to_str(button) -> str | None:
    if mouse is None:
        return None
    mapping = {
        mouse.Button.left: "mouse_left",
        mouse.Button.right: "mouse_right",
        mouse.Button.middle: "mouse_middle",
    }
    return mapping.get(button)


def _parse(key_str: str):
    """Returns (key, None) for single key, or (None, frozenset) for combo."""
    key_str = key_str.replace("+", "-")
    parts = [_normalize(p) for p in key_str.split("-")]
    if len(parts) == 1:
        return parts[0], None
    return None, frozenset(parts)


def _parse_full(key_str: str):
    """Parse a full key string into (single, combo, sequence).
    Only one will be non-None.
    """
    steps = key_str.strip().split()
    if len(steps) == 1:
        single, combo = _parse(steps[0])
        return single, combo, None

    parsed_steps = []
    for step in steps:
        single, combo = _parse(step)
        parsed_steps.append(combo if combo else single)
    return None, None, parsed_steps


def _is_mouse_key(name: str) -> bool:
    return name in MOUSE_BUTTON_NAMES


def _step_has_mouse(step) -> bool:
    if isinstance(step, frozenset):
        return any(_is_mouse_key(k) for k in step)
    return _is_mouse_key(step)


def _step_has_kb(step) -> bool:
    if isinstance(step, frozenset):
        return any(not _is_mouse_key(k) for k in step)
    return not _is_mouse_key(step)


def _any_mouse_registered() -> bool:
    for key in _key_registry:
        if _is_mouse_key(key) and _key_registry[key]:
            return True
    for combo_keys in _combo_registry:
        if _combo_registry[combo_keys] and any(_is_mouse_key(k) for k in combo_keys):
            return True
    for key_str, stack in _sequence_registry.items():
        if stack:
            for seq in stack:
                if any(_step_has_mouse(step) for step in seq["steps"]):
                    return True
    return False


def _any_kb_registered() -> bool:
    for key in _key_registry:
        if not _is_mouse_key(key) and _key_registry[key]:
            return True
    for combo_keys in _combo_registry:
        if _combo_registry[combo_keys] and any(not _is_mouse_key(k) for k in combo_keys):
            return True
    for key_str, stack in _sequence_registry.items():
        if stack:
            for seq in stack:
                if any(_step_has_kb(step) for step in seq["steps"]):
                    return True
    return False


def _check_sequences(key_str: str):
    now = time.monotonic()
    for key, stack in _sequence_registry.items():
        if not stack:
            continue
        seq = stack[-1]
        step_idx = seq["current_step"]

        if step_idx > 0 and (now - seq["last_step_time"]) > SEQUENCE_TIMEOUT:
            seq["current_step"] = 0
            step_idx = 0

        expected = seq["steps"][step_idx]

        if isinstance(expected, frozenset):
            matched = key_str in expected and all(
                _hold_state.get(k, False) for k in expected
            )
        else:
            matched = key_str == expected

        if matched:
            if step_idx == len(seq["steps"]) - 1:
                seq["current_step"] = 0
                seq["last_step_time"] = 0
                if seq["on_press"]:
                    _call(seq["on_press"], key_str)
            else:
                seq["current_step"] = step_idx + 1
                seq["last_step_time"] = now


def _call(fn, key_str: str):
    """A registered callback. Its error is printed, never raised: pynput stops
    its listener on an exception, and with it every other registered key."""
    try:
        fn()
    except Exception:
        print(f"talon-pynput: {key_str} callback raised")
        traceback.print_exc()


def _fire_press(key_str: str):
    was_held = _hold_state.get(key_str, False)
    _hold_state[key_str] = True

    if was_held:
        return

    if key_str in _key_registry and _key_registry[key_str]:
        on_press, _ = _key_registry[key_str][-1]
        if on_press:
            _call(on_press, key_str)

    for combo_keys, stack in _combo_registry.items():
        if not stack:
            continue
        data = stack[-1]
        if key_str in combo_keys and not data["fired"]:
            if all(_hold_state.get(k, False) for k in combo_keys):
                data["fired"] = True
                if data["on_press"]:
                    _call(data["on_press"], key_str)

    if _sequence_registry:
        _check_sequences(key_str)


def _fire_release(key_str: str):
    for combo_keys, stack in _combo_registry.items():
        if not stack:
            continue
        data = stack[-1]
        if key_str in combo_keys and data["fired"]:
            data["fired"] = False
            if data["on_release"]:
                _call(data["on_release"], key_str)

    _hold_state[key_str] = False

    if key_str in _key_registry and _key_registry[key_str]:
        _, on_release = _key_registry[key_str][-1]
        if on_release:
            _call(on_release, key_str)


def _listener_error():
    """Printed, never raised: pynput stops its listener on an exception."""
    print("talon-pynput: listener callback raised")
    traceback.print_exc()


def _on_kb_press(key):
    try:
        key_str = _key_from_pynput(key)
        if key_str is not None:
            _fire_press(key_str)
    except Exception:
        _listener_error()


def _on_kb_release(key):
    try:
        key_str = _key_from_pynput(key)
        if key_str is not None:
            _fire_release(key_str)
    except Exception:
        _listener_error()


def _on_mouse_click(x, y, button, pressed):
    try:
        key_str = _button_to_str(button)
        if key_str is None:
            return
        if pressed:
            _fire_press(key_str)
        else:
            _fire_release(key_str)
    except Exception:
        _listener_error()


# macOS: Talon's tap, listen-only (never tap.HOOK). Its callbacks run on
# Talon's cron thread, so they only queue the event for our own thread.

# Hardware key codes, independent of keyboard layout
_TAP_CODES = {105: "f13", 107: "f14", 113: "f15", 106: "f16", 64: "f17", 79: "f18", 80: "f19", 90: "f20"}

# Talon's key names where pynput's differ
_TAP_NAMES = {
    " ": "space",
    "bksp": "backspace",
    "\x7f": "delete",
    "pgup": "page_up",
    "pgdown": "page_down",
    "capslock": "caps_lock",
    "rctrl": "ctrl",
    "rshift": "shift",
    "ralt": "alt",
    "rcmd": "cmd",
}

_TAP_BUTTONS = {0: "mouse_left", 1: "mouse_right", 2: "mouse_middle"}

_tap_flags = 0
_tap_queue = None


def _tap_key_name(code: int) -> str | None:
    name = _TAP_CODES.get(code)
    if name is None:
        try:
            from talon.mac import ctrl as mac_ctrl
            name = mac_ctrl.codetokey(code)
        except Exception:
            return None
    if not name:
        return None
    name = _TAP_NAMES.get(name, name)
    return _normalize(name) if len(name) > 1 else name.lower()


def _tap_key_event(e):
    """(key_str, down) for a tap.KEY event, or None to skip it."""
    if e.repeat:
        return None
    key_str = _tap_key_name(e.code)
    if key_str is None:
        return None
    if e.down or e.up:
        return key_str, bool(e.down)
    # Modifiers arrive as flag changes, neither down nor up
    mod_flags = {"ctrl": tap.CTRL, "alt": tap.ALT, "shift": tap.SHIFT, "cmd": tap.CMD}
    if key_str not in mod_flags:
        return None
    return key_str, bool(e.flags & mod_flags[key_str])


def _tap_click_event(e):
    """(key_str, down) for a tap.MCLICK event, or None to skip it."""
    key_str = _TAP_BUTTONS.get(getattr(e, "button", None))
    if key_str is None or not (e.down or e.up):
        return None
    return key_str, bool(e.down)


def _on_tap_key(e):
    try:
        event = _tap_key_event(e)
        if event is not None and _tap_queue is not None:
            _tap_queue.put(event)
    except Exception:
        _listener_error()


def _on_tap_click(e):
    try:
        event = _tap_click_event(e)
        if event is not None and _tap_queue is not None:
            _tap_queue.put(event)
    except Exception:
        _listener_error()


def _tap_worker(events):
    while True:
        event = events.get()
        if event is None:
            return
        key_str, down = event
        try:
            if down:
                _fire_press(key_str)
            else:
                _fire_release(key_str)
        except Exception:
            _listener_error()


def _tap_start(flag, callback):
    global _tap_flags, _tap_queue
    if _tap_flags & flag:
        return
    if _tap_queue is None:
        _tap_queue = queue.SimpleQueue()
        threading.Thread(target=_tap_worker, args=(_tap_queue,), name="talon-pynput", daemon=True).start()
    tap.register(flag, callback)
    _tap_flags |= flag


def _tap_stop(flag, callback):
    global _tap_flags, _tap_queue
    if not _tap_flags & flag:
        return
    tap.unregister(flag, callback)
    _tap_flags &= ~flag
    if not _tap_flags and _tap_queue is not None:
        _tap_queue.put(None)
        _tap_queue = None


def _start_kb():
    global _kb_listener
    if tap is not None:
        _tap_start(tap.KEY, _on_tap_key)
        return
    if _kb_listener is None and keyboard is not None:
        _kb_listener = keyboard.Listener(
            on_press=_on_kb_press,
            on_release=_on_kb_release,
            daemon=True,
        )
        print("Starting pynput keyboard listener (Talon thread warning expected)")
        _kb_listener.start()


def _start_mouse():
    global _mouse_listener
    if tap is not None:
        _tap_start(tap.MCLICK, _on_tap_click)
        return
    if _mouse_listener is None and mouse is not None:
        _mouse_listener = mouse.Listener(
            on_click=_on_mouse_click,
            daemon=True,
        )
        print("Starting pynput mouse listener (Talon thread warning expected)")
        _mouse_listener.start()


def _stop_if_empty():
    global _kb_listener, _mouse_listener

    if tap is not None:
        if not _any_kb_registered() and _tap_flags & tap.KEY:
            _tap_stop(tap.KEY, _on_tap_key)
            _hold_state.clear()
        if not _any_mouse_registered() and _tap_flags & tap.MCLICK:
            _tap_stop(tap.MCLICK, _on_tap_click)
        return

    if not _any_kb_registered() and _kb_listener is not None:
        _kb_listener.stop()
        _kb_listener = None
        _hold_state.clear()
        print("Stopped pynput keyboard listener")

    if not _any_mouse_registered() and _mouse_listener is not None:
        _mouse_listener.stop()
        _mouse_listener = None
        print("Stopped pynput mouse listener")


def _cleanup_empty():
    """Remove empty stacks from registries."""
    for key in list(_key_registry):
        if not _key_registry[key]:
            del _key_registry[key]
    for key in list(_combo_registry):
        if not _combo_registry[key]:
            del _combo_registry[key]
    for key in list(_sequence_registry):
        if not _sequence_registry[key]:
            del _sequence_registry[key]


def _do_register(key_str: str, on_press=None, on_release=None):
    single, combo, sequence = _parse_full(key_str)

    if sequence:
        _sequence_registry.setdefault(key_str, []).append({
            "steps": sequence,
            "current_step": 0,
            "last_step_time": 0,
            "on_press": on_press,
        })
    elif combo:
        _combo_registry.setdefault(combo, []).append({
            "on_press": on_press,
            "on_release": on_release,
            "fired": False,
        })
    else:
        _key_registry.setdefault(single, []).append((on_press, on_release))

    if sequence:
        needs_kb = any(_step_has_kb(s) for s in sequence)
        needs_mouse = any(_step_has_mouse(s) for s in sequence)
    elif combo:
        needs_kb = any(not _is_mouse_key(k) for k in combo)
        needs_mouse = any(_is_mouse_key(k) for k in combo)
    else:
        needs_kb = not _is_mouse_key(single)
        needs_mouse = _is_mouse_key(single)

    if needs_kb:
        _start_kb()
    if needs_mouse:
        _start_mouse()


def _do_unregister(key_str: str):
    """Remove all registrations for a key."""
    single, combo, sequence = _parse_full(key_str)

    if sequence:
        _sequence_registry.pop(key_str, None)
    elif combo:
        _combo_registry.pop(combo, None)
    else:
        _key_registry.pop(single, None)
    _stop_if_empty()


def _do_unregister_last(key_str: str):
    """Remove the most recent registration for a key, restoring the previous one."""
    single, combo, sequence = _parse_full(key_str)

    if sequence:
        stack = _sequence_registry.get(key_str)
        if stack:
            stack.pop()
    elif combo:
        stack = _combo_registry.get(combo)
        if stack:
            stack.pop()
    else:
        stack = _key_registry.get(single)
        if stack:
            stack.pop()

    _cleanup_empty()
    _stop_if_empty()


@mod.action_class
class Actions:
    def pynput_register(key: Union[str, dict], on_press: callable = None, on_release: callable = None):
        """Register key(s) with the pynput listener. Pushes onto stack if key already registered.

        Single:    pynput_register("f22", press_fn, release_fn)
        Combo:     pynput_register("ctrl-super", press_fn)
        Mouse:     pynput_register("mouse_left", press_fn, release_fn)
        Mixed:     pynput_register("ctrl-mouse_left", press_fn, release_fn)
        Sequence:  pynput_register("j j", press_fn)
        Multiple:  pynput_register({"f22": (press_fn, release_fn), "f23": (press_fn,)})
        """
        if keyboard is None and tap is None:
            print("ERROR: talon-pynput requires pynput.")
            return
        if isinstance(key, dict):
            for k, cbs in key.items():
                if isinstance(cbs, (list, tuple)):
                    _do_register(
                        k,
                        cbs[0] if len(cbs) > 0 else None,
                        cbs[1] if len(cbs) > 1 else None,
                    )
                else:
                    _do_register(k, cbs)
        else:
            _do_register(key, on_press, on_release)

    def pynput_unregister(key: Union[str, list]):
        """Remove all registrations for key(s).

        Single:   pynput_unregister("f22")
        Multiple: pynput_unregister(["f22", "f23", "f24"])
        """
        if isinstance(key, (list, tuple)):
            for k in key:
                _do_unregister(k)
        else:
            _do_unregister(key)

    def pynput_unregister_last(key: Union[str, list]):
        """Remove the most recent registration for key(s), restoring the previous one.

        Single:   pynput_unregister_last("f22")
        Multiple: pynput_unregister_last(["f22", "f23", "f24"])
        """
        if isinstance(key, (list, tuple)):
            for k in key:
                _do_unregister_last(k)
        else:
            _do_unregister_last(key)

    def pynput_is_held(key: str) -> bool:
        """Check if a key, mouse button, or combo is currently held down."""
        single, combo, _ = _parse_full(key)
        if combo:
            return all(_hold_state.get(k, False) for k in combo)
        if single:
            return _hold_state.get(single, False)
        return False

    def pynput_is_active() -> bool:
        """Check if any pynput listener is running."""
        return _kb_listener is not None or _mouse_listener is not None or bool(_tap_flags)

    def pynput_backend() -> dict:
        """What listens for keys: {"ready": bool, "backend": "pynput" | "talon_tap" | "", "why": str}.
        macOS uses Talon's own key tap, since pynput can't load inside Talon there."""
        if tap is not None:
            return {"ready": True, "backend": "talon_tap", "why": ""}
        if keyboard is not None:
            return {"ready": True, "backend": "pynput", "why": ""}
        return {"ready": False, "backend": "", "why": "pynput is not installed"}
