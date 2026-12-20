![Version](https://img.shields.io/badge/version-0.3.0-blue)
![Status](https://img.shields.io/badge/status-preview-orange)

# talon-key-listener

![Preview](preview.svg)

Key listener for Talon. Register any key, combo, or sequence to trigger callbacks on a separate thread, so voice commands won't interrupt your input.

## Installation

Clone into your [Talon](https://talonvoice.com/) user directory:

```sh
# Mac/Linux
cd ~/.talon/user

# Windows
cd ~/AppData/Roaming/talon/user

git clone https://github.com/rokubop/talon-key-listener
```

### Windows & Linux

Requires [pynput](https://pypi.org/project/pynput/). Install it with Talon's pip:

```sh
# Windows
~/AppData/Roaming/talon/venv/[VERSION]/Scripts/pip.bat install pynput

# Linux
~/.talon/bin/pip install pynput
```

### macOS

No other dependencies. Uses `talon.tap`.

- Keys not registering? Give Talon Accessibility and Input Monitoring in System Settings > Privacy & Security

## Usage

```py
# Single key
actions.user.key_listener_register("f13", on_press, on_release)
actions.user.key_listener_register("f13", on_press)          # press only
actions.user.key_listener_register("f13", None, on_release)  # release only

# Combo (held together)
actions.user.key_listener_register("ctrl-super", on_press)

# Mouse button
actions.user.key_listener_register("mouse_left", on_press, on_release)
actions.user.key_listener_register("ctrl-mouse_left", on_press)

# Sequence (in order, within 300ms)
actions.user.key_listener_register("j j", on_press)
actions.user.key_listener_register("ctrl-space c", on_press)

# Several at once
actions.user.key_listener_register({
    "f13": (on_press, on_release),
    "f14": (on_press,),
})

# Registrations stack. unregister_last gives the key back to whatever had it
actions.user.key_listener_unregister_last("f13")
actions.user.key_listener_unregister_last(["f13", "f14"])

# Remove every registration for a key
actions.user.key_listener_unregister("f13")

# Query
actions.user.key_listener_is_held("f13")
actions.user.key_listener_is_held("ctrl-super")  # True if both held
actions.user.key_listener_is_active()            # any listener running
actions.user.key_listener_backend()              # see Backend
```

## Backend

`key_listener_backend()` says what's listening for keys and whether it can:

```py
actions.user.key_listener_backend()

# macOS
{"ready": True, "backend": "talon_tap", "why": ""}

# Windows & Linux
{"ready": True, "backend": "pynput", "why": ""}

# Windows & Linux, pynput not installed
{"ready": False, "backend": "", "why": "pynput is not installed"}
```

Check `ready` before registering if you want to show a setup hint, like "install pynput" on a pedal settings page. On macOS `ready` doesn't check Talon's Accessibility permission.

## Example: pedals for a game

```py
PEDAL_LEFT = "f13"
PEDAL_RIGHT = "f15"

def on_game_start():
    actions.user.key_listener_register({
        PEDAL_LEFT: (lambda: actions.key("shift:down"), lambda: actions.key("shift:up")),
        PEDAL_RIGHT: (lambda: actions.key("space:down"), lambda: actions.key("space:up")),
    })

def on_game_stop():
    actions.user.key_listener_unregister_last([PEDAL_LEFT, PEDAL_RIGHT])
```

## Why not `key()`?

When using `key(f13): ...` in a `.talon` file, taps work fine, but holds don't on Windows: the held key releases and presses again whenever a voice command presses a key ([talon#684](https://github.com/talonvoice/talon/issues/684)). This listener doesn't have that problem.

`key()` also swallows the key. This only listens, so the app still gets it.

## Keys

**Characters:** any single character: `a`, `1`, `*`, `/`

**Function keys:** `f1`-`f24`. macOS has no F21-F24

**Modifiers:** `shift`, `ctrl`, `alt`, `cmd`, `alt_gr`

**Navigation:** `up`, `down`, `left`, `right`, `home`, `end`, `page_up`, `page_down`

**Editing:** `backspace`, `delete`, `insert`, `tab`, `enter`, `space`, `esc`

**Lock keys:** `caps_lock`, `num_lock`, `scroll_lock`

**System:** `pause`, `print_screen`, `menu`

**Media:** `media_play_pause`, `media_volume_up`, `media_volume_down`, `media_volume_mute`, `media_next`, `media_previous`

**Mouse:** `mouse_left`, `mouse_right`, `mouse_middle`

**Combos:** `"ctrl-super"`, keys held together, same as Talon's `key()`. `"ctrl+super"` works too.

**Sequences:** `"j j"`, keys in order within 300ms.

**Aliases:** `super`, `win` and `windows` are `cmd`, `control` is `ctrl`, `escape` is `esc`, `return` is `enter`. Left/right variants (`ctrl_l`, `shift_r`) count as their base (`ctrl`, `shift`).

## Good to know

- `WARNING User script started a thread` in the log is expected. The listener runs on its own thread
- Listening starts on the first register and stops when nothing is registered
- macOS: the listener also hears keys Talon presses. Don't register a key your callbacks press

## Actions

```
user.key_listener_register         Register key(s) with callbacks
user.key_listener_unregister       Remove all registrations for key(s)
user.key_listener_unregister_last  Remove the most recent registration
user.key_listener_is_held          Is a key or combo held
user.key_listener_is_active        Is any listener running
user.key_listener_backend          Which backend, and is it ready
user.key_listener_version          Version as (major, minor, patch)
user.key_listener_tests            Run tests in the Talon REPL
```

## More Talon packages

Check out my other Talon packages for UI, mouse control, input mapping, and more at [talon-hub-roku](https://github.com/rokubop/talon-hub-roku).
