#!/usr/bin/env python3
"""Render a Star Citizen HOSAS layout and its physical controls as SVG."""

import argparse
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import sys
from textwrap import wrap
import xml.etree.ElementTree as ET

from evdev import ecodes as e

import hosas
from migrate_bindings import AXIS_NAMES, JOYSTICK, MODIFIER_NAMES, legacy_controls


HERE = Path(__file__).resolve().parent
WIDTH = 1560
MARGIN = 42
GAP = 22
SIDE = (WIDTH - 2 * MARGIN - GAP) // 2
COLUMN = (WIDTH - 2 * MARGIN - 2 * GAP) // 3


@dataclass(frozen=True)
class Palette:
    canvas: str = "#f6f8fa"
    panel: str = "#fff"
    raised: str = "#edf2f6"
    stick_ring: str = "#dbe4ed"
    grip: str = "#fafcfe"
    hat: str = "#e5ecf3"
    border: str = "#c8d3dd"
    grip_outline: str = "#a4b4c4"
    divider: str = "#e1e7ed"
    ink: str = "#182737"
    muted: str = "#46596c"
    left: str = "#00695f"
    right: str = "#254d8a"
    chord: str = "#713c84"
    button_ink: str = "#fff"


LIGHT = Palette()
DARK = Palette(
    canvas="#0c131d", panel="#141f2e", raised="#1d2b3b",
    stick_ring="#2a3b4d", grip="#202f42", hat="#29394b",
    border="#3a4d63", grip_outline="#63758e", divider="#2d4054",
    ink="#e6edf5", muted="#aec0d1",
    left="#6ed7c4", right="#91baff", chord="#e3afe8", button_ink="#101922",
)

HAT_DIRECTIONS = ("up", "left", "right", "down")
HAT_ARROWS = dict(zip(HAT_DIRECTIONS, "↑←→↓"))
KEY_NAMES = {
    "lctrl": "Left Ctrl", "rctrl": "Right Ctrl",
    "lshift": "Left Shift", "rshift": "Right Shift",
    "lalt": "Left Alt", "ralt": "Right Alt",
    "lwin": "Left Win", "rwin": "Right Win",
}
STICK_AXES = {
    e.ABS_X: "X axis", e.ABS_Y: "Y axis",
    e.ABS_RZ: "Twist", e.ABS_THROTTLE: "Slider",
}
PEDAL_AXES = {e.ABS_X: "Left toe brake", e.ABS_Y: "Right toe brake", e.ABS_Z: "Rudder"}
CONTEXTS = {
    "default": "UI", "seat_general": "Seat", "spaceship_general": "Ship",
    "spaceship_movement": "Flight", "spaceship_view": "Ship view",
    "spaceship_targeting_advanced": "Targeting", "spaceship_defensive": "Defense",
    "spaceship_hud": "HUD", "zero_gravity_eva": "EVA", "view_director_mode": "Director mode",
    "lights_controller": "Lights",
}
ACTION_LABELS = {
    "v_ifcs_vector_decoupling_toggle": "Toggle decoupled mode",
    "v_ifcs_speed_limiter_abs": "Speed limiter",
    "v_ifcs_speed_limiter_toggle": "Toggle speed limiter",
    "v_ifcs_throttle_swap_mode": "Swap throttle mode",
    "v_ifcs_toggle_esp": "Toggle ESP",
    "v_ifcs_toggle_gforce_safety": "Toggle G-force safety",
    "v_strafe_lateral": "Strafe left / right",
    "v_strafe_vertical": "Strafe up / down",
    "v_strafe_longitudinal": "Strafe forward / back",
    "v_atc_request": "Request ATC",
    "v_power_toggle": "Toggle ship power",
    "v_lights": "Toggle lights",
    "v_engineering_assignment_shields_increase": "Increase shields (tap)",
    "v_engineering_assignment_shields_max": "Max shields (hold)",
    "v_engineering_assignment_engine_increase": "Increase engines (tap)",
    "v_engineering_assignment_engine_max": "Max engines (hold)",
    "v_engineering_assignment_weapons_increase": "Increase weapons (tap)",
    "v_engineering_assignment_weapons_max": "Max weapons (hold)",
    "v_engineering_assignment_reset": "Reset power assignments",
    "v_toggle_qdrive_engagement": "Engage / disengage quantum drive",
    "v_view_freelook_mode": "Freelook",
    "v_view_cycle_fwd": "Next camera view",
    "v_view_look_behind": "Look behind",
    "v_view_pitch": "Look up / down",
    "v_view_yaw": "Look left / right",
    "v_auto_targeting_toggle_long": "Toggle auto-targeting (hold)",
    "v_master_mode_cycle_long": "Cycle master mode (hold)",
    "v_inc_scan_focus_level": "Increase scan focus",
    "v_dec_scan_focus_level": "Decrease scan focus",
    "v_weapon_pip_toggle_lead_lag": "Toggle lead / lag PIP",
    "v_weapon_preset_fire_guns1": "Fire weapon group 1",
    "v_weapon_ui_scale_toggle": "Toggle weapon UI scale",
    "v_weapon_bombing_toggle_desired_impact_point": "Toggle desired impact point",
    "v_weapon_countermeasure_decoy_launch": "Launch decoy",
    "v_weapon_countermeasure_noise_launch": "Launch noise",
    "v_mining_use_consumable1": "Use consumable 1",
    "v_mining_use_consumable2": "Use consumable 2",
    "v_mining_use_consumable3": "Use consumable 3",
    "v_salvage_cycle_modifiers_focused": "Cycle salvage modifiers",
    "v_salvage_toggle_fire_focused": "Toggle salvage beam",
    "v_salvage_toggle_beam_spacing_axis": "Toggle beam spacing axis",
    "v_scanning_trigger_scan": "Trigger scan",
    "tractor_beam_vehicle_decrease_distance": "Reel tractor beam in",
    "tractor_beam_vehicle_increase_distance": "Extend tractor beam",
    "gp_movex": "Move left / right",
    "gp_movey": "Move forward / back",
    "gp_rotatepitch": "Look up / down",
    "gp_rotateyaw": "Look left / right",
    "eva_toggle_headlook_mode": "Toggle EVA headlook",
    "ui_hide_hint": "Hide hint",
    "ui_secondary_select": "Secondary select",
    "ui_select": "Select",
    "view_restore_defaults": "Restore camera defaults",
    "pl_exit": "Exit",
}


def action_label(name):
    words = name.removeprefix("v_").removeprefix("flashui_").removeprefix("weapon_")
    words = words.replace("kp_", "numpad_").replace("_fwd", "_forward").replace("_", " ")
    return ACTION_LABELS.get(name, words.capitalize())


def physical_bindings(profile, config):
    physical = {
        virtual: (role, control)
        for (role, control), virtual in legacy_controls(config).items()
        if virtual and control.startswith(("button", "hat"))
    }
    for axis in config.axes:
        names = PEDAL_AXES if axis.role == "pedals" else STICK_AXES
        label = names.get(axis.source) or f"evdev axis {axis.source}"
        physical[AXIS_NAMES[hosas.OUTPUTS[axis.name]]] = (axis.role, label)

    bindings = defaultdict(list)
    notices = []
    for actionmap in profile.findall("actionmap"):
        context = actionmap.attrib["name"]
        for action in actionmap.findall("action"):
            name = action.attrib["name"]
            for rebind in action.findall("rebind"):
                value = rebind.get("input", "")
                match = JOYSTICK.fullmatch(value)
                if match is None or not match[2].strip():
                    continue
                *modifiers, control = match[2].split("+")
                if match[1] != "1":
                    if profile.tag != "ActionProfiles":
                        raise ValueError(f"{context}/{name}: run migrate_bindings.py on this multi-joystick export first")
                    notices.append(f"Skipped {context}/{name}: {value!r} is outside HOSAS slot js1.")
                    continue
                if control not in physical:
                    raise ValueError(f"{context}/{name}: {value!r} has no HOSAS physical control")
                label = action_label(name)
                taps = rebind.get("multiTap")
                if taps and taps != "1":
                    label += f" ({taps}× tap)"
                chord = " + ".join(KEY_NAMES.get(key, key) for key in modifiers)
                fallback_context = context.removeprefix("spaceship_").replace("_", " ").capitalize()
                category = CONTEXTS.get(context, fallback_context)
                bindings[physical[control]].append((label, category, chord, f"{context}/{name} · {value}"))
    return bindings, notices


def node(parent, tag, **attributes):
    return ET.SubElement(parent, tag, {k.replace("_", "-"): str(v) for k, v in attributes.items()})


def label(parent, x, y, text, size=16, *, color, weight=400, anchor="start"):
    item = node(parent, "text", x=x, y=y, fill=color, font_size=size, font_weight=weight, text_anchor=anchor)
    item.text = text
    return item


def box(parent, x, y, width, height, *, fill, stroke="none", radius=0):
    return node(parent, "rect", x=x, y=y, width=width, height=height, rx=radius, fill=fill, stroke=stroke)


def circle(parent, x, y, radius, *, fill, stroke):
    return node(parent, "circle", cx=x, cy=y, r=radius, fill=fill, stroke=stroke)


def draw_stick(parent, x, y, role, switch, bindings, modifier, accent, palette):
    group = node(parent, "g", transform=f"translate({x} {y})")
    node(group, "path", d="M40 71 Q68 52 134 57 Q200 52 228 71 Q256 96 258 164"
                          " Q254 192 232 200 Q134 219 36 200 Q14 192 10 164 Q12 96 40 71Z",
         fill=palette.raised, stroke=palette.border, stroke_width=2)
    circle(group, 134, 113, 50, fill=palette.stick_ring, stroke=palette.border)
    box(group, 115, 151, 38, 46, fill=palette.stick_ring, stroke=palette.border, radius=10)
    box(group, 119, 169, 30, 13, fill=accent, radius=4)
    node(group, "path", d="M86 56 Q86 29 111 26 H157 Q182 29 182 56 L174 88"
                          " Q167 102 134 115 Q101 102 94 88Z",
         fill=palette.grip, stroke=palette.grip_outline, stroke_width=2)
    circle(group, 134, 60, 21, fill=palette.hat, stroke=accent)
    label(group, 134, 65, "✛", 20, color=accent, weight=700, anchor="middle")
    label(group, 134, 140, "Twist", 12, color=palette.muted, weight=700, anchor="middle")
    label(group, 195, 193, "Slider", 12, color=palette.muted, anchor="middle")

    # Thrustmaster T.16000M user manual, page 2, panels 3 and 4:
    # the base switches mirror the two banks. Grip numbers stay fixed.
    points = {1: (134, 17), 2: (134, 95), 3: (104, 57), 4: (164, 57)}
    bank = [(28, 96), (48, 109), (69, 122), (69, 155), (48, 142), (28, 129)]
    for number, (bx, by) in enumerate(bank, 5):
        points[number] = (bx if switch == "left" else 268 - bx, by)
        points[number + 6] = (268 - bx if switch == "left" else bx, by)
    for number, (bx, by) in points.items():
        control = (role, f"button{number}")
        color = palette.chord if control == modifier else accent
        active = bool(bindings.get(control)) or control == modifier
        dot = circle(group, bx, by, 11, fill=color if active else palette.panel, stroke=color)
        node(dot, "title").text = f"{role.capitalize()} button {number}"
        label(group, bx, by + 4, str(number), 11, color=palette.button_ink if active else color,
              weight=700, anchor="middle")


def draw_overview(svg, bindings, modifier, modifier_key, switches, palette):
    for index, role in enumerate(hosas.STICKS):
        x = MARGIN + index * (SIDE + GAP)
        accent = (palette.left, palette.right)[index]
        box(svg, x, 136, SIDE, 284, fill=palette.panel, stroke=palette.border, radius=15)
        label(svg, x + 24, 171, f"{role.capitalize()} stick", 24, color=accent, weight=700)
        label(svg, x + SIDE - 24, 170, f"T.16000M · {switches[role]}-handed base",
              15, color=palette.muted, anchor="end")
        draw_stick(svg, x + 24, 192, role, switches[role], bindings, modifier, accent, palette)

        for row, axis in enumerate(STICK_AXES.values()):
            line_y = 222 + row * 42
            label(svg, x + 339, line_y, axis, 15, color=palette.muted)
            actions = bindings.get((role, axis), [])
            primary = next((action for action, category, _, _ in actions if category == "Flight"),
                           actions[0][0] if actions else "Unbound")
            label(svg, x + 427, line_y, primary, 17, color=palette.ink, weight=700)
        if modifier and modifier[0] == role:
            number = modifier[1].removeprefix("button")
            label(svg, x + 339, 398, f"Hold button {number} for {modifier_key}", 16,
                  color=palette.chord, weight=700)

    pedal = node(svg, "g", transform=f"translate({MARGIN + 24} 450)")
    node(pedal, "path", d="M10 49 H100 M26 37 L20 49 L26 60 M84 37 L90 49 L84 60",
         stroke=palette.left, stroke_width=3, fill="none")
    for x in (14, 74):
        box(pedal, x, 4, 24, 38, fill=palette.raised, stroke=palette.left, radius=5)
        node(pedal, "path", d=f"M{x + 6} 15 h12 m-12 8 h12 m-12 8 h12", stroke=palette.left)
    label(svg, MARGIN + 162, 468, "T-Rudder pedals", 22, color=palette.left, weight=700)

    pedal_controls = [axis for axis in PEDAL_AXES.values() if ("pedals", axis) in bindings]
    pedal_controls.extend(axis for role, axis in bindings if role == "pedals" and axis not in pedal_controls)
    return draw_rows(svg, MARGIN + 162, 480, WIDTH - 2 * MARGIN - 162, "pedals",
                     [(axis, axis) for axis in pedal_controls], bindings, None, "", palette.left, palette)


def draw_rows(parent, x, y, width, role, controls, bindings, modifier, modifier_key, accent, palette):
    for control, name in controls:
        address = (role, control)
        actions = bindings.get(address, [])
        if address == modifier:
            actions = [(f"Hold for {modifier_key}", "Modifier", "", "HOSAS keyboard output")]
        if not actions:
            continue

        control_width = max(105, len(name) * 8 + 22)
        start = y
        for action, context, key, source in actions:
            item = node(parent, "g")
            node(item, "title").text = source
            text = f"{key} + {action}" if key else action
            for line in wrap(text, width=min(70, (width - control_width - 100) // 8)):
                label(item, x + control_width, y + 17, line, 15, color=palette.chord if key else palette.ink,
                      weight=600 if key else 400)
                y += 20
            label(item, x + width - 10, y - 3, context, 12, color=palette.muted, anchor="end")
            y += 2
        label(parent, x + 10, start + 17, name, 14, color=accent, weight=700)
        y += 5
        node(parent, "line", x1=x, y1=y, x2=x + width, y2=y, stroke=palette.divider)
        y += 5
    return y


def draw_table(svg, x, y, role, title, sections, bindings, modifier, modifier_key, accent, palette):
    group = node(svg, "g", transform=f"translate({x} {y})")
    frame = box(group, 0, 0, COLUMN, 0, fill=palette.panel, stroke=palette.border, radius=14)
    label(group, 20, 34, title, 22, color=accent, weight=700)
    offset = 47
    for heading, controls in sections:
        if not any(bindings.get((role, control)) or (role, control) == modifier for control, _ in controls):
            continue
        box(group, 12, offset, COLUMN - 24, 25, fill=palette.raised, radius=5)
        label(group, 22, offset + 17, heading, 13, color=palette.muted, weight=700)
        offset = draw_rows(group, 14, offset + 32, COLUMN - 28, role, controls, bindings,
                           modifier, modifier_key, accent, palette) + 8
    frame.set("height", str(offset + 6))
    return y + offset + 6


def render(profile, config, switches, palette=LIGHT):
    bindings, notices = physical_bindings(profile, config)
    modifier = None
    modifier_key = ""
    if config.modifier.enabled:
        modifier = (config.modifier.role, f"button{config.modifier.button - e.BTN_TRIGGER + 1}")
        modifier_key = KEY_NAMES[MODIFIER_NAMES[config.modifier.key]]

    svg = ET.Element("svg", {
        "xmlns": "http://www.w3.org/2000/svg", "width": str(WIDTH),
        "font-family": "DejaVu Sans, sans-serif", "role": "img", "aria-labelledby": "title",
    })
    node(svg, "title", id="title").text = "Star Citizen HOSAS control diagram"
    box(svg, 0, 0, "100%", "100%", fill=palette.canvas)
    box(svg, 0, 0, WIDTH, 113, fill="#15273b")
    label(svg, MARGIN, 57, "Star Citizen HOSAS controls", 37, color="#fff", weight=700)
    label(svg, MARGIN, 88, "Physical button numbers · Filled buttons have an assignment",
          16, color="#d3e0ec")
    label(svg, WIDTH - MARGIN, 88, "Purple actions require a modifier",
          16, color="#eee0fa", anchor="end")

    top = max(528, draw_overview(svg, bindings, modifier, modifier_key, switches, palette) + 23)
    grip = ("Grip", [(f"button{n}", "Trigger 1" if n == 1 else f"Button {n}") for n in range(1, 5)])
    hat = ("Hat", [(f"hat1_{d}", f"{HAT_ARROWS[d]} {d.capitalize()}") for d in HAT_DIRECTIONS])
    base = ("Base", [(f"button{n}", f"Button {n}") for n in range(5, 17)])
    axes = ("Axes", [(axis, axis) for axis in STICK_AXES.values()])
    # Include any configured axis outside the stick's usual four controls.
    def stick_axes(role):
        extra = [(control, control) for device, control in bindings
                 if device == role and control.startswith("evdev axis ")]
        return axes[0], [*axes[1], *extra]

    columns = (
        ("left", "Left stick", (grip, hat, base, stick_axes("left")), palette.left),
        ("right", "Right stick grip / hat", (grip, hat), palette.right),
        ("right", "Right stick base / axes", (base, stick_axes("right")), palette.right),
    )
    ends = []
    for index, (role, title, sections, accent) in enumerate(columns):
        x = MARGIN + index * (COLUMN + GAP)
        ends.append(draw_table(svg, x, top, role, title, sections, bindings, modifier, modifier_key, accent, palette))
    height = max(ends) + 30
    svg.set("height", str(height))
    svg.set("viewBox", f"0 0 {WIDTH} {height}")
    ET.indent(svg, space="  ")
    return svg, notices


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layout", nargs="?", type=Path, default=HERE / "layout_hosas_exported.xml",
                        help="HOSAS layout export or live actionmaps.xml (default: layout_hosas_exported.xml)")
    parser.add_argument("--config", type=Path, default=HERE / "config.toml", help="HOSAS TOML")
    parser.add_argument("--output", type=Path, help="SVG output path (default: hosas_bindings.svg or hosas_bindings_dark.svg)")
    parser.add_argument("--dark", action="store_true", help="use the dark color palette")
    parser.add_argument("--left-base", choices=("left", "right"), default="left",
                        help="left stick's physical handedness switch (default: left)")
    parser.add_argument("--right-base", choices=("left", "right"), default="right",
                        help="right stick's physical handedness switch (default: right)")
    args = parser.parse_args()
    output = args.output or HERE / ("hosas_bindings_dark.svg" if args.dark else "hosas_bindings.svg")
    try:
        profile = ET.parse(args.layout).getroot()
        if profile.tag == "ActionMaps" and profile.find("ActionProfiles") is not None:
            profile = profile.find("ActionProfiles")
        if profile.tag not in {"ActionMaps", "ActionProfiles"} or profile.find("actionmap") is None:
            raise ValueError("expected a Star Citizen layout export or actionmaps.xml")
        product = profile.find("options[@type='joystick'][@instance='1']")
        if product is not None and product.get("Product") and not product.get("Product").startswith(hosas.NAME):
            raise ValueError("expected the HOSAS Virtual Flight Controller in joystick slot js1")
        if output.suffix.lower() != ".svg":
            raise ValueError("output must have an .svg extension")
        if output.resolve() in {args.layout.resolve(), args.config.resolve()}:
            raise ValueError("output must differ from the layout and config")
        svg, notices = render(profile, hosas.load(args.config),
                              {"left": args.left_base, "right": args.right_base}, DARK if args.dark else LIGHT)
        output.write_bytes(ET.tostring(svg, encoding="utf-8", xml_declaration=True) + b"\n")
    except (OSError, ValueError, ET.ParseError, KeyError) as exc:
        parser.error(str(exc))
    for notice in notices:
        print(notice, file=sys.stderr)
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
