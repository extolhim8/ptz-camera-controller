from ptzcontrol.ui.gamepad import GamepadMapper, PadState


def test_deadzone_and_direction():
    m = GamepadMapper(deadzone=0.2, gamma=1.0)
    out = m.update(PadState(lx=3000, ly=-2000))          # tiny drift -> nothing
    assert out.pan == 0 and out.tilt == 0
    out = m.update(PadState(lx=32767))
    assert out.pan > 0.99 and out.tilt == 0
    out = m.update(PadState(ly=-32767))                   # stick down -> tilt down
    assert out.tilt < -0.99
    out = m.update(PadState(ry=32767, rt=255))
    assert out.zoom > 0.99 and out.focus > 0.9


def test_buttons_fire_once_per_press():
    m = GamepadMapper()
    assert m.update(PadState()).pressed == []
    assert m.update(PadState(buttons=0x1000)).pressed == ["a"]
    assert m.update(PadState(buttons=0x1000)).pressed == []   # still held
    assert m.update(PadState(buttons=0)).pressed == []
    assert m.update(PadState(buttons=0x2000 | 0x0001)).pressed == ["up", "b"]


def test_pad_at_startup_moves_nothing_until_sticks_rest():
    """App start / pad plugged in: a stick that is pushed (or drifting past the dead zone) and a
    button lying pressed must not move the camera - only a deliberate input after rest does."""
    m = GamepadMapper(deadzone=0.2, gamma=1.0)
    out = m.update(PadState(lx=32767, ry=-32767, lt=255, buttons=0x1000))
    assert (out.pan, out.tilt, out.zoom, out.focus) == (0, 0, 0, 0) and out.pressed == []
    out = m.update(PadState(lx=32767, buttons=0x1000))        # still pushed: still nothing
    assert out.pan == 0 and out.pressed == []
    m.update(PadState())                                       # sticks at rest once ...
    out = m.update(PadState(lx=32767))                         # ... now a push moves
    assert out.pan > 0.99
    m.reset()                                                  # re-plugged: same rule again
    assert m.update(PadState(lx=32767)).pan == 0
