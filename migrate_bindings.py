#!/usr/bin/env python3
"""Convert the pre-HOSAS Star Citizen export to the single virtual joystick."""

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from evdev import ecodes as e

import hosas


HERE = Path(__file__).resolve().parent
JOYSTICK = re.compile(r"js(\d+)_(.*)")
UNBOUND = "js1_ "

# The action bindings retain earlier joystick numbers. In particular, js2
# retains right-stick controls even though the export lists T-Rudder there.
# The old pedal strafe controls are replaced by the named flight axes below.
LEGACY_STICKS = {"1": "left", "2": "right", "4": "right", "5": "left"}
STICK_AXES = {"x": e.ABS_X, "y": e.ABS_Y, "rotz": e.ABS_RZ, "slider1": e.ABS_THROTTLE}

# DirectInput axis order for the eight HOSAS outputs in Wine.
AXIS_NAMES = {
    e.ABS_X: "x", e.ABS_Y: "y", e.ABS_Z: "z",
    e.ABS_RX: "rotx", e.ABS_RY: "roty", e.ABS_RZ: "rotz",
    e.ABS_THROTTLE: "slider1", e.ABS_RUDDER: "slider2",
}
MODIFIER_NAMES = {
    e.KEY_LEFTCTRL: "lctrl", e.KEY_RIGHTCTRL: "rctrl",
    e.KEY_LEFTSHIFT: "lshift", e.KEY_RIGHTSHIFT: "rshift",
    e.KEY_LEFTALT: "lalt", e.KEY_RIGHTALT: "ralt",
    e.KEY_LEFTMETA: "lwin", e.KEY_RIGHTMETA: "rwin",
}
FLIGHT_AXES = {
    "v_strafe_lateral": "strafe_x",
    "v_strafe_vertical": "strafe_y",
    "v_strafe_longitudinal": "strafe_z",
    "v_yaw": "yaw",
    "v_pitch": "pitch",
    "v_roll": "roll",
    "v_ifcs_speed_limiter_abs": "limiter",
}
LEFT_STICK_BINDINGS = {
    ("spaceship_general", "v_open_all_doors"): "button5",
    ("spaceship_general", "v_unlock_all_doors"): "modifier+button5",
    ("spaceship_general", "v_close_all_doors"): "button10",
    ("spaceship_general", "v_lock_all_doors"): "modifier+button10",
    ("spaceship_movement", "v_atc_request"): "button7",
    ("spaceship_movement", "v_ifcs_speed_limiter_toggle"): "button8",
    ("spaceship_power", "v_power_toggle"): "button13",
    # The game assigns tap and hold to separate actions for each power system.
    ("spaceship_power", "v_engineering_assignment_shields_increase"): "modifier+hat1_left",
    ("spaceship_power", "v_engineering_assignment_shields_max"): "modifier+hat1_left",
    ("spaceship_power", "v_engineering_assignment_engine_increase"): "modifier+hat1_up",
    ("spaceship_power", "v_engineering_assignment_engine_max"): "modifier+hat1_up",
    ("spaceship_power", "v_engineering_assignment_weapons_increase"): "modifier+hat1_right",
    ("spaceship_power", "v_engineering_assignment_weapons_max"): "modifier+hat1_right",
    ("spaceship_power", "v_engineering_assignment_reset"): "modifier+hat1_down",
    ("lights_controller", "v_lights"): "button6",
}
UI_TRIGGER_ACTIONS = {"ready", "retry", "ui_select"}


def legacy_controls(config: hosas.Config) -> dict[tuple[str, str], str | None]:
    axis_routes = {
        (axis.role, axis.source): AXIS_NAMES[hosas.OUTPUTS[axis.name]]
        for axis in config.axes
    }
    controls = {}
    for role in hosas.STICKS:
        for name, code in STICK_AXES.items():
            controls[role, name] = axis_routes.get((role, code))

        hat = 1 + list(hosas.HATS).index(role)
        for direction in ("up", "down", "left", "right"):
            controls[role, f"hat1_{direction}"] = f"hat{hat}_{direction}"

    # The old T.16000M buttons are numbered in evdev order. The configured
    # order, including the slot reserved for the modifier, drives the output.
    offset = 0
    for stick in config.buttons:
        slots = {code: slot for slot, code in enumerate(stick.codes, start=offset + 1)}
        if config.modifier.enabled and config.modifier.role == stick.role:
            slots.pop(config.modifier.button)
        for number in range(1, len(stick.codes) + 1):
            slot = slots.get(e.BTN_TRIGGER + number - 1)
            controls[stick.role, f"button{number}"] = f"button{slot}" if slot else None
        offset += len(stick.codes)
    return controls


def migrate_input(
    match: re.Match[str],
    context: tuple[str, str],
    controls: dict[tuple[str, str], str | None],
    modifier_name: str,
    notices: list[str],
) -> str:
    instance, binding = match.groups()
    actionmap, action = context
    if context in LEFT_STICK_BINDINGS:
        modifier, _, physical_control = LEFT_STICK_BINDINGS[context].rpartition("+")
        target = controls["left", physical_control]
        if target is None:
            raise ValueError(f"{actionmap}/{action} requires left {physical_control}, which has no joystick output")
        return f"js1_{modifier_name}+{target}" if modifier else f"js1_{target}"
    if actionmap == "spaceship_movement":
        if action in FLIGHT_AXES:
            return "js1_" + AXIS_NAMES[hosas.OUTPUTS[FLIGHT_AXES[action]]]
        if action in {"v_strafe_forward", "v_strafe_back"}:
            return UNBOUND
        if action == "v_ifcs_vector_decoupling_toggle" and not binding.strip():
            button = controls["left", "button2"]
            if button is None:
                raise ValueError("Toggle Decoupled Mode requires an available left button 2")
            return f"js1_{modifier_name}+{button}"
    if not binding.strip():
        return UNBOUND

    *modifiers, control = binding.split("+")
    role = LEGACY_STICKS.get(instance)
    if role is None or (role, control) not in controls:
        raise ValueError(f"{actionmap}/{action}: unrecognized legacy input {match[0]!r}")
    target = controls[role, control]
    if (target is None and role == "left" and control == "button1"
            and actionmap == "default" and action in UI_TRIGGER_ACTIONS):
        # Keep menu selection on button 8 so pressing the trigger to send
        # Ctrl does not select a menu item.
        target = controls["left", "button8"]
        if target is not None:
            notices.append(f"{action}: moved {match[0]} to js1_{target} (left button 8)")
    if target is None:
        notices.append(f"{actionmap}/{action}: {match[0]} has no virtual control; left unbound")
        return UNBOUND
    modifiers = [modifier_name if key == "rctrl" else key for key in modifiers]
    return "js1_" + "+".join([*modifiers, target])


def migrate(root: ET.Element, config: hosas.Config) -> list[str]:
    header = root.find("CustomisationUIHeader")
    devices = root.find("CustomisationUIHeader/devices")
    if root.tag != "ActionMaps" or header is None or devices is None:
        raise ValueError("expected a Star Citizen layout export with a device header")

    old_options = root.findall("options[@type='joystick']")
    product_id = (hosas.IDENTITY["product"] << 16) | hosas.IDENTITY["vendor"]
    product = f"{hosas.NAME}  {{{product_id:08X}-0000-0000-0000-504944564944}}"
    if len(old_options) == 1 and old_options[0].get("Product") == product:
        raise ValueError("the input already lists only the HOSAS joystick; use the pre-HOSAS export")
    if not old_options:
        raise ValueError("the export has no joystick options")

    notices = []
    controls = legacy_controls(config)
    modifier_name = MODIFIER_NAMES[config.modifier.key] if config.modifier.enabled else "rctrl"
    for actionmap in root.findall("actionmap"):
        for action in actionmap.findall("action"):
            context = (actionmap.attrib["name"], action.attrib["name"])
            for rebind in action.findall("rebind"):
                match = JOYSTICK.fullmatch(rebind.get("input", ""))
                if match is not None:
                    rebind.set("input", migrate_input(match, context, controls, modifier_name, notices))

    root.set("profileName", "HOSAS")
    header.set("label", "HOSAS")
    header.set("description", hosas.NAME)
    for joystick in devices.findall("joystick"):
        devices.remove(joystick)
    ET.SubElement(devices, "joystick", instance="1")

    position = list(root).index(old_options[0])
    for options in old_options:
        root.remove(options)
    root.insert(position, ET.Element("options", type="joystick", instance="1", Product=product))
    return notices


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source", type=Path, nargs="?", default=HERE / "layout_pre_hosas_exported.xml",
        help="pre-HOSAS layout export (default: layout_pre_hosas_exported.xml beside the script)",
    )
    parser.add_argument(
        "--output", type=Path, help="new file (default: layout_hosas_exported.xml beside the source)",
    )
    parser.add_argument(
        "--config", type=Path, default=HERE / "config.toml",
        help="HOSAS TOML (default: config.toml beside the script)",
    )
    args = parser.parse_args()
    output = args.output or args.source.with_name("layout_hosas_exported.xml")

    try:
        xml_parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
        root = ET.parse(args.source, parser=xml_parser).getroot()
        notices = migrate(root, hosas.load(args.config))
        ET.indent(root, space=" ")
        with output.open("xb") as dest:
            dest.write(ET.tostring(root, encoding="utf-8") + b"\n")
    except (OSError, ET.ParseError, ValueError, KeyError) as exc:
        parser.error(str(exc))

    for notice in notices:
        print(notice, file=sys.stderr)
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
