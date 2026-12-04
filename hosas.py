#!/usr/bin/env python3
#
# Persistent 8-axis uinput joystick, Linux / Python 3.11+ / python-evdev
#
# This script creates a single virtual joystick device which combines the inputs
# from 2 Thrustmaster T16000-M joysticks and a Thrustmaster T-Rudder pedals
# device.
#
# Left T16000-M:
# - Strafe x/y
# - Roll
# - Limiter (throttle)
#
# Right T16000-M:
# - Pitch
# - Yaw
# - Twist axis exposed but currently unused
#
# Pedals:
# - Strafe forward/back on the rudder axis
#
# Output:
#
# HOSAS Virtual Flight Controller
# - 8 axes
# - 32 buttons
# - 2 hats
# - Modifier button (mapped to left stick trigger) = right control key via a
#   virtual keyboard
#
# | Physical control     | Virtual evdev axis | Star Citizen binding |
# |----------------------|--------------------|----------------------|
# | Left stick X         | ABS_X              | Strafe left/right    |
# | Left stick Y         | ABS_Y              | Strafe up/down       |
# | Pedal rudder         | ABS_Z              | Strafe forward/back  |
# | Right stick X        | ABS_RX             | Yaw                  |
# | Right stick Y        | ABS_RY             | Pitch                |
# | Left stick twist     | ABS_RZ             | Roll                 |
# | Left throttle slider | ABS_THROTTLE       | Speed Limiter (Abs)  |
# | Right stick twist    | ABS_RUDDER         | <unused>             |

import argparse, asyncio, logging, signal, tomllib
from dataclasses import dataclass
from pathlib import Path
from evdev import AbsInfo, InputDevice, UInput, ecodes as e
from calibration import Axis, LIMIT, DEFAULT_DEADZONE, DEFAULT_EXPONENT
from calibration import DEFAULT_INVERT, DEFAULT_END_DEADZONE

LOG = logging.getLogger("hosas")
ROLES = ("left", "right", "pedals")
STICKS = ROLES[:2]
NAME = "HOSAS Virtual Flight Controller"

# Local virtual identity
IDENTITY = dict(vendor = 0x0001, product = 0x484f, version = 1,
                bustype = e.BUS_VIRTUAL)

OUTPUTS = dict(
    strafe_x = e.ABS_X,
    strafe_y = e.ABS_Y,
    strafe_z = e.ABS_Z,
    yaw = e.ABS_RX,
    pitch = e.ABS_RY,
    roll = e.ABS_RZ,
    limiter = e.ABS_THROTTLE,
    spare = e.ABS_RUDDER)

HATS = dict(
    left = (e.ABS_HAT0X, e.ABS_HAT0Y),
    right = (e.ABS_HAT1X, e.ABS_HAT1Y))

HAT_IN = (e.ABS_HAT0X, e.ABS_HAT0Y)
_r = lambda x: tuple(range(x, x + 16))
VIRTUAL_BUTTONS = _r(e.BTN_TRIGGER) + _r(e.BTN_TRIGGER_HAPPY1)

TUNING = {
    "minimum",
    "maximum",
    "center",
    "deadzone",
    "exponent",
    "invert",
    "end_deadzone"
}

# On a missing limiter device, request minimum axis output, not full speed.
# The game may retain its own limiter setting or have the limiter disabled.
IDLE = {code: (-LIMIT if name == "limiter" else 0) for name, code in OUTPUTS.items()}

KEY_ROLE = "role"

@dataclass(frozen = True)
class Device:
    path: str
    role: str
    vendor: int | None
    product: int | None

@dataclass(frozen = True)
class ProposedAxis:
    name: str
    role: str
    source: int
    minimum: float | None
    maximum: float | None
    center: float | None
    deadzone: float | None
    end_deadzone: float | None
    exponent: float | None
    invert: bool | None

@dataclass(frozen = True)
class Modifier:
    role: str
    button: int
    key: int
    enabled: bool

@dataclass(frozen = True)
class Button:
    role: str
    codes: list[int]

@dataclass(frozen = True)
class Config:
    devices: list[Device]
    axes: list[ProposedAxis]
    modifier: Modifier
    buttons: list[Button]

def code(value, prefix):
    if isinstance(value, str) and value.startswith(prefix):
        value = e.ecodes.get(value)

    # Linux HID joysticks can use unnamed numeric BTN codes (e.g. 0x12c). We
    # accept those too - actual physical capabilities are checked on open.
    if prefix == "ABS_":
        low, high = (0, e.ABS_MAX)
    elif prefix == "BTN_":
        low, high = (e.BTN_MISC, e.KEY_MAX)
    else:
        low, high = (0, e.KEY_MAX)

    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{value} is not a valid {prefix} code")

    return value

def parse_modifier(m: dict, buttons: list[Button]) -> Modifier:
    if set(m) != {KEY_ROLE, "button", "key", "enabled"}:
        raise ValueError(f"Modifier must have exactly role, button, key, enabled")

    if type(m["enabled"]) is not bool:
        raise ValueError("Modifier enabled must be a boolean")

    if m[KEY_ROLE] not in STICKS:
        raise ValueError(f"Modifier role must be one of {STICKS}")

    button = code(m["button"], "BTN_")

    b = next((b for b in buttons if b.role == m[KEY_ROLE]), None)
    if b is not None and button not in b.codes:
        raise ValueError("Modifier must refer to one configured stick button")

    key = code(m["key"], "KEY_")

    if key not in (e.KEY_LEFTALT, e.KEY_RIGHTALT,
                   e.KEY_LEFTSHIFT, e.KEY_RIGHTSHIFT,
                   e.KEY_LEFTCTRL, e.KEY_RIGHTCTRL,
                   e.KEY_LEFTMETA, e.KEY_RIGHTMETA):
        raise ValueError("Modifier key must be Alt, Shift, Ctrl, or Meta")

    return Modifier(
        role=m[KEY_ROLE],
        button=button,
        key=key,
        enabled=m["enabled"]
    )

def parse_device(role: str, dev: dict) -> Device:
    KEY_PATH = "path"
    KEY_VENDOR = "vendor"
    KEY_PRODUCT = "product"

    _keys = {KEY_PATH, KEY_VENDOR, KEY_PRODUCT}
    if set(dev) - _keys:
        raise ValueError(f"Unexpected keys in {role} device config: {set(dev) - _keys}")

    p = dev[KEY_PATH]
    if not isinstance(p, str) or not p.startswith("/dev/input/"):
        raise ValueError(f"{role}: set a real /dev/input/ device path")

    path = str(Path(p).resolve())

    vendor = dev.get(KEY_VENDOR)
    if vendor is not None and (type(vendor) is not int or not 0 <= vendor <= 65535):
        raise ValueError(f"{role}: bad vendor value: {vendor}")

    product = dev.get(KEY_PRODUCT)
    if product is not None and (type(product) is not int or not 0 <= product <= 65535):
        raise ValueError(f"{role}: bad product value: {product}")

    return Device(path=path, vendor=vendor, product=product, role=role)

def parse_axis(name: str, a: dict) -> ProposedAxis:
    KEY_SOURCE = "source"
    VALID_KEYS = {KEY_ROLE, KEY_SOURCE} | TUNING
    if set(a) - VALID_KEYS:
        raise ValueError(f"Unexpected keys in {name} axis config: {set(a) - VALID_KEYS}")

    if a[KEY_ROLE] not in ROLES:
        raise ValueError(f"{name}: invalid role (must be one of {ROLES} but is '{a[KEY_ROLE]}')")

    src = code(a[KEY_SOURCE], "ABS_")
    if src in HAT_IN:
        raise ValueError(f"{name}: source {src} is a hat axis, which is not allowed")

    if name == "limiter" and "center" in a:
        raise ValueError(f"{name}: limiter axis cannot have a center value")

    # Validate independent axis settings.
    low = a.get("minimum", -1)
    high = a.get("maximum", 1)
    for k in ("minimum", "maximum", "center"):
        if k in a and type(a[k]) is not int:
            raise ValueError(f"{name}: {k} must be an integer")

    # Use provisional bounds around explicitly provided values. Full
    # validation against advertised hardware doesn't happen until the device
    # is opened when compiling the axis.
    if "minimum" not in a:
        low = min(-1, high - 2, a.get("center", high - 1) - 1)
    if "maximum" not in a:
        high = max(1, low + 2, a.get("center", low + 1) + 1)

    c = None if name == "limiter" else a.get("center", (low + high) / 2)

    # Ignore return value - we just want to validate the parameters.
    _ = Axis(
        minimum = low,
        maximum = high,
        center = c,
        deadzone = a.get("deadzone", 0.03),
        exponent = a.get("exponent", 1.0),
        invert = a.get("invert", False),
        end_deadzone = a.get("end_deadzone", 0.02)
    )

    return ProposedAxis(
        name = name,
        role = a[KEY_ROLE],
        source = src,
        minimum = low if "minimum" in a else None,
        maximum = high if "maximum" in a else None,
        center = c if "center" in a or ("minimum" in a and "maximum" in a) else None,
        deadzone = a.get("deadzone"),
        end_deadzone = a.get("end_deadzone"),
        exponent = a.get("exponent"),
        invert = a.get("invert")
    )

def load(path: str | Path) -> Config:
    with open(path, "rb") as f:
        cfg = tomllib.load(f)

    KEY_DEVICES = "devices"
    KEY_AXES = "axes"
    KEY_MODIFIER = "modifier"
    KEY_BUTTONS = "buttons"
    req_keys = {KEY_DEVICES, KEY_AXES, KEY_MODIFIER, KEY_BUTTONS}

    if set(cfg) - req_keys:
        raise ValueError(f"Unexpected keys in config: {set(cfg) - req_keys}")

    if set(cfg[KEY_DEVICES]) != set(ROLES) or set(cfg[KEY_AXES]) != set(OUTPUTS):
        raise ValueError(f"Expected exactly three device roles and eight named axes")

    devices: list[Device] = []
    for role, dev in cfg[KEY_DEVICES].items():
        device = parse_device(role, dev)
        devices.append(device)

    if len(set([d.path for d in devices])) != len(devices):
        raise ValueError(f"Device paths must be unique")

    routes = set()
    axes: list[ProposedAxis] = []
    for name, a in cfg[KEY_AXES].items():
        axis = parse_axis(name, a)

        route = (axis.role, axis.source)
        if route in routes:
            raise ValueError(f"{name}: source {axis.source} already used by another axis")

        routes.add((axis.role, axis.source))
        axes.append(axis)

    b = cfg.setdefault("buttons", {})
    if set(b) - set(STICKS):
        raise ValueError(f"Button roles must be left or right")

    buttons: list[Button] = []
    for role in STICKS:
        b.setdefault(role, list(range(e.BTN_TRIGGER, e.BTN_TRIGGER + 16)))
        b[role] = [code(v, "BTN_") for v in b[role]]
        if len(b[role]) != 16 or len(set(b[role])) != 16:
            raise ValueError(f"{role}: need 16 distinct physical button codes")
        buttons.append(Button(role = role, codes = b[role]))
    modifier = parse_modifier(cfg[KEY_MODIFIER], buttons)

    return Config(
        devices = devices,
        axes = axes,
        modifier = modifier,
        buttons = buttons
    )

@dataclass(frozen = True)
class CompiledAxis:
    role: str
    source: int
    name: str
    axis: Axis

def compile(axis: ProposedAxis, info: AbsInfo) -> CompiledAxis:
    low = info.min if axis.minimum is None else axis.minimum
    high = info.max if axis.maximum is None else axis.maximum
    if axis.name == "limiter":
        center = None
    elif axis.center is not None:
        center = axis.center
    else:
        center = (low + high) / 2

    return CompiledAxis(
        role = axis.role,
        source = axis.source,
        name = axis.name,
        axis = Axis(
            minimum = low,
            maximum = high,
            center = center,
            deadzone = axis.deadzone if axis.deadzone is not None else DEFAULT_DEADZONE,
            exponent = axis.exponent if axis.exponent is not None else DEFAULT_EXPONENT,
            invert = axis.invert if axis.invert is not None else DEFAULT_INVERT,
            end_deadzone = axis.end_deadzone if axis.end_deadzone is not None else DEFAULT_END_DEADZONE
        )
    )

def compile_axes(config: Config, role: str, info: dict[int, AbsInfo]) -> list[CompiledAxis]:
    compiled: list[CompiledAxis] = []
    for proposed in config.axes:
        if proposed.role != role:
            continue

        if proposed.source not in info:
            raise ValueError(f"{role}: source {proposed.source} not found in device capabilities")

        compiled.append(compile(proposed, info[proposed.source]))
    return compiled

# This defines the config which may be changed without restarting the daemon.
# This could be improved in the future, e.g. to allow hot-reloading of routes,
# buttons, modifier, etc. For now though it just supports hot-reloading of axis
# calibration parameters.
def static_config(config: Config) -> tuple:
    return (
        config.devices,
        config.buttons,
        config.modifier,
        # discard axis calibration parameters
        {a.name: (a.role, a.source) for a in config.axes}
    )

@dataclass
class Physical:
    info: dict
    axes: dict[int, CompiledAxis]
    raw: dict
    pressed: set

class Daemon:
    def __init__(self, config: Config, joy, keyboard):
        self.config = config
        self.joy = joy
        self.keyboard = keyboard
        self.devices: dict[str, Physical] = {}
        self.last_axes = {}
        self.last_buttons = {}
        self.last_key = 0
        self.key = code(config.modifier.key, "KEY_")
        for role in ROLES:
            self.publish(role)

    def _get_buttons(self, role: str) -> Button:
        for b in self.config.buttons:
            if b.role == role:
                return b

        raise RuntimeError(f"Missing button config for {role}")

    def _get_device(self, role: str) -> Device:
        for d in self.config.devices:
            if d.role == role:
                return d

        raise RuntimeError(f"Missing device config for {role}")

    def publish(self, role: str):
        # Runs synchronously on one asyncio loop.
        p = self.devices.get(role)
        modifier = self.config.modifier
        out_axes = {}
        for proposed in self.config.axes:
            if proposed.role != role:
                continue

            dst = OUTPUTS[proposed.name]
            src = proposed.source
            out_axes[dst] = p.axes[src].axis.output(p.raw[src]) if p else IDLE[dst]
        out_buttons = {}
        key = 0
        if role in STICKS:
            buttons = self._get_buttons(role)
            for src, dst in zip(buttons.codes, VIRTUAL_BUTTONS[16 * STICKS.index(role):][:16]):
                value = int(p is not None and src in p.pressed)
                if modifier.enabled and modifier.role == role and src == modifier.button:
                    key = value
                    value = 0 # Keep slot, but never emit its joystick press
                out_buttons[dst] = value
            for src, dst in zip(HAT_IN, HATS[role]):
                out_axes[dst] = p.raw[src] if p else 0

        # Modifier before joystick report. These are independent kernel devices;
        # cross-device processing order inside the game is not guaranteed.
        if modifier.role == role and key != self.last_key:
            self.keyboard.write(e.EV_KEY, self.key, key)
            self.keyboard.syn()
            self.last_key = key

        changed = False

        for kind, values, last in ((e.EV_ABS, out_axes, self.last_axes),
                                   (e.EV_KEY, out_buttons, self.last_buttons)):
            for dst, value in values.items():
                if last.get(dst) != value:
                    self.joy.write(kind, dst, value)
                    last[dst] = value
                    changed = True
        if changed:
            self.joy.syn()

    def snapshot(self, dev, role):
        caps = dev.capabilities(absinfo = True)
        info = dict(caps.get(e.EV_ABS, []))
        axes = compile_axes(self.config, role, info)
        needed = set([a.source for a in axes])
        if role in STICKS:
            needed.update(HAT_IN)
            buttons = self._get_buttons(role)
            if not set(buttons.codes) <= set(caps.get(e.EV_KEY, [])):
                raise ValueError(f"{role}: missing some configured button codes; inspect evtest and [buttons]")

        if not needed <= info.keys():
            raise ValueError(f"{role}: missing some configured axis codes or hat; inspect evtest and [axes]")

        raw = {a: info[a].value for a in needed}
        pressed = set(dev.active_keys()) if role in STICKS else set()
        return Physical(info, {a.source: a for a in axes}, raw, pressed)

    async def reader(self, role: str):
        # Only this physical fd is replaced on disconnect, never UInput.
        last_problem = None
        while True:
            dev = None
            try:
                spec = self._get_device(role)
                dev = InputDevice(spec.path)

                # Validate vendor and product ID against the expected values.
                if spec.vendor is not None and dev.info.vendor != spec.vendor:
                    raise ValueError(f"{role}: vendor mismatch: expected {spec.vendor}, got {dev.info.vendor}")
                if spec.product is not None and dev.info.product != spec.product:
                    raise ValueError(f"{role}: product mismatch: expected {spec.product}, got {dev.info.product}")

                if dev.name == NAME or dev.info.bustype == e.BUS_VIRTUAL:
                    raise ValueError(f"{role}: device {spec.path} is a virtual device")

                physical = self.snapshot(dev, role)
                self.devices[role] = physical
                LOG.info("%s connected: %s (%s), raw axes %s", role, dev.name, dev.path,
                         {e.ABS.get(c, c): (i.min, i.value, i.max) for c, i in physical.info.items()})

                last_problem = None
                self.publish(role)
                pending = []
                dropped = False

                async for event in dev.async_read_loop():
                    if event.type == e.EV_SYN:
                        if event.code == e.SYN_DROPPED:
                            dropped = True
                            pending.clear()
                            continue
                        if event.code != e.SYN_REPORT:
                            continue
                        if dropped:
                            # Re-read kernel state after the next report boundary.
                            physical = self.snapshot(dev, role)
                            self.devices[role] = physical
                            dropped = False
                        else:
                            for item in pending:
                                if item.type == e.EV_ABS and item.code in physical.raw:
                                    physical.raw[item.code] = item.value
                                elif item.type == e.EV_KEY:
                                    if item.value == 1:
                                        physical.pressed.add(item.code)
                                    elif item.value == 0:
                                        physical.pressed.discard(item.code)
                        pending.clear()
                        self.publish(role)
                    elif not dropped and event.type in (e.EV_ABS, e.EV_KEY):
                        pending.append(event)
            except (OSError, ValueError) as exc:
                problem = str(exc)
                if problem != last_problem:
                    LOG.warning("%s unavailable: %s; retrying", role, problem)
                    last_problem = problem
            finally:
                if dev is not None:
                    dev.close()
                self.devices.pop(role, None)
                self.publish(role)
            await asyncio.sleep(1)

    def reload(self, path: str | Path):
        try:
            # Validate before committing.
            new = load(path)
            if static_config(new) != static_config(self.config):
                raise ValueError("physical routes, paths, buttons or modifier changed; restart required")
            compiled = {r: compile_axes(new, r, p.info) for r, p in self.devices.items()}
        except (ValueError, TypeError, OSError, KeyError) as exc:
            LOG.error("reload rejected; old config retained: %s", exc)
            return
        self.config = new
        for role, axes in compiled.items():
            self.devices[role].axes = {a.source: a for a in axes}
        for role in ROLES:
            self.publish(role)
        LOG.info("calibration reloaded; virtual devices unchanged")

def make_joystick():
    abs_caps = [(c, AbsInfo(IDLE[c], -LIMIT, LIMIT, 0, 0, 0)) for c in OUTPUTS.values()]
    abs_caps.extend((c, AbsInfo(0, -1, 1, 0, 0, 0)) for hats in HATS.values() for c in hats)
    return UInput({e.EV_ABS: abs_caps, e.EV_KEY: list(VIRTUAL_BUTTONS)},
                  name = NAME, phys = "hosas/flight0", **IDENTITY)

async def main(path: str | Path):
    config = load(path)
    key = config.modifier.key

    # Create once; context managers own both lifetimes.
    # A modifier-only key bitmap may not be classified as a keyboard by udev.
    # Advertise ordinary keyboard keys, but emit only the configured modifier.
    keyboard_keys = sorted(set(range(e.KEY_ESC, e.KEY_SLASH + 1)) | {key, e.KEY_SPACE})
    with make_joystick() as joy, UInput({e.EV_KEY: keyboard_keys}, name="Hosas Modifier Keyboard",
                                        phys = "hosas/keyboard0", **{**IDENTITY, "product": 0x484b}) as keyboard:
        daemon = Daemon(config, joy, keyboard)
        loop = asyncio.get_running_loop()
        stop = asyncio.Event()
        loop.add_signal_handler(signal.SIGHUP, daemon.reload, path)
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        tasks = [asyncio.create_task(daemon.reader(r)) for r in ROLES]
        stopper = asyncio.create_task(stop.wait())

        LOG.info("virtual devices created")

        try:
            done, _ = await asyncio.wait([*tasks, stopper], return_when = asyncio.FIRST_COMPLETED)
            for task in done:
                task.result() # unexpected reader errors terminate rather than silently stall
        finally:
            for task in [*tasks, stopper]:
                task.cancel()
            await asyncio.gather(*tasks, stopper, return_exceptions = True)

@dataclass(frozen = True)
class Options:
    config: str | Path
    log_level: int

def parse_args() -> Options:
    parser = argparse.ArgumentParser(description = __doc__)
    parser.add_argument("config", type = Path)
    parser.add_argument("-l", "--log-level", type = str, default = "INFO",
                        choices = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
                        help = "logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)")
    args = parser.parse_args()
    return Options(config = args.config, log_level = getattr(logging, args.log_level.upper(), logging.INFO))

if __name__ == "__main__":
    opts = parse_args()
    logging.basicConfig(level = opts.log_level, format = "%(levelname)s: %(message)s")
    asyncio.run(main(opts.config))
