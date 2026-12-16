import collections
import time
from typing import Any, Union
from talon import Module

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
    "alt_gr": "alt_r",
    # Talon's key names
    "minus": "-",
    "plus": "+",
    "pageup": "page_up",
    "pagedown": "page_down",
    "printscr": "print_screen",
    "play_pause": "media_play_pause",
    "volup": "media_volume_up",
    "voldown": "media_volume_down",
    "mute": "media_volume_mute",
}

# A sided modifier fires its own name and the generic one
_SIDE_TO_GENERIC = {
    "shift_l": "shift", "shift_r": "shift",
    "ctrl_l": "ctrl", "ctrl_r": "ctrl",
    "alt_l": "alt", "alt_r": "alt",
    "cmd_l": "cmd", "cmd_r": "cmd",
}
_GENERIC_TO_SIDES = {
    "shift": ("shift_l", "shift_r"),
    "ctrl": ("ctrl_l", "ctrl_r"),
    "alt": ("alt_l", "alt_r"),
    "cmd": ("cmd_l", "cmd_r"),
}
# pynput's generic modifier members carry the left key's code, except on Windows
_GENERIC_TO_LEFT = {"shift": "shift_l", "ctrl": "ctrl_l", "alt": "alt_l", "cmd": "cmd_l"}

MOUSE_BUTTON_NAMES = {
    "mouse_left", "mouse_right", "mouse_middle", "mouse_back", "mouse_forward",
    *(f"mouse_button{n}" for n in range(10, 31)),
}

# pynput button name -> ours. x1/x2 on Windows, button8+ on Linux.
_BUTTONS = {
    "left": "mouse_left",
    "right": "mouse_right",
    "middle": "mouse_middle",
    "x1": "mouse_back",
    "x2": "mouse_forward",
    "button8": "mouse_back",
    "button9": "mouse_forward",
    **{f"button{n}": f"mouse_button{n}" for n in range(10, 31)},
}

# Windows virtual-key codes named before pynput's own name or character
_WIN_VK_NAMES = {
    **{0x60 + n: f"keypad_{n}" for n in range(10)},
    0x6A: "keypad_multiply",
    0x6B: "keypad_plus",
    0x6C: "keypad_separator",
    0x6D: "keypad_minus",
    0x6E: "keypad_decimal",
    0x6F: "keypad_divide",
    0x0C: "keypad_clear",
    0xA0: "shift_l", 0xA1: "shift_r",
    0xA2: "ctrl_l", 0xA3: "ctrl_r",
    0xA4: "alt_l", 0xA5: "alt_r",
    0x5B: "cmd_l", 0x5C: "cmd_r",
    0x5F: "sleep",
    0xA6: "browser_back",
    0xA7: "browser_forward",
    0xA8: "browser_refresh",
    0xA9: "browser_stop",
    0xAA: "browser_search",
    0xAB: "browser_favorites",
    0xAC: "browser_home",
    0xB4: "launch_mail",
    0xB5: "launch_media",
    0xB6: "launch_app1",
    0xB7: "launch_app2",
}
# With NumLock off, a numpad key sends the navigation key's code, without the
# extended flag the navigation cluster's own keys carry
_WIN_NUMPAD_NAV = {
    0x2D: "keypad_0", 0x23: "keypad_1", 0x28: "keypad_2", 0x22: "keypad_3",
    0x25: "keypad_4", 0x0C: "keypad_5", 0x27: "keypad_6", 0x24: "keypad_7",
    0x26: "keypad_8", 0x21: "keypad_9", 0x2E: "keypad_decimal",
}
# Codes that type a character. pynput looks a character up by scan code, so
# other codes can come back with another key's (launch_app2 as "f").
_WIN_CHAR_VKS = {
    *range(0x30, 0x3A), *range(0x41, 0x5B), *range(0x92, 0x97),
    *range(0xBA, 0xC3), *range(0xDB, 0xE0), *range(0xE1, 0xE5),
}
_WIN_VK_RETURN = 0x0D
_WIN_VK_PACKET = 0xE7
_LLKHF_EXTENDED = 0x01
_LLKHF_INJECTED = 0x10 | 0x02

# macOS key codes pynput reports as characters or bare codes
_MAC_VK_NAMES = {
    0x52: "keypad_0", 0x53: "keypad_1", 0x54: "keypad_2", 0x55: "keypad_3",
    0x56: "keypad_4", 0x57: "keypad_5", 0x58: "keypad_6", 0x59: "keypad_7",
    0x5B: "keypad_8", 0x5C: "keypad_9",
    0x41: "keypad_decimal",
    0x43: "keypad_multiply",
    0x45: "keypad_plus",
    0x47: "keypad_clear",
    0x4B: "keypad_divide",
    0x4C: "keypad_enter",
    0x4E: "keypad_minus",
    0x51: "keypad_equals",
    0x5F: "keypad_separator",
    0x48: "media_volume_up",
    0x49: "media_volume_down",
    0x4A: "media_volume_mute",
    0x72: "insert",
}

# X keysyms pynput turns into plain digits and arrows, or drops
_XORG_KEYSYM_NAMES = {
    **{0xFFB0 + n: f"keypad_{n}" for n in range(10)},
    0xFF9E: "keypad_0", 0xFF9C: "keypad_1", 0xFF99: "keypad_2", 0xFF9B: "keypad_3",
    0xFF96: "keypad_4", 0xFF9D: "keypad_5", 0xFF98: "keypad_6", 0xFF95: "keypad_7",
    0xFF97: "keypad_8", 0xFF9A: "keypad_9",
    0xFF9F: "keypad_decimal", 0xFFAE: "keypad_decimal",
    0xFFAA: "keypad_multiply",
    0xFFAB: "keypad_plus",
    0xFFAC: "keypad_separator",
    0xFFAD: "keypad_minus",
    0xFFAF: "keypad_divide",
    0xFF8D: "keypad_enter",
    0xFFBD: "keypad_equals",
    **{0xFFBE + n - 1: f"f{n}" for n in range(21, 36)},
    0xFE03: "alt_r",  # ISO_Level3_Shift
    0x1008FF15: "media_stop",
    0x1008FF31: "media_pause",
    0x1008FF2C: "media_eject",
    0x1008FF2F: "sleep",
    0x1008FF26: "browser_back",
    0x1008FF27: "browser_forward",
    0x1008FF29: "browser_refresh",
    0x1008FF28: "browser_stop",
    0x1008FF1B: "browser_search",
    0x1008FF30: "browser_favorites",
    0x1008FF18: "browser_home",
    0x1008FF19: "launch_mail",
    0x1008FF32: "launch_media",
    0x1008FF33: "launch_app1",
    0x1008FF1D: "launch_app2",
}
# evdev keycodes of F13-F24, which default X keymaps give other symbols
_XORG_F13_KEYCODE = 191
_XORG_F24_KEYCODE = 202


def _backend(module) -> str | None:
    """pynput backend in use: win32, darwin, xorg or uinput."""
    try:
        return module.Listener.__module__.rsplit("._", 1)[-1]
    except Exception:
        return None


_KB_BACKEND = _backend(keyboard)
_MOUSE_BACKEND = _backend(mouse)

_win_events = collections.deque()  # (vk, flags) per hook event, not yet named
_mac_other_button = [None]         # button number of the mouse event being handled
_xorg_symbols = None               # (KEYSYMS, SYMBOLS, DEAD_KEYS) from pynput

_mac_keycode_to_string = None
if _KB_BACKEND == "darwin":
    try:
        from pynput._util.darwin import keycode_to_string as _mac_keycode_to_string
    except Exception:
        pass


def _normalize(name: str) -> str:
    name = name.strip().lower()
    return KEY_ALIASES.get(name, name)


def _printable(char) -> bool:
    return isinstance(char, str) and len(char) == 1 and char.isprintable()


def _is_key_member(key) -> bool:
    return keyboard is not None and isinstance(key, keyboard.Key)


def _member_name(key) -> str:
    name = KEY_ALIASES.get(key.name, key.name)
    if _KB_BACKEND != "win32":
        name = _GENERIC_TO_LEFT.get(name, name)
    return name


def _base_char(key) -> str | None:
    """The key's character with no modifiers, so shift+1 is "1" and ctrl+a is "a"."""
    char = None
    if _KB_BACKEND == "win32" and _kb_listener is not None:
        try:
            char = _kb_listener.canonical(key).char
        except Exception:
            char = None
    elif _KB_BACKEND == "darwin" and _mac_keycode_to_string is not None and key.vk is not None:
        context = getattr(_kb_listener, "_context", None)
        if context is not None:
            try:
                char = _mac_keycode_to_string(context, key.vk)
            except Exception:
                char = None
    if not _printable(char):
        char = key.char
    return char.lower() if _printable(char) else None


def _win_key_name(key, info) -> str | None:
    if info is not None:
        vk, flags = info
    else:
        vk = key.value.vk if _is_key_member(key) else getattr(key, "vk", None)
        flags = 0
    if vk == _WIN_VK_RETURN and flags & _LLKHF_EXTENDED:
        return "keypad_enter"
    if info is not None and not flags & (_LLKHF_EXTENDED | _LLKHF_INJECTED):
        name = _WIN_NUMPAD_NAV.get(vk)
        if name:
            return name
    name = _WIN_VK_NAMES.get(vk)
    if name:
        return name
    if _is_key_member(key):
        return _member_name(key)
    if key is None or key.vk is None or key.vk in _WIN_CHAR_VKS:
        char = _base_char(key) if key is not None else None
        if char:
            return char
    if vk is None or vk == _WIN_VK_PACKET:
        return None
    return f"vk_{vk}"


def _key_name(key, info=None) -> str | None:
    if isinstance(key, str):
        return key
    if _KB_BACKEND == "win32":
        return _win_key_name(key, info)
    if key is None:
        return None
    if _is_key_member(key):
        return _member_name(key)
    if _KB_BACKEND == "darwin":
        name = _MAC_VK_NAMES.get(key.vk)
        if name:
            return name
    char = _base_char(key)
    if char:
        return char
    if _KB_BACKEND == "xorg":
        name = _XORG_KEYSYM_NAMES.get(key.vk)
        if name:
            return name
    return f"vk_{key.vk}" if key.vk is not None else None


def _key_names(key, info=None) -> tuple:
    """Names a key event fires: ("ctrl", "ctrl_r") for a sided modifier, else one."""
    try:
        name = _key_name(key, info)
    except Exception:
        name = None
    if name is None:
        return ()
    generic = _SIDE_TO_GENERIC.get(name)
    return (generic, name) if generic else (name,)


def _win_event_info(key):
    """The hook's (vk, flags) for this event, if still in step with pynput."""
    if not _win_events:
        return None
    info = _win_events.popleft()
    if key is None:
        return info
    vk = key.value.vk if _is_key_member(key) else getattr(key, "vk", None)
    if vk == info[0] or (vk is None and info[0] == _WIN_VK_PACKET):
        return info
    _win_events.clear()
    return None


def _win32_event_filter(msg, data):
    """Runs in Windows' keyboard hook before pynput queues the event, to keep
    the flags pynput drops. Must never raise: pynput stops on an error."""
    try:
        if len(_win_events) > 256:
            _win_events.clear()
        _win_events.append((data.vkCode, data.flags))
    except Exception:
        pass
    return True


def _xorg_key(keysym, keycode, key, special):
    """Name an X key from its code's unshifted symbol, or return pynput's key."""
    name = _XORG_KEYSYM_NAMES.get(keysym)
    if name:
        return name
    if keysym in special:
        return special[keysym]
    if _XORG_F13_KEYCODE <= keycode <= _XORG_F24_KEYCODE:
        return f"f{keycode - _XORG_F13_KEYCODE + 13}"
    if _xorg_symbols is not None:
        keysyms, symbols, dead_keys = _xorg_symbols
        symbol = keysyms.get(keysym)
        if symbol in symbols:
            char = symbols[symbol][1]
            char = dead_keys.get(char, char)
            if _printable(char):
                return char.lower()
    if not _is_key_member(key) and getattr(key, "char", None) is None:
        return f"vk_{keycode}"
    return key


def _patch_xorg_keyboard(listener):
    """pynput's Xorg backend names a key by its shifted symbol, turns numpad keys
    into digits and arrows, and drops F21+. Wrap its event conversion."""
    global _xorg_symbols
    try:
        from pynput._util.xorg_keysyms import DEAD_KEYS, KEYSYMS, SYMBOLS
        _xorg_symbols = (KEYSYMS, SYMBOLS, DEAD_KEYS)
        original = listener._event_to_key
        special = listener._SPECIAL_KEYS
    except Exception:
        return

    def event_to_key(display, event):
        key = original(display, event)
        try:
            keysym = display.keycode_to_keysym(event.detail, 0)
            return _xorg_key(keysym, event.detail, key, special)
        except Exception:
            return key

    listener._event_to_key = event_to_key


def _patch_darwin_mouse(listener):
    """pynput's macOS backend reports every extra button as middle. Keep the
    button number so _button_to_str can tell them apart."""
    try:
        from Quartz import (
            CGEventGetIntegerValueField,
            kCGEventOtherMouseDown,
            kCGEventOtherMouseUp,
            kCGMouseEventButtonNumber,
        )
        original = listener._handle_message
    except Exception:
        return

    def handle_message(proxy, event_type, event, refcon, injected):
        number = None
        if event_type in (kCGEventOtherMouseDown, kCGEventOtherMouseUp):
            try:
                number = CGEventGetIntegerValueField(event, kCGMouseEventButtonNumber)
            except Exception:
                number = None
        _mac_other_button[0] = number
        return original(proxy, event_type, event, refcon, injected)

    listener._handle_message = handle_message


def _button_to_str(button) -> str | None:
    name = _BUTTONS.get(getattr(button, "name", None))
    if name == "mouse_middle" and _MOUSE_BACKEND == "darwin":
        # macOS numbers buttons from 0: 2 middle, 3 back, 4 forward
        number = _mac_other_button[0]
        if number == 3:
            return "mouse_back"
        if number == 4:
            return "mouse_forward"
        if number is not None and 5 <= number <= 25:
            return f"mouse_button{number + 5}"
    return name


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
                    seq["on_press"]()
            else:
                seq["current_step"] = step_idx + 1
                seq["last_step_time"] = now


def _fire_press(key_str: str):
    was_held = _hold_state.get(key_str, False)
    _hold_state[key_str] = True

    if was_held:
        return

    if key_str in _key_registry and _key_registry[key_str]:
        on_press, _ = _key_registry[key_str][-1]
        if on_press:
            on_press()

    for combo_keys, stack in _combo_registry.items():
        if not stack:
            continue
        data = stack[-1]
        if key_str in combo_keys and not data["fired"]:
            if all(_hold_state.get(k, False) for k in combo_keys):
                data["fired"] = True
                if data["on_press"]:
                    data["on_press"]()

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
                data["on_release"]()

    _hold_state[key_str] = False

    if key_str in _key_registry and _key_registry[key_str]:
        _, on_release = _key_registry[key_str][-1]
        if on_release:
            on_release()


def _event_names(key) -> tuple:
    info = _win_event_info(key) if _KB_BACKEND == "win32" else None
    return _key_names(key, info)


def _release_names(names: tuple):
    for name in reversed(names):
        sides = _GENERIC_TO_SIDES.get(name)
        if sides and any(_hold_state.get(side, False) for side in sides):
            continue
        _fire_release(name)


def _on_kb_press(key):
    names = _event_names(key)
    # macOS sends a modifier's release as a press while the other side is held
    if _KB_BACKEND == "darwin" and names and names[-1] in _SIDE_TO_GENERIC \
            and _hold_state.get(names[-1], False):
        _release_names(names)
        return
    for name in names:
        _fire_press(name)


def _on_kb_release(key):
    _release_names(_event_names(key))


def _on_mouse_click(x, y, button, pressed):
    key_str = _button_to_str(button)
    if key_str is None:
        return
    if pressed:
        _fire_press(key_str)
    else:
        _fire_release(key_str)


def _start_kb():
    global _kb_listener
    if _kb_listener is None and keyboard is not None:
        _win_events.clear()
        _kb_listener = keyboard.Listener(
            on_press=_on_kb_press,
            on_release=_on_kb_release,
            daemon=True,
            win32_event_filter=_win32_event_filter,
        )
        if _KB_BACKEND == "xorg":
            _patch_xorg_keyboard(_kb_listener)
        print("Starting pynput keyboard listener (Talon thread warning expected)")
        _kb_listener.start()


def _start_mouse():
    global _mouse_listener
    if _mouse_listener is None and mouse is not None:
        _mouse_listener = mouse.Listener(
            on_click=_on_mouse_click,
            daemon=True,
        )
        if _MOUSE_BACKEND == "darwin":
            _patch_darwin_mouse(_mouse_listener)
        print("Starting pynput mouse listener (Talon thread warning expected)")
        _mouse_listener.start()


def _stop_if_empty():
    global _kb_listener, _mouse_listener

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
        if keyboard is None:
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
        return _kb_listener is not None or _mouse_listener is not None
